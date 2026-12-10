"""The request scheduler: every request to the web waits here for an *egress* (the way out: a FlareSolverr endpoint, or this machine) and for that
egress's pause. Threads only ask (``Scheduler.run``) and wait; nothing else in bdnex sleeps before a request.

Why the pause belongs to the egress and not to the worker: it exists so that one address is not asked again too soon (and the site behind it is not
hit in a burst). After each request an egress is left alone for a random pause; a request takes the free egress that has rested longest and waits only
for what is left of that egress's pause. So several egresses work side by side, each at its own pace, one request at a time per egress, and a slow
one does not hold the others back. Requests are served in the order they came.

A *channel* is one ``Scheduler``: the pages have theirs (the FlareSolverr endpoints), and the covers and sitemaps share another (this machine: a cover
is a plain request, a browser-based fetcher cannot return a picture's bytes).
"""

from __future__ import annotations

import itertools
import logging
import random
import threading
import time
from typing import Callable, Iterable, Optional

logger = logging.getLogger(__name__)

DOWN_FOR = 60.0  # seconds an egress that failed is left alone while the others work


class FetchStopped(OSError):
    """The import was stopped while a request waited for its egress's pause (or for a free egress): nothing was sent."""


class AllFailed(Exception):
    """Every egress that was tried failed (``problems``: one line each)."""

    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


_REAL_SLEEP = time.sleep


def _wait(seconds: float, stopped: Optional[threading.Event]) -> bool:
    """Rest ``seconds``; True when the import was stopped meanwhile. The wait ends at once on a stop; a ``time.sleep`` that was replaced (the tests
    do, so that no test waits) is the one that is called, as it always was."""
    if stopped is None or time.sleep is not _REAL_SLEEP:
        time.sleep(seconds)
        return bool(stopped is not None and stopped.is_set())
    return stopped.wait(seconds)


class Scheduler:
    def __init__(self, name: str = ""):
        self.name = name
        self.ready: dict[str, float] = {}   # egress -> when its pause ends
        self.busy: set[str] = set()         # egresses with a request in flight (or waiting out their pause for one)
        self.down: dict[str, float] = {}    # egress -> when it last failed
        self.served: dict[str, int] = {}    # egress -> requests it made
        self.turn = itertools.count()       # which egress starts the next request: the load is spread round-robin
        self._tickets = itertools.count()
        self._waiting: dict[int, frozenset] = {}  # ticket -> the egresses that request may use, in the order it came
        self._cond = threading.Condition()

    # -- state ---------------------------------------------------------------------------------------------------------------------------------
    def waiting(self) -> int:
        """Requests that wait for an egress now."""
        with self._cond:
            return len(self._waiting)

    def _is_down(self, egress: str, now: float) -> bool:
        return now - self.down.get(egress, -DOWN_FOR) < DOWN_FOR

    def _order(self, egresses: list[str]) -> list[str]:
        start = next(self.turn) % len(egresses)
        return egresses[start:] + egresses[:start]

    def _acquire(self, egresses: list[str], stopped: Optional[threading.Event]) -> tuple[str, float]:
        """Reserve the egress to use next: not busy, healthy first, the one whose pause ends first. Waits (in line) for one to be free.
        Returns ``(egress, seconds left of its pause)``."""
        allowed = frozenset(egresses)
        with self._cond:
            ticket = next(self._tickets)
            self._waiting[ticket] = allowed
            try:
                while True:
                    if stopped is not None and stopped.is_set():
                        raise FetchStopped("the import was stopped")
                    free = [e for e in self._order(egresses) if e not in self.busy]
                    # those in front of this request take their share of the free egresses first
                    ahead = sum(1 for t, a in self._waiting.items() if t < ticket and a & set(free))
                    if len(free) > ahead:
                        now = time.monotonic()
                        best = min(free, key=lambda e: (self._is_down(e, now), self.ready.get(e, 0.0)))  # (stable: the round-robin order breaks a tie)
                        self.busy.add(best)
                        return best, max(0.0, self.ready.get(best, 0.0) - now)
                    self._cond.wait(0.5)
            finally:
                del self._waiting[ticket]
                self._cond.notify_all()

    def _release(self, egress: str, pause: tuple[float, float], rested: bool) -> None:
        """Give the egress back; ``rested``: a request was made, so its next pause starts now."""
        with self._cond:
            if rested:
                self.ready[egress] = time.monotonic() + random.uniform(*pause)
                self.served[egress] = self.served.get(egress, 0) + 1
            self.busy.discard(egress)
            self._cond.notify_all()

    # -- the one call --------------------------------------------------------------------------------------------------------------------------
    def run(self, send: Callable[[str], bytes], egresses: Iterable[str], pause: tuple[float, float], stopped: Optional[threading.Event] = None, *,
            final: tuple = (), failover: tuple = (), label: str = "") -> bytes:
        """Make one request: ``send(egress)`` is called with the egress that was reserved, after what is left of its pause.

        ``final``: exceptions that end the request at once and are raised as they are (the answer is the same whichever egress is asked: a page that is
        not there); the egress is not marked down. ``failover``: exceptions that mark the egress down and send the request to the next one (when none is
        left, :class:`AllFailed`). ``label``: what the request is, for the log. Any other exception is the caller's: raised as it is, the egress rested all the same."""
        egresses = list(egresses)
        problems, tried = [], []
        while len(tried) < len(egresses):
            egress, rest = self._acquire([e for e in egresses if e not in tried], stopped)
            tried.append(egress)
            made = False
            try:
                if rest and _wait(rest, stopped):
                    raise FetchStopped("the import was stopped")
                started, made = time.monotonic(), True
                content = send(egress)
            except final:
                raise
            except failover as err:
                self.down[egress] = time.monotonic()
                problems.append(f"{egress}: {err}")
                logger.warning(f"{egress} failed ({err}): trying the next endpoint")  # a fallback is never silent
                continue
            else:
                self.down.pop(egress, None)
                logger.info(f"{label or self.name or 'request'} fetched through {egress} in {time.monotonic() - started:.1f}s")  # -v
                return content
            finally:
                self._release(egress, pause, rested=made)
        raise AllFailed(problems)
