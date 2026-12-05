"""The login of the web UI, sessions and the API key (Sonarr-style "Forms" authentication).

ManhuaScraper has one login: its owner, who runs it. Readers do not sign in
here: ManhuaReader keeps its own accounts and reading state, and reads the
library with the API key (see :mod:`manhuascraper.content`).

Everything lives in ``auth.json`` in the data folder, next to the database:

* the login: a user name and a salted PBKDF2-SHA256 hash of the password
  (never the password itself). It is written both as the top-level
  ``username``/``password_hash`` (read by every version) and as the only
  entry of ``users`` (read by 2.3.0 to 2.4.x, so a downgrade still works),
* the API key, for ManhuaReader, scripts and the iCal feed (``X-Api-Key``
  header or ``?apikey=``),
* a random secret that signs the session cookie, and
* ``required``: always ``enabled`` (a login is needed everywhere).

2.3.0 to 2.4.x kept several users (admins and readers) here. 3.0.0 keeps the
first admin as the login and moves everyone into ``former_users``, which
ManhuaReader imports once (with their reading progress) through
``/api/content/reader-export``. Their passwords then work in ManhuaReader.

A fresh install has no login yet: the web UI asks to create one before
anything else works. ``manhuascraper auth reset`` (or deleting ``auth.json``)
brings that screen back when the password is forgotten; ``manhuascraper auth
passwd`` sets it from the shell.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

#: Where a login is needed: everywhere. "disabled_for_local" (no login from the home network) was removed in 2.4.1.
REQUIRED_ALWAYS = "enabled"
REQUIRED_CHOICES = (REQUIRED_ALWAYS,)

COOKIE = "ms_session"
#: "Remember me" keeps the session for this long; without it the cookie lasts until the browser closes
#: (and the server still drops it after a day).
REMEMBER_SECONDS = 30 * 24 * 3600
SESSION_SECONDS = 24 * 3600

MIN_PASSWORD = 8
MAX_USERNAME = 64
#: OWASP's 2023 advice for PBKDF2-SHA256. A login takes a fraction of a second on a NAS.
ITERATIONS = 600_000

#: Wrong passwords from one address before it has to wait, and for how long.
MAX_FAILURES = 10
LOCKOUT_SECONDS = 15 * 60

#: Written as the login's role in ``users``, so 2.3.0 to 2.4.x still see it as their admin after a downgrade.
ADMIN = "admin"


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


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


@dataclass
class User:
    """The login. ``id`` stays what it was in 2.3.0 to 2.4.x (1 on most installs), so sessions survive."""

    id: int
    username: str
    password_hash: str | None = None
    #: Changed by "Log out everywhere": part of the session fingerprint.
    session_nonce: str = ""
    created_at: str | None = None

    def stored(self) -> dict:
        # role and allow_adult: what 2.3.0 to 2.4.x need to see this login as their admin
        return {**asdict(self), "role": ADMIN, "allow_adult": True, "show_adult": None}


@dataclass
class AuthConfig:
    username: str | None = None
    password_hash: str | None = None
    api_key: str = field(default_factory=new_api_key)
    secret: str = field(default_factory=lambda: secrets.token_hex(32))
    required: str = REQUIRED_ALWAYS
    #: The login (none yet, or one). A list, as 2.3.0 to 2.4.x wrote it.
    users: list[User] = field(default_factory=list)
    next_user_id: int = 1
    #: The accounts of 2.3.0 to 2.4.x, as they were, for ManhuaReader to import (with password hashes).
    former_users: list[dict] = field(default_factory=list)


class AuthError(ValueError):
    pass


def _user_from_dict(data: dict) -> User | None:
    try:
        u = User(id=int(data.get("id", 1)), username=data.get("username"), password_hash=data.get("password_hash"),
                 session_nonce=data.get("session_nonce") or "", created_at=data.get("created_at"))
    except (TypeError, ValueError):
        return None
    return u if isinstance(u.username, str) and u.username else None


def _owner_of(raw_users: list[dict]) -> dict | None:
    """The account that stays the login: the admin with the lowest id (with a password, if any admin has one)."""
    admins = [d for d in raw_users if d.get("role", ADMIN) == ADMIN]
    admins.sort(key=lambda d: (not d.get("password_hash"), int(d.get("id") or 0)))
    return admins[0] if admins else None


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
                cfg.required = REQUIRED_ALWAYS  # also "disabled_for_local" from before 2.4.1
                repair = True
            if not cfg.api_key or not cfg.secret:
                cfg.api_key = cfg.api_key or new_api_key()
                cfg.secret = cfg.secret or secrets.token_hex(32)
                repair = True
            if not isinstance(cfg.former_users, list):
                cfg.former_users = []
            raw = [d for d in (cfg.users if isinstance(cfg.users, list) else []) if isinstance(d, dict)]
            if "users" not in data and cfg.username:
                # before 2.3.0: the one login, id 1 (the fingerprint has no nonce, so sessions keep working)
                raw = [{"id": 1, "username": cfg.username, "password_hash": cfg.password_hash, "role": ADMIN}]
                repair = True
            if "users" in data and "former_users" not in data:
                # 2.3.0 to 2.4.x: keep everyone for ManhuaReader's import, the first admin stays the login
                cfg.former_users = [dict(d) for d in raw]
                owner = _owner_of(raw)
                raw = [owner] if owner else []
                repair = True
            cfg.users = [u for u in (_user_from_dict(d) for d in raw[:1]) if u]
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
        owner = cfg.users[0] if cfg.users else None
        cfg.username = owner.username if owner else None
        cfg.password_hash = owner.password_hash if owner else None
        data = {**asdict(cfg), "users": [u.stored() for u in cfg.users]}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        # Only the app's own user may read it: it holds the API key and the cookie secret.
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, self.path)
        self._mtime = self.path.stat().st_mtime_ns

    # ------------------------------------------------------------------ the login

    @property
    def owner(self) -> User | None:
        """The login (None before one is made)."""
        users = self.config.users
        return users[0] if users else None

    @property
    def configured(self) -> bool:
        """A login exists (else the web UI asks to create one)."""
        owner = self.owner
        return bool(owner and owner.password_hash)

    @property
    def former_users(self) -> list[dict]:
        """Accounts of 2.3.0 to 2.4.x, for ManhuaReader's import."""
        return list(self.config.former_users)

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

    def setup(self, username: str, password: str, required: str | None = None) -> User:
        """Create the login. Only while there is none (first start, or after a reset)."""
        username = self._check_name(username)
        self._check_password(password)
        if required is not None and required not in REQUIRED_CHOICES:
            raise AuthError("A login is always needed")
        with self._lock:
            if self.configured:
                raise AuthError("A login already exists")
            cfg = self.config
            user = self.owner
            if user is not None:  # after a reset: same account (same id), new name and password
                user.username, user.password_hash = username, hash_password(password)
            else:
                user = User(id=cfg.next_user_id, username=username, password_hash=hash_password(password),
                            created_at=_now_iso())
                cfg.next_user_id += 1
                cfg.users = [user]
            self._save()
            return user

    def verify(self, username: str, password: str) -> User | None:
        """The login, if these are its credentials, else None."""
        owner = self.owner
        name_ok = bool(owner) and owner.username.casefold() == (username or "").strip().casefold()
        stored = owner.password_hash if name_ok else None
        # Hash even for a wrong name, so the answer takes as long either way.
        ok = check_password(password or "", stored or _DUMMY_HASH())
        return owner if ok and stored else None

    def set_password(self, password: str, username: str | None = None) -> User:
        """Set the login's password (and user name) without the old one: ``manhuascraper auth passwd``.
        Signs out every session."""
        self._check_password(password)
        with self._lock:
            user = self.owner
            if user is None:
                raise AuthError("There is no login yet: open the web UI to create one")
            if username is not None:
                user.username = self._check_name(username)
            user.password_hash = hash_password(password)
            self._save()
            return user

    def change(self, current_password: str, username: str | None = None, password: str | None = None) -> User:
        """Change the user name and/or password. A new password signs out other sessions."""
        user = self.owner
        if user is None or not check_password(current_password or "", user.password_hash):
            raise AuthError("The current password is wrong")
        new_name = self._check_name(username) if username else None
        if password:
            self._check_password(password)
        with self._lock:
            if new_name:
                user.username = new_name
            if password:
                user.password_hash = hash_password(password)
            self._save()
            return user

    def set_required(self, required: str, save: bool = True) -> None:
        if required not in REQUIRED_CHOICES:
            raise AuthError("A login is always needed")
        self.config.required = required
        if save:
            self._save()

    def regenerate_api_key(self) -> str:
        with self._lock:
            self.config.api_key = new_api_key()
            self._save()
        return self.config.api_key

    def log_out_everywhere(self) -> None:
        """End every session (this browser gets a new cookie from the caller)."""
        with self._lock:
            owner = self.owner
            if owner is not None:
                owner.session_nonce = secrets.token_hex(8)
            self._save()

    def reset(self) -> None:
        """Forget the password (the API key stays). The next visit to the web UI asks for a new login."""
        with self._lock:
            owner = self.owner
            if owner is not None:
                owner.password_hash = None
            self.config.secret = secrets.token_hex(32)
            self._save()

    # ------------------------------------------------------------------ sessions and keys

    @staticmethod
    def _fingerprint(user: User) -> str:
        # Part of every cookie: a new password, user name or "log out everywhere" ends older ones.
        # Without a nonce this is the pre-2.3.0 fingerprint, so old sessions stay valid.
        base = f"{user.username}\0{user.password_hash}" + (f"\0{user.session_nonce}" if user.session_nonce else "")
        return hashlib.sha256(base.encode()).hexdigest()[:16]

    def _sign(self, payload: bytes) -> str:
        return hmac.new(self.config.secret.encode(), payload, hashlib.sha256).hexdigest()

    def make_session(self, remember: bool = False, now: float | None = None) -> str:
        """A signed session cookie for the login."""
        user = self.owner
        if user is None:
            raise AuthError("No login yet")
        lifetime = REMEMBER_SECONDS if remember else SESSION_SECONDS
        expires = int((now or time.time()) + lifetime)
        payload = f"{expires}|{user.id}|{self._fingerprint(user)}".encode()
        return base64.urlsafe_b64encode(payload).decode().rstrip("=") + "." + self._sign(payload)

    def session_user(self, cookie: str | None, now: float | None = None) -> User | None:
        """The login, if this is one of its valid session cookies, else None."""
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
        user = self.owner
        if user is None or not user.password_hash:
            return None
        if len(parts) == 3:  # 2.3.0 and later: expires|user id|fingerprint
            if parts[1] != str(user.id):
                return None
        elif len(parts) != 2:  # before 2.3.0: expires|fingerprint
            return None
        return user if hmac.compare_digest(parts[-1], self._fingerprint(user)) else None

    def check_session(self, cookie: str | None, now: float | None = None) -> bool:
        return self.session_user(cookie, now) is not None

    def check_api_key(self, key: str | None) -> bool:
        return bool(key) and hmac.compare_digest(key.encode(), self.config.api_key.encode())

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
