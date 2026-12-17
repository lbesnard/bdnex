"""The virtual library of ``bdnex serve``, ready before it is asked for: worked out when the server starts and again every half hour.

A look costs nothing when the library file has not changed since the last one, and is put off while a task works on the library (except the
first: a server that starts with a task running would have nothing to show). The same
plan gives the folders to check by hand, which are refreshed with it. Started by the app's startup event, never by a test client.
"""

from __future__ import annotations

import logging
import threading
from typing import Callable, Optional

from bdnex.api import browse_api
from bdnex.library import Library

logger = logging.getLogger(__name__)

FIRST_LOOK = 5.0    # seconds after the server starts
EVERY = 1800.0      # seconds between two looks
BUSY = 300.0        # ... and until the next one when a task was running


class PlanKeeper:
    def __init__(self, settings, jobs, wait: Optional[Callable[[float], bool]] = None):
        self.settings = settings
        self.jobs = jobs
        self._stop = threading.Event()
        self._wait = wait or self._stop.wait   # returns True when asked to stop (a test passes its own)
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self.run, daemon=True, name="bdnex-plan")
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        delay = FIRST_LOOK
        while not self._wait(delay):
            try:
                delay = EVERY if self.look() else BUSY
            except Exception as err:  # whatever it is: the next look comes
                logger.info("the virtual library was not prepared: %s", err)
                delay = EVERY

    def look(self) -> bool:
        """False when a task holds the library: look again sooner."""
        busy = self.jobs.busy()
        if busy and browse_api.PLAN.value is not None:
            return False
        if not self.settings.collection_path or not self.settings.library_path.exists():
            return not busy
        with Library.for_settings(self.settings, readonly=True) as lib:
            browse_api.PLAN.fresh(lib, self.settings)
        if busy:
            return False
        browse_api.CHECKS.get(self.settings, wait=True)
        return True
