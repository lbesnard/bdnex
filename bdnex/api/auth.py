"""Who may use the server: the token, the user name and password (HTTP Basic or a session cookie), the API keys made on
the Settings page, and a limit on wrong guesses.

A session is a random value. The server keeps only its hash and its end time, in a small file beside the library (a volume in Docker), so
a restart of the server or of the container does not log anybody out; logging out, or the end time, ends it at once.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

COOKIE = "bdnex_session"
MAX_FAILURES = 5          # wrong guesses from one place ...
WINDOW = 300              # ... within this many seconds lock it out ...
LOCK = 300                # ... for this many seconds


def same(given: str, expected: str) -> bool:
    return hmac.compare_digest(given.encode(), expected.encode())


class Throttle:
    """Counts wrong guesses per client; after :data:`MAX_FAILURES` the client waits. A right guess resets it."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._failures: dict[str, list[float]] = {}
        self._locked: dict[str, float] = {}

    def wait(self, who: str) -> int:
        """Seconds this client still has to wait (0: it may try)."""
        until = self._locked.get(who, 0.0)
        left = until - self._clock()
        if left <= 0:
            self._locked.pop(who, None)
            return 0
        return int(left) + 1

    def failed(self, who: str) -> None:
        now = self._clock()
        recent = [t for t in self._failures.get(who, []) if now - t < WINDOW] + [now]
        self._failures[who] = recent
        if len(recent) >= MAX_FAILURES:
            self._locked[who] = now + LOCK
            self._failures.pop(who, None)
        if len(self._failures) > 5000:  # a flood of different addresses must not fill the memory
            self._failures.clear()

    def succeeded(self, who: str) -> None:
        self._failures.pop(who, None)


SHORT_SESSION_HOURS = 12  # a login without "remember me"


def _digest(token: str) -> str:
    """What is kept of a session: the cookie itself is never written down (a copy of the file cannot be used to log in)."""
    return hashlib.sha256(token.encode()).hexdigest()


def _keep(path: Path, data: Any) -> None:
    """Written to a side file and moved into place (a stop in the middle never leaves half a file), readable by the user only."""
    side = path.with_name(path.name + ".tmp")
    fd = os.open(side, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(data, handle)
    os.replace(side, path)


class Sessions:
    def __init__(self, hours: float, clock=time.time, path: Optional[Path] = None):
        self.ttl = max(0.01, hours) * 3600
        self._clock = clock
        self._path = path
        self._lock = threading.Lock()
        self._until: dict[str, float] = {}  # hash of the cookie -> when the session ends
        self._load()

    def _load(self) -> None:
        """The sessions of before a restart (the ones that have not ended). A missing or damaged file is no session: everybody logs in once."""
        if self._path is None:
            return
        try:
            stored = json.loads(self._path.read_text(encoding="utf-8"))
            now = self._clock()
            self._until = {k: float(v) for k, v in stored.items() if isinstance(k, str) and float(v) > now}
        except FileNotFoundError:
            pass
        except (OSError, ValueError, AttributeError) as err:
            logger.warning("the sessions file %s could not be read (%s): everybody has to log in again", self._path, err)

    def _save(self) -> None:
        """Called with the lock held."""
        if self._path is None:
            return
        try:
            _keep(self._path, self._until)
        except OSError as err:  # (a folder that cannot be written: sessions then last until the server stops, as they used to)
            logger.warning("the sessions could not be saved to %s (%s): a restart will log everybody out", self._path, err)

    def start(self, remember: bool = True) -> str:
        """A new session. Without `remember` it is short (the browser also drops its cookie when it closes)."""
        now = self._clock()
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._until = {k: v for k, v in self._until.items() if v > now}
            self._until[_digest(token)] = now + (self.ttl if remember else min(self.ttl, SHORT_SESSION_HOURS * 3600))
            self._save()
        return token

    def valid(self, token: Optional[str]) -> bool:
        return bool(token) and self._until.get(_digest(token), 0) > self._clock()

    def end(self, token: Optional[str]) -> None:
        with self._lock:
            if self._until.pop(_digest(token or ""), None) is not None:
                self._save()


# What a key may do, each level with those before it. A login (password or `api.token`) is always "full".
ACCESS = {
    "read": "Look, search, read and download. Changes nothing.",
    "change": "Also edit the library and run tasks (import, write, move). What it removes goes to the trash.",
    "full": "Everything a login can do: also the settings, the API keys, deleting for good, restoring and resetting the library.",
}
KEY_SHAPE = re.compile(r"bdnex_[A-Za-z0-9_-]{43}")
USED_EVERY = 600  # seconds: "last used" is written at most this often (a page asks many things a minute)


def covers(access: str, needed: str) -> bool:
    levels = list(ACCESS)
    return levels.index(access) >= levels.index(needed)


class Keys:
    """The API keys: random values made on the Settings page, each with a name, a level of :data:`ACCESS` and maybe an end. Only their hashes are kept."""

    def __init__(self, path: Path, clock=time.time):
        self._path, self._clock = path, clock
        self._lock = threading.Lock()
        self._keys: dict[str, dict[str, Any]] = {}  # hash -> id, name, access, hint, created, expires, used
        self._written: dict[str, float] = {}        # hash -> the "last used" that is on the disk
        try:
            stored = json.loads(path.read_text(encoding="utf-8"))
            for digest, key in stored.items():
                if key["access"] not in ACCESS:
                    raise ValueError(f"unknown access {key['access']!r}")
                self._keys[digest] = {name: key[name] for name in ("id", "name", "access", "hint", "created", "expires", "used")}
        except FileNotFoundError:
            pass
        except (OSError, ValueError, AttributeError, KeyError, TypeError) as err:
            self._keys = {}
            logger.warning("the API keys file %s could not be read (%s): no API key works until it is repaired or new keys are made", path, err)

    def __bool__(self) -> bool:
        return bool(self._keys)

    def listed(self) -> list[dict[str, Any]]:
        """What can be shown of them (never the key, nor its hash), newest first."""
        now = self._clock()
        return [{**key, "expired": key["expires"] is not None and key["expires"] <= now} for key in sorted(self._keys.values(), key=lambda k: -k["created"])]

    def create(self, name: str, access: str, days: Optional[int] = None) -> tuple[str, dict[str, Any]]:
        """``(the key, what is kept of it)``: the only time the key itself is known. Raises ``ValueError`` (a bad name or access), ``OSError`` (not saved: no key was made)."""
        name = " ".join(name.split())
        if not name or len(name) > 60 or not name.isprintable():
            raise ValueError("a key needs a name of 1 to 60 characters")
        if access not in ACCESS:
            raise ValueError(f"access is one of {', '.join(ACCESS)}")
        if days is not None and not 1 <= days <= 3650:
            raise ValueError("a key ends after 1 to 3650 days, or never")
        value, now = "bdnex_" + secrets.token_urlsafe(32), self._clock()
        with self._lock:
            if any(key["name"].casefold() == name.casefold() for key in self._keys.values()):
                raise ValueError(f"there is already a key named {name}")
            key = {"id": secrets.token_hex(6), "name": name, "access": access, "hint": value[-4:], "created": now,
                   "expires": now + days * 86400 if days else None, "used": None}
            keys = {**self._keys, _digest(value): key}
            _keep(self._path, keys)
            self._keys = keys
        return value, dict(key)

    def revoke(self, key_id: str) -> Optional[dict[str, Any]]:
        """The key that no longer works, or ``None`` when there is none. It stops at once; an ``OSError`` says it would work again after a restart."""
        with self._lock:
            digest = next((digest for digest, key in self._keys.items() if key["id"] == key_id), None)
            if digest is None:
                return None
            keys = dict(self._keys)
            gone = keys.pop(digest)
            self._keys = keys
            _keep(self._path, keys)
        return gone

    def find(self, value: str) -> Optional[dict[str, Any]]:
        """The key this is, when it exists and has not ended; it is then noted as used."""
        if not KEY_SHAPE.fullmatch(value):
            return None
        digest, now = _digest(value), self._clock()
        key = self._keys.get(digest)
        if key is None or (key["expires"] is not None and key["expires"] <= now):
            return None
        key["used"] = now
        if now - self._written.get(digest, 0) >= USED_EVERY:
            with self._lock:
                self._written[digest] = now
                try:
                    _keep(self._path, self._keys)
                except OSError as err:  # (only the "last used" is lost)
                    logger.debug("when an API key was used could not be saved: %s", err)
        return key


def basic_credentials(value: str) -> tuple[str, str]:
    """``(user, password)`` from the base64 part of ``Authorization: Basic ...``; ``("", "")`` when it is not valid."""
    try:
        name, _, secret = base64.b64decode(value, validate=True).decode("utf-8").partition(":")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return "", ""
    return name, secret


def login_ok(name: str, secret: str, username: str, password: str) -> bool:
    return same(name, username) & same(secret, password)  # both always compared
