"""Accounts, password hashing, login sessions and login rate limiting.

Standard library only. Design notes:
  * Passwords are never stored. Only a salted scrypt hash is kept
    (PBKDF2 is the fallback if this Python's OpenSSL lacks scrypt).
  * Login tokens are random 256-bit values. Only their SHA-256 digest is
    stored on the server, so a leaked sessions file can't be used to log in.
  * Every user has a random "uid". Sessions remember it, so deleting a user
    or changing their password instantly invalidates all of their old tokens.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import tempfile
import threading
import time
from pathlib import Path
from typing import Optional

USERNAME_RE = re.compile(r"^[a-z0-9_.-]{1,32}$")
MIN_PASSWORD_LEN = 8
MAX_PASSWORD_LEN = 1024
SESSION_LIFETIME = 30 * 24 * 3600   # a token stays valid this long after its last use
RENEW_AFTER = 3600                  # ...and is extended at most once an hour


def normalize_username(name: object) -> Optional[str]:
    """Lower-case and validate. Returns None if the name isn't allowed."""
    if not isinstance(name, str):
        return None
    name = name.strip().lower()
    return name if USERNAME_RE.match(name) else None


def check_password_rules(password: str) -> None:
    if len(password) < MIN_PASSWORD_LEN:
        raise ValueError(f"Password must be at least {MIN_PASSWORD_LEN} characters.")
    if len(password) > MAX_PASSWORD_LEN:
        raise ValueError(f"Password must be at most {MAX_PASSWORD_LEN} characters.")


def atomic_write_json(path: Path, data: object) -> None:
    """Write JSON so a crash can never leave a half-written file (file mode 0600)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ----------------------------------------------------------------------
# Password hashing
# ----------------------------------------------------------------------
def _new_kdf() -> dict:
    if hasattr(hashlib, "scrypt"):
        return {"name": "scrypt", "n": 2**15, "r": 8, "p": 1}
    return {"name": "pbkdf2", "iterations": 600_000}


def _derive(password: str, salt: bytes, kdf: dict) -> bytes:
    raw = password.encode("utf-8")
    if kdf["name"] == "scrypt":
        return hashlib.scrypt(raw, salt=salt, n=kdf["n"], r=kdf["r"], p=kdf["p"],
                              dklen=32, maxmem=128 * 1024 * 1024)
    return hashlib.pbkdf2_hmac("sha256", raw, salt, kdf["iterations"], dklen=32)


_DUMMY_KDF = _new_kdf()
_DUMMY_SALT = os.urandom(16)


def _make_record(password: str) -> dict:
    salt, kdf = os.urandom(16), _new_kdf()
    return {
        "salt": salt.hex(),
        "hash": _derive(password, salt, kdf).hex(),
        "kdf": kdf,
        "uid": secrets.token_hex(8),   # changes whenever the password changes
    }


# ----------------------------------------------------------------------
# Users
# ----------------------------------------------------------------------
class UserStore:
    """users.json on disk. Re-read automatically when the file changes, so the
    command-line tool can add or remove users while the server is running."""

    def __init__(self, path: Path):
        self._path = Path(path)
        self._lock = threading.Lock()
        self._mtime: Optional[int] = None
        self._users: dict = {}
        with self._lock:
            self._reload()

    def _reload(self) -> None:
        try:
            mtime = self._path.stat().st_mtime_ns
        except FileNotFoundError:
            self._users, self._mtime = {}, None
            return
        if mtime == self._mtime:
            return
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            self._users = data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            self._users = {}
        self._mtime = mtime

    def _write(self) -> None:
        atomic_write_json(self._path, self._users)
        self._mtime = self._path.stat().st_mtime_ns

    def list_users(self) -> list[str]:
        with self._lock:
            self._reload()
            return sorted(self._users)

    def uid(self, username: str) -> Optional[str]:
        with self._lock:
            self._reload()
            record = self._users.get(username)
            return record.get("uid") if record else None

    def exists(self, username: str) -> bool:
        return self.uid(username) is not None

    def add_user(self, username: str, password: str) -> str:
        name = normalize_username(username)
        if name is None:
            raise ValueError("Usernames may use letters, numbers, dot, dash and underscore (max 32).")
        check_password_rules(password)
        with self._lock:
            self._reload()
            if name in self._users:
                raise ValueError(f"User '{name}' already exists.")
            self._users[name] = _make_record(password)
            self._write()
        return name

    def set_password(self, username: str, password: str) -> None:
        name = normalize_username(username)
        check_password_rules(password)
        with self._lock:
            self._reload()
            if name is None or name not in self._users:
                raise ValueError("No such user.")
            self._users[name] = _make_record(password)   # new uid: old sessions die
            self._write()

    def delete_user(self, username: str) -> bool:
        name = normalize_username(username)
        with self._lock:
            self._reload()
            if name is None or name not in self._users:
                return False
            del self._users[name]
            self._write()
            return True

    def verify(self, username: object, password: str) -> Optional[str]:
        """Return the normalized username if the password is right, else None.
        Unknown users cost the same hashing work, so timing doesn't reveal them."""
        name = normalize_username(username)
        with self._lock:
            self._reload()
            record = self._users.get(name) if name else None
        if record is None:
            _derive(password, _DUMMY_SALT, _DUMMY_KDF)
            return None
        try:
            salt = bytes.fromhex(record["salt"])
            expected = bytes.fromhex(record["hash"])
            candidate = _derive(password, salt, record["kdf"])
        except (KeyError, ValueError, TypeError):
            return None
        return name if hmac.compare_digest(candidate, expected) else None


# ----------------------------------------------------------------------
# Sessions (login tokens)
# ----------------------------------------------------------------------
def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class SessionStore:
    def __init__(self, path: Path, lifetime: float = SESSION_LIFETIME):
        self._path = Path(path)
        self._lifetime = lifetime
        self._lock = threading.Lock()
        self._sessions: dict = {}
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self._sessions = data
        except (OSError, json.JSONDecodeError):
            pass
        with self._lock:
            self._purge(time.time())

    def _purge(self, now: float) -> None:
        stale = [k for k, s in self._sessions.items() if s.get("expires", 0) < now]
        for key in stale:
            del self._sessions[key]
        if stale:
            self._save()

    def _save(self) -> None:
        atomic_write_json(self._path, self._sessions)

    def create(self, username: str, uid: str) -> tuple[str, float]:
        token = secrets.token_urlsafe(32)
        now = time.time()
        expires = now + self._lifetime
        with self._lock:
            self._purge(now)
            self._sessions[_digest(token)] = {"user": username, "uid": uid, "expires": expires}
            self._save()
        return token, expires

    def lookup(self, token: str) -> Optional[tuple[str, str]]:
        """Return (username, uid) for a valid token, extending its life if it's been a while."""
        key, now = _digest(token), time.time()
        with self._lock:
            session = self._sessions.get(key)
            if session is None:
                return None
            if session["expires"] < now:
                del self._sessions[key]
                self._save()
                return None
            if now + self._lifetime - session["expires"] > RENEW_AFTER:
                session["expires"] = now + self._lifetime
                self._save()
            return session["user"], session["uid"]

    def revoke(self, token: str) -> None:
        with self._lock:
            if self._sessions.pop(_digest(token), None) is not None:
                self._save()


# ----------------------------------------------------------------------
# Brute-force protection
# ----------------------------------------------------------------------
class LoginRateLimiter:
    """After `max_failures` wrong passwords within `window` seconds, a key
    (an IP address or a username) is locked out for `lockout` seconds."""

    def __init__(self, max_failures: int = 5, window: float = 300.0, lockout: float = 60.0):
        self._max, self._window, self._lockout = max_failures, window, lockout
        self._lock = threading.Lock()
        self._failures: dict[str, list[float]] = {}
        self._locked_until: dict[str, float] = {}

    def blocked_for(self, key: str) -> float:
        with self._lock:
            return max(0.0, self._locked_until.get(key, 0.0) - time.time())

    def record_failure(self, key: str) -> None:
        now = time.time()
        with self._lock:
            if len(self._failures) > 5000:  # don't let attackers grow this forever
                self._failures = {k: v for k, v in self._failures.items()
                                  if v and now - v[-1] < self._window}
                self._locked_until = {k: t for k, t in self._locked_until.items() if t > now}
            recent = [t for t in self._failures.get(key, []) if now - t < self._window]
            recent.append(now)
            if len(recent) >= self._max:
                self._locked_until[key] = now + self._lockout
                recent = []
            self._failures[key] = recent

    def record_success(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)
