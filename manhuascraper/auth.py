"""Users, logins, sessions and the API key (Sonarr-style "Forms" authentication).

Everything lives in ``auth.json`` in the data folder, next to the database:

* the users (2.3.0): each with a user name, a salted PBKDF2-SHA256 hash of
  the password (never the password itself), a role and their 18+ choices.
  An *admin* runs ManhuaScraper (the web UI and the whole API); a *reader*
  only signs in to ManhuaReader and has their own reading progress. The
  first admin is also kept in the old top-level ``username`` and
  ``password_hash`` fields, so an older version still finds its login,
* the API key, for scripts and the iCal feed (``X-Api-Key`` header or
  ``?apikey=``),
* a random secret that signs the session cookie, and
* whether a login is also needed from the home network.

A fresh install, or an update from a version without logins, has no user
yet: the web UI then asks to create one before anything else works.
``manhuascraper auth reset`` (or deleting ``auth.json``) brings that screen
back when the password is forgotten; ``manhuascraper auth passwd NAME`` sets
any user's password from the shell.

A ``auth.json`` from before 2.3.0 holds one login: it becomes the admin with
id 1, and its sessions and device tokens keep working.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import threading
import time
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timezone
from pathlib import Path

#: Where a login is needed.
REQUIRED_ALWAYS = "enabled"
REQUIRED_NOT_LOCAL = "disabled_for_local"
REQUIRED_CHOICES = (REQUIRED_ALWAYS, REQUIRED_NOT_LOCAL)

COOKIE = "ms_session"
#: "Remember me" keeps the session for this long; without it the cookie lasts until the browser closes
#: (and the server still drops it after a day).
REMEMBER_SECONDS = 30 * 24 * 3600
SESSION_SECONDS = 24 * 3600
#: Sign-ins of the reader apps (ManhuaReader) last a year. Like cookies they end with a new
#: password or "Log out everywhere".
DEVICE_SECONDS = 365 * 24 * 3600

MIN_PASSWORD = 8
MAX_USERNAME = 64
#: OWASP's 2023 advice for PBKDF2-SHA256. A login takes a fraction of a second on a NAS.
ITERATIONS = 600_000

#: Wrong passwords from one address before it has to wait, and for how long.
MAX_FAILURES = 10
LOCKOUT_SECONDS = 15 * 60


def hash_password(password: str, iterations: int | None = None) -> str:
    iterations = iterations or ITERATIONS
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
    return f"pbkdf2_sha256${iterations}${salt.hex()}${digest.hex()}"


def check_password(password: str, stored: str | None) -> bool:
    try:
        algo, iterations, salt, digest = (stored or "").split("$")
        if algo != "pbkdf2_sha256":
            return False
        got = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(iterations))
    except ValueError:
        return False
    return hmac.compare_digest(got.hex(), digest)


_dummy: list[str] = []


def _DUMMY_HASH() -> str:  # noqa: N802
    """A hash to check unknown user names against (same cost as a real one)."""
    if not _dummy or _dummy[0].split("$")[1] != str(ITERATIONS):
        _dummy[:] = [hash_password(secrets.token_hex(8))]
    return _dummy[0]


def new_api_key() -> str:
    return secrets.token_hex(16)


def is_local_address(host: str | None) -> bool:
    """True for loopback and private network addresses (192.168.x.x, 10.x.x.x, fd00::/8 ...)."""
    try:
        ip = ipaddress.ip_address((host or "").split("%")[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_loopback or ip.is_private or ip.is_link_local


ADMIN = "admin"
READER = "reader"
ROLES = (ADMIN, READER)

#: The user of the request being handled (set by the web app's login middleware; None with logins off).
current_user: ContextVar["User | None"] = ContextVar("manhuascraper_user", default=None)


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


@dataclass
class User:
    id: int
    username: str
    password_hash: str | None = None
    role: str = READER
    #: Admins always may see 18+ series; readers only when an admin allows it.
    allow_adult: bool = False
    #: The user's own "Show 18+" choice in ManhuaReader. None: follow ManhuaScraper's setting.
    show_adult: bool | None = None
    #: Changed by "Sign out everywhere" for this user only: part of their session fingerprint.
    session_nonce: str = ""
    created_at: str | None = None

    @property
    def is_admin(self) -> bool:
        return self.role == ADMIN

    @property
    def may_see_adult(self) -> bool:
        return self.is_admin or bool(self.allow_adult)

    def hides_adult(self, library_hides: bool) -> bool:
        """Whether 18+ series are hidden for this user, given ManhuaScraper's own "Show 18+" setting."""
        if not self.may_see_adult:
            return True
        return library_hides if self.show_adult is None else not self.show_adult

    def public(self) -> dict:
        return {"id": self.id, "username": self.username, "role": self.role, "admin": self.is_admin,
                "allow_adult": self.may_see_adult, "show_adult": self.show_adult,
                "has_password": bool(self.password_hash), "created_at": self.created_at}


@dataclass
class AuthConfig:
    #: Mirror of the first admin, for versions before 2.3.0 (they read only these two).
    username: str | None = None
    password_hash: str | None = None
    api_key: str = field(default_factory=new_api_key)
    secret: str = field(default_factory=lambda: secrets.token_hex(32))
    required: str = REQUIRED_ALWAYS
    users: list[User] = field(default_factory=list)
    next_user_id: int = 1


class AuthError(ValueError):
    pass


def _user_from_dict(data: dict) -> User | None:
    names = {f.name for f in fields(User)}
    try:
        u = User(**{k: v for k, v in data.items() if k in names})
        u.id = int(u.id)
    except (TypeError, ValueError):
        return None
    if not isinstance(u.username, str) or not u.username:
        return None
    if u.role not in ROLES:
        u.role = READER
    u.allow_adult = bool(u.allow_adult)
    if u.show_adult is not None:
        u.show_adult = bool(u.show_adult)
    u.session_nonce = u.session_nonce or ""
    return u


class Auth:
    """Credentials, session cookies and the API key of one install."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.RLock()
        self._failures: dict[str, list[float]] = {}
        self._mtime: float | None = None
        self._config = self._load()

    @property
    def config(self) -> AuthConfig:
        """The settings, read again when ``auth.json`` changed on disk (``manhuascraper auth reset``
        while the app runs, or the file was deleted), so no restart is needed."""
        try:
            mtime = self.path.stat().st_mtime_ns
        except FileNotFoundError:
            mtime = None
        if mtime != self._mtime:
            with self._lock:
                self._config = self._load()
        return self._config

    # ------------------------------------------------------------------ storage

    def _load(self) -> AuthConfig:
        cfg = AuthConfig()
        if self.path.exists():
            data = json.loads(self.path.read_text() or "{}")
            cfg = AuthConfig(**{k: v for k, v in data.items() if k in AuthConfig.__dataclass_fields__})
            repair = False
            if cfg.required not in REQUIRED_CHOICES:
                cfg.required = REQUIRED_ALWAYS
            if not cfg.api_key or not cfg.secret:
                cfg.api_key = cfg.api_key or new_api_key()
                cfg.secret = cfg.secret or secrets.token_hex(32)
                repair = True
            raw_users = cfg.users if isinstance(cfg.users, list) else []
            cfg.users = [u for u in (_user_from_dict(d) for d in raw_users if isinstance(d, dict)) if u]
            if "users" not in data and cfg.username:
                # auth.json from before 2.3.0: its one login becomes admin number 1. The fingerprint
                # stays the same (empty nonce), so its cookies and reader tokens keep working.
                cfg.users = [User(id=1, username=cfg.username, password_hash=cfg.password_hash, role=ADMIN,
                                  allow_adult=True, created_at=_now_iso())]
                repair = True
            top = max((u.id for u in cfg.users), default=0) + 1
            if not isinstance(cfg.next_user_id, int) or cfg.next_user_id < top:
                cfg.next_user_id = top
            if repair:
                self._save(cfg)
        else:
            self._save(cfg)  # the API key exists from the first start
        self._mtime = self.path.stat().st_mtime_ns
        return cfg

    def _save(self, cfg: AuthConfig | None = None) -> None:
        cfg = cfg or self._config
        first = self._first_admin(cfg)
        cfg.username = first.username if first else None
        cfg.password_hash = first.password_hash if first else None
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        # Only the app's own user may read it: it holds the API key and the cookie secret.
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(asdict(cfg), f, indent=2)
        os.replace(tmp, self.path)
        self._mtime = self.path.stat().st_mtime_ns

    # ------------------------------------------------------------------ users

    @staticmethod
    def _first_admin(cfg: AuthConfig) -> User | None:
        """The owner: the admin with the lowest id (with a password, if any admin has one)."""
        admins = sorted((u for u in cfg.users if u.is_admin), key=lambda u: (not u.password_hash, u.id))
        return admins[0] if admins else None

    @property
    def users(self) -> list[User]:
        return sorted(self.config.users, key=lambda u: u.id)

    @property
    def owner(self) -> User | None:
        return self._first_admin(self.config)

    def user(self, user_id: int | None) -> User | None:
        return next((u for u in self.config.users if u.id == user_id), None)

    def find(self, username: str | None) -> User | None:
        name = (username or "").strip().casefold()
        return next((u for u in self.config.users if u.username.casefold() == name), None) if name else None

    def default_user_id(self) -> int:
        """Whose reading progress to use when no one signed in (logins off): the owner's."""
        owner = self.owner
        return owner.id if owner else 1

    @property
    def configured(self) -> bool:
        """An admin can log in (else the web UI asks to create one)."""
        return any(u.is_admin and u.password_hash for u in self.config.users)

    @staticmethod
    def _check_name(username: str) -> str:
        username = (username or "").strip()
        if not username:
            raise AuthError("Choose a user name")
        if len(username) > MAX_USERNAME:
            raise AuthError(f"User name: at most {MAX_USERNAME} characters")
        return username

    @staticmethod
    def _check_password(password: str | None) -> str:
        if len(password or "") < MIN_PASSWORD:
            raise AuthError(f"Password: at least {MIN_PASSWORD} characters")
        return password

    @classmethod
    def _check_new(cls, username: str, password: str) -> str:
        username = cls._check_name(username)
        cls._check_password(password)
        return username

    def _check_unique(self, username: str, except_id: int | None = None) -> None:
        other = self.find(username)
        if other and other.id != except_id:
            raise AuthError(f"There is already a user called {other.username}")

    def setup(self, username: str, password: str, required: str | None = None) -> User:
        """Create the admin login. Only while no admin can log in (first start, or after a reset)."""
        username = self._check_new(username, password)
        if required is not None and required not in REQUIRED_CHOICES:
            raise AuthError(f"Unknown choice: {required}")
        with self._lock:
            if self.configured:
                raise AuthError("A login already exists")
            cfg = self.config
            # After a reset the owner's account is still there without a password: take it back, so
            # its reading progress stays.
            user = self._first_admin(cfg)
            if user is not None:
                self._check_unique(username, except_id=user.id)
                user.username, user.password_hash = username, hash_password(password)
            else:
                self._check_unique(username)
                user = self._new_user(cfg, username, password, ADMIN, allow_adult=True)
            cfg.required = required or cfg.required
            self._save()
            return user

    def _new_user(self, cfg: AuthConfig, username: str, password: str, role: str, allow_adult: bool) -> User:
        user = User(id=cfg.next_user_id, username=username, password_hash=hash_password(password), role=role,
                    allow_adult=allow_adult or role == ADMIN, created_at=_now_iso())
        cfg.next_user_id += 1
        cfg.users.append(user)
        return user

    def add_user(self, username: str, password: str, role: str = READER, allow_adult: bool = False) -> User:
        username = self._check_new(username, password)
        if role not in ROLES:
            raise AuthError(f"Unknown role: {role}")
        with self._lock:
            self._check_unique(username)
            user = self._new_user(self.config, username, password, role, allow_adult)
            self._save()
            return user

    def _admins_left(self, without: int) -> int:
        return sum(1 for u in self.config.users if u.is_admin and u.password_hash and u.id != without)

    def update_user(self, user_id: int, *, username: str | None = None, password: str | None = None,
                    role: str | None = None, allow_adult: bool | None = None,
                    show_adult: bool | None | object = ..., sign_out: bool = False) -> User:
        """Change a user (admins: anyone; everyone: themselves, through :meth:`change`).

        ``show_adult=None`` means "follow ManhuaScraper's setting"; leave it out to keep it."""
        with self._lock:
            user = self.user(user_id)
            if user is None:
                raise AuthError("No such user")
            if username is not None:
                username = self._check_name(username)
                self._check_unique(username, except_id=user.id)
            if password is not None:
                self._check_password(password)
            if role is not None and role not in ROLES:
                raise AuthError(f"Unknown role: {role}")
            if role == READER and user.is_admin and not self._admins_left(user.id):
                raise AuthError("Keep at least one admin")
            if username is not None:
                user.username = username
            if password is not None:
                user.password_hash = hash_password(password)
            if role is not None:
                user.role = role
            if allow_adult is not None:
                user.allow_adult = allow_adult
            if user.is_admin:
                user.allow_adult = True
            if show_adult is not ...:
                user.show_adult = None if show_adult is None else bool(show_adult)
            if sign_out:
                user.session_nonce = secrets.token_hex(8)
            self._save()
            return user

    def delete_user(self, user_id: int) -> User:
        with self._lock:
            user = self.user(user_id)
            if user is None:
                raise AuthError("No such user")
            if user.is_admin and not self._admins_left(user.id):
                raise AuthError("Keep at least one admin")
            self.config.users.remove(user)
            self._save()
            return user

    def verify(self, username: str, password: str) -> User | None:
        """The user these credentials belong to, or None."""
        user = self.find(username)
        stored = user.password_hash if user else None
        # Hash even for an unknown name, so the answer takes as long either way.
        ok = check_password(password or "", stored or _DUMMY_HASH())
        return user if ok and stored else None

    def change(self, current_password: str, username: str | None = None, password: str | None = None,
               user_id: int | None = None) -> User:
        """Change one's own user name and/or password. A new password signs out that user's other sessions."""
        user = self.user(user_id) if user_id is not None else self.owner
        if user is None or not check_password(current_password or "", user.password_hash):
            raise AuthError("The current password is wrong")
        self._check_new(username or user.username, password or "x" * MIN_PASSWORD)
        return self.update_user(user.id, username=username or None, password=password or None)

    def set_required(self, required: str, save: bool = True) -> None:
        if required not in REQUIRED_CHOICES:
            raise AuthError(f"Unknown choice: {required}")
        self.config.required = required
        if save:
            self._save()

    def regenerate_api_key(self) -> str:
        with self._lock:
            self.config.api_key = new_api_key()
            self._save()
        return self.config.api_key

    def log_out_everywhere(self, user_id: int | None = None) -> None:
        """End sessions: of one user, or (no user) of everyone."""
        with self._lock:
            if user_id is None:
                self.config.secret = secrets.token_hex(32)
                self._save()
            else:
                self.update_user(user_id, sign_out=True)

    def reset(self) -> None:
        """Forget the admins' passwords (users, reading progress and the API key stay). The next visit
        to the web UI asks for a new admin login, which takes over the first admin account."""
        with self._lock:
            for u in self.config.users:
                if u.is_admin:
                    u.password_hash = None
            self.config.secret = secrets.token_hex(32)
            self._save()

    # ------------------------------------------------------------------ sessions and keys

    @staticmethod
    def _fingerprint(user: User) -> str:
        # Part of every cookie and token: a new password, user name or "sign out everywhere" ends older ones.
        # Without a nonce this is the pre-2.3.0 fingerprint, so old sessions of the first admin stay valid.
        base = f"{user.username}\0{user.password_hash}" + (f"\0{user.session_nonce}" if user.session_nonce else "")
        return hashlib.sha256(base.encode()).hexdigest()[:16]

    def _sign(self, payload: bytes) -> str:
        return hmac.new(self.config.secret.encode(), payload, hashlib.sha256).hexdigest()

    def make_session(self, remember: bool = False, now: float | None = None, seconds: int | None = None,
                     user: User | None = None) -> str:
        """A signed session: the cookie value, or a reader app's bearer token (``seconds=DEVICE_SECONDS``)."""
        user = user or self.owner
        if user is None:
            raise AuthError("No user to sign in")
        lifetime = seconds or (REMEMBER_SECONDS if remember else SESSION_SECONDS)
        expires = int((now or time.time()) + lifetime)
        payload = f"{expires}|{user.id}|{self._fingerprint(user)}".encode()
        return base64.urlsafe_b64encode(payload).decode().rstrip("=") + "." + self._sign(payload)

    def session_user(self, cookie: str | None, now: float | None = None) -> User | None:
        """The user of a valid session cookie or device token, else None."""
        if not cookie or "." not in cookie:
            return None
        body, sig = cookie.rsplit(".", 1)
        try:
            payload = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
            parts = payload.decode().split("|")
            expires_at = int(parts[0])
        except (ValueError, UnicodeDecodeError):
            return None
        if not hmac.compare_digest(sig, self._sign(payload)) or expires_at <= (now or time.time()):
            return None
        if len(parts) == 3:  # 2.3.0 and later: expires|user id|fingerprint
            try:
                user = self.user(int(parts[1]))
            except ValueError:
                return None
            candidates = [user] if user else []
        elif len(parts) == 2:  # before 2.3.0: expires|fingerprint, always the one (now first) admin
            candidates = [u for u in self.config.users if u.is_admin]
        else:
            return None
        for user in candidates:
            if user.password_hash and hmac.compare_digest(parts[-1], self._fingerprint(user)):
                return user
        return None

    def check_session(self, cookie: str | None, now: float | None = None) -> bool:
        return self.session_user(cookie, now) is not None

    def check_api_key(self, key: str | None) -> bool:
        return bool(key) and hmac.compare_digest(key.encode(), self.config.api_key.encode())

    def token_user(self, token: str | None) -> User | None:
        """A reader app's bearer token: a device session, or the API key (which acts as the owner)."""
        if self.check_api_key(token):
            return self.owner
        return self.session_user(token)

    def check_token(self, token: str | None) -> bool:
        return self.token_user(token) is not None

    def local_bypass(self, host: str | None) -> bool:
        return self.configured and self.config.required == REQUIRED_NOT_LOCAL and is_local_address(host)

    # ------------------------------------------------------------------ brute force

    def locked_out(self, host: str | None, now: float | None = None) -> int:
        """Seconds this address must wait before trying another password (0: go ahead)."""
        now = now or time.time()
        tries = [t for t in self._failures.get(host or "", []) if now - t < LOCKOUT_SECONDS]
        self._failures[host or ""] = tries
        return int(LOCKOUT_SECONDS - (now - tries[0])) + 1 if len(tries) >= MAX_FAILURES else 0

    def failed(self, host: str | None, now: float | None = None) -> None:
        self._failures.setdefault(host or "", []).append(now or time.time())
        if len(self._failures) > 10_000:  # never grow without bound
            self._failures.clear()

    def succeeded(self, host: str | None) -> None:
        self._failures.pop(host or "", None)
