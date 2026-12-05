"""Login, sessions and the API key (Sonarr-style "Forms" authentication).

Everything lives in ``auth.json`` in the data folder, next to the database:

* the user name and a salted PBKDF2-SHA256 hash of the password (never the
  password itself),
* the API key, for scripts and the iCal feed (``X-Api-Key`` header or
  ``?apikey=``),
* a random secret that signs the session cookie, and
* whether a login is also needed from the home network.

A fresh install, or an update from a version without logins, has no user
yet: the web UI then asks to create one before anything else works.
``manhuascraper auth reset`` (or deleting ``auth.json``) brings that screen
back when the password is forgotten.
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
from dataclasses import asdict, dataclass, field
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


@dataclass
class AuthConfig:
    username: str | None = None
    password_hash: str | None = None
    api_key: str = field(default_factory=new_api_key)
    secret: str = field(default_factory=lambda: secrets.token_hex(32))
    required: str = REQUIRED_ALWAYS


class AuthError(ValueError):
    pass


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
            if cfg.required not in REQUIRED_CHOICES:
                cfg.required = REQUIRED_ALWAYS
            if not cfg.api_key or not cfg.secret:
                cfg.api_key = cfg.api_key or new_api_key()
                cfg.secret = cfg.secret or secrets.token_hex(32)
                self._save(cfg)
        else:
            self._save(cfg)  # the API key exists from the first start
        self._mtime = self.path.stat().st_mtime_ns
        return cfg

    def _save(self, cfg: AuthConfig | None = None) -> None:
        cfg = cfg or self._config
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        # Only the app's own user may read it: it holds the API key and the cookie secret.
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(asdict(cfg), f, indent=2)
        os.replace(tmp, self.path)
        self._mtime = self.path.stat().st_mtime_ns

    # ------------------------------------------------------------------ credentials

    @property
    def configured(self) -> bool:
        return bool(self.config.username and self.config.password_hash)

    @staticmethod
    def _check_new(username: str, password: str) -> str:
        username = (username or "").strip()
        if not username:
            raise AuthError("Choose a user name")
        if len(username) > MAX_USERNAME:
            raise AuthError(f"User name: at most {MAX_USERNAME} characters")
        if len(password or "") < MIN_PASSWORD:
            raise AuthError(f"Password: at least {MIN_PASSWORD} characters")
        return username

    def setup(self, username: str, password: str, required: str | None = None) -> None:
        """Create the login. Only while there is none (first start, or after a reset)."""
        username = self._check_new(username, password)
        if required is not None and required not in REQUIRED_CHOICES:
            raise AuthError(f"Unknown choice: {required}")
        with self._lock:
            if self.configured:
                raise AuthError("A login already exists")
            cfg = self.config
            cfg.username = username
            cfg.password_hash = hash_password(password)
            cfg.required = required or cfg.required
            self._save()

    def verify(self, username: str, password: str) -> bool:
        if not self.configured:
            return False
        name_ok = hmac.compare_digest((username or "").strip().casefold().encode(),
                                      self.config.username.casefold().encode())
        return check_password(password or "", self.config.password_hash) and name_ok

    def change(self, current_password: str, username: str | None = None, password: str | None = None) -> None:
        """Change the user name and/or password. Every other session is logged out by a new password."""
        if not check_password(current_password or "", self.config.password_hash):
            raise AuthError("The current password is wrong")
        new_name = self._check_new(username or self.config.username, password or "x" * MIN_PASSWORD)
        with self._lock:
            self.config.username = new_name
            if password:
                self.config.password_hash = hash_password(password)
            self._save()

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

    def log_out_everywhere(self) -> None:
        with self._lock:
            self.config.secret = secrets.token_hex(32)
            self._save()

    def reset(self) -> None:
        """Forget the user name and password (the API key stays). The next visit asks for new ones."""
        with self._lock:
            self.config.username = None
            self.config.password_hash = None
            self.config.secret = secrets.token_hex(32)
            self._save()

    # ------------------------------------------------------------------ sessions and keys

    def _fingerprint(self) -> str:
        # Part of every cookie: a new password (or user name) ends all older sessions.
        return hashlib.sha256(f"{self.config.username}\0{self.config.password_hash}".encode()).hexdigest()[:16]

    def _sign(self, payload: bytes) -> str:
        return hmac.new(self.config.secret.encode(), payload, hashlib.sha256).hexdigest()

    def make_session(self, remember: bool = False, now: float | None = None, seconds: int | None = None) -> str:
        """A signed session: the cookie value, or a reader app's bearer token (``seconds=DEVICE_SECONDS``)."""
        lifetime = seconds or (REMEMBER_SECONDS if remember else SESSION_SECONDS)
        expires = int((now or time.time()) + lifetime)
        payload = f"{expires}|{self._fingerprint()}".encode()
        return base64.urlsafe_b64encode(payload).decode().rstrip("=") + "." + self._sign(payload)

    def check_session(self, cookie: str | None, now: float | None = None) -> bool:
        if not cookie or not self.configured or "." not in cookie:
            return False
        body, sig = cookie.rsplit(".", 1)
        try:
            payload = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
            expires, fingerprint = payload.decode().split("|")
            expires_at = int(expires)
        except ValueError:
            return False
        return (hmac.compare_digest(sig, self._sign(payload)) and expires_at > (now or time.time())
                and hmac.compare_digest(fingerprint, self._fingerprint()))

    def check_api_key(self, key: str | None) -> bool:
        return bool(key) and hmac.compare_digest(key.encode(), self.config.api_key.encode())

    def check_token(self, token: str | None) -> bool:
        """A reader app's bearer token: a device session, or the API key."""
        return self.check_api_key(token) or self.check_session(token)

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
