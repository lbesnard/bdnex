"""Watching the import sources: ``bdnex serve`` looks at them by itself and imports what is new, asking nothing.

Only when ``watch.enabled`` is true (read at every look, so the settings page can turn it on and off). Confident matches
are applied, the others wait for you (Tasks: import, "only files skipped earlier"), and a look is skipped while another
task runs. The run is a task like any other: its output is in the list of runs.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from typing import Callable, Optional

from bdnex.api.jobs import Busy, JobError, JobManager

logger = logging.getLogger(__name__)

MAX_BACKOFF = 6    # a failing run doubles the wait before the next look, up to 2**6 times the interval (a day at 15 minutes)
FIRST_LOOK = 45.0   # seconds after the server starts
POLL = 30.0         # seconds between two checks of the settings while waiting


def ai_after_import(settings, jobs: JobManager, job) -> None:
    """After an automatic import: let the AI look at the files it brought (``ai.after_import``), in a task of its own. Only those files, and only the ones it was never
    asked about: the rest of the collection is looked at when somebody starts it, so a cost never comes from a backlog."""
    from bdnex.importer import ai
    from bdnex.library import Library
    from bdnex.ui.review_ai import files_to_ask

    if not settings.ai.after_import or not ai.key_place(settings) or not settings.library_path.exists():
        return
    with Library.for_settings(settings, readonly=True) as library:
        ids = library.files_since(job.started)
        query = ["fileid:" + ",".join(map(str, ids))]
        if not ids or not files_to_ask(library, settings, query):
            return
    jobs.start("review-ai", {"preview": False, "query": query}, allow_changes=True, queue=True)


class Watcher:
    def __init__(self, settings, jobs: JobManager, wait: Optional[Callable[[float], bool]] = None):
        self.settings, self.jobs = settings, jobs
        self._stop = threading.Event()
        self._wait = wait or self._stop.wait   # returns True when asked to stop (a test passes its own)
        self.last_job: Optional[int] = None
        self.last_at: Optional[float] = None   # when it last looked (time.time())
        self.next_at: Optional[float] = None   # when it will look next (while it is on)
        self.reason = ""                       # why the last look started nothing
        self.failures = 0  # runs in a row that failed (the site or the fetcher is down, a disk is gone): the wait grows
        self._missing_said = False
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self.run, daemon=True, name="bdnex-watch")
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        """Sleep in short steps (so a change of the settings is seen), look when the time has come, and again after the interval."""
        delay = FIRST_LOOK
        self.next_at = time.time() + delay
        while True:
            step = min(delay, POLL)
            if self._wait(step):
                return
            delay -= step
            if delay > 0:
                continue
            try:
                self.look()
            except Exception:  # whatever it is: the watch goes on (a dead thread would stop it silently until the server restarts)
                logger.exception("the folder watch failed; it will look again")
                self.failures += 1
            delay = max(1, self.settings.watch.interval) * 60.0 * 2 ** min(self.failures, MAX_BACKOFF)
            self.next_at = time.time() + delay

    def _learn_from_last_run(self) -> None:
        """How the previous run ended: a failure lengthens the wait before the next look, a success resets it."""
        previous = self.jobs.get(self.last_job) if self.last_job is not None else None
        if previous is None or previous.status == "running":
            return
        self.failures = self.failures + 1 if previous.status == "failed" else 0

    def look(self, now: bool = False) -> bool:
        """One look: start an automatic import when it is wanted and possible. ``True`` when one was started. ``now`` (the page's button): even when the
        watch is off, and the import waits its turn behind a running task instead of giving up (``reason`` says why nothing started)."""
        self.reason = ""
        if not self.settings.import_.sources:
            self.reason = "there is no import source in the configuration (`import.sources`)"
            return False
        if not self.settings.watch.enabled and not now:
            return False
        self._learn_from_last_run()
        previous = self.jobs.get(self.last_job) if self.last_job is not None else None
        if now and previous is not None and previous.status in ("running", "queued"):
            self.reason = "an automatic import is already running or waiting"
            return False
        present = [source for source in self.settings.import_.sources if os.path.isdir(source.folder)]
        if not present:  # an unmounted disk or an empty mount point: a run would only fail (or hammer the site) every interval
            if not self._missing_said:
                logger.warning("the folder watch is waiting: none of the import sources is there (%s)",
                               ", ".join(source.folder for source in self.settings.import_.sources))
                self._missing_said = True
            self.reason = "none of the import folders is there (an unmounted disk?)"
            return False
        self._missing_said = False
        try:
            job = self.jobs.start("watch", {"preview": False, "sources": True, "unattended": True, "settled": self.settings.watch.settle}, allow_changes=True,
                                  queue=now)
        except Busy:
            self.reason = "another task is running"
            return False  # something else is running: the next look will do
        except (JobError, PermissionError) as err:
            logger.warning(f"the folder watch could not start: {err}")
            self.reason = str(err)
            return False
        self.last_job = job.id
        self.last_at = time.time()
        return True
