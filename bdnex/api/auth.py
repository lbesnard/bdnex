"""Who may use the server: the token, the user name and password (HTTP Basic or a session cookie), and a limit on
wrong guesses.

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
import secrets
import threading
import time
from pathlib import Path
from typing import Optional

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
        """Called with the lock held. Written to a side file and moved into place (a stop in the middle never leaves half a file), readable by the user only."""
        if self._path is None:
            return
        try:
            side = self._path.with_name(self._path.name + ".tmp")
            fd = os.open(side, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(self._until, handle)
            os.replace(side, self._path)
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


def basic_credentials(value: str) -> tuple[str, str]:
    """``(user, password)`` from the base64 part of ``Authorization: Basic ...``; ``("", "")`` when it is not valid."""
    try:
        name, _, secret = base64.b64decode(value, validate=True).decode("utf-8").partition(":")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return "", ""
    return name, secret


def login_ok(name: str, secret: str, username: str, password: str) -> bool:
    return same(name, username) & same(secret, password)  # both always compared
