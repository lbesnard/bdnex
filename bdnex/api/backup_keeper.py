"""The backups of ``bdnex serve``: a look every few minutes, a copy of the library when ``bdnex/library/backup.py`` says one is due.

Like the folder watch it lives in the server's own thread (started by the app's startup event, never by a test client) and a failure
never stops it: it is logged, kept in the backup folder's state, and shown by `bdnex check`.
"""

from __future__ import annotations

import logging
import threading
from typing import Callable, Optional

from bdnex.library import backup

logger = logging.getLogger(__name__)

FIRST_LOOK = 120.0   # seconds after the server starts: it has things to do first
EVERY = 600.0        # seconds between two looks (a copy is made at most every `backup.every_hours`)


class BackupKeeper:
    def __init__(self, settings, wait: Optional[Callable[[float], bool]] = None):
        self.settings = settings
        self._stop = threading.Event()
        self._wait = wait or self._stop.wait   # returns True when asked to stop (a test passes its own)
        self._thread: Optional[threading.Thread] = None
        self.last: Optional[backup.Result] = None

    def start(self) -> None:
        if self._thread is None and self.settings.backup.enabled:
            self._thread = threading.Thread(target=self.run, daemon=True, name="bdnex-backup")
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        delay = FIRST_LOOK
        while not self._wait(delay):
            delay = EVERY
            try:
                self.look()
            except Exception:  # whatever it is: the next look comes (a dead thread would stop the backups silently)
                logger.exception("the backup look failed; it will look again")

    def look(self) -> Optional[backup.Result]:
        reason = backup.due(self.settings)
        if not reason:
            return None
        self.last = backup.make(self.settings, reason)
        (logger.info if self.last.ok else logger.error)("library backup: %s", self.last.message)
        return self.last
