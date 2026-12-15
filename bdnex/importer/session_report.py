"""What an import says while it runs, and the record of where the person stopped."""

from __future__ import annotations

import json
import os
import time

from bdnex.formatting import human_duration
from bdnex.importer.session_types import DUPLICATE, FAILED, ImportReport, ImportResult, SKIPPED

class Reporting:
    """Methods of :class:`~bdnex.importer.session.ImportSession` (a mixin: it keeps no state of its own)."""

    # ------------------------------------------------------------ aborting and resuming
    ABORT_KEY = "import_aborted"

    def _remember_abort(self, report: ImportReport, paths: list[str]) -> None:
        """Keep, in the library, where the user stopped. The decisions themselves were saved one by one."""
        if self.pretend:
            return
        self.library.set_meta(self.ABORT_KEY, json.dumps({
            "file": report.aborted_at, "done": len(report.results), "total": report.total, "paths": list(paths)}))

    def detail(self, message: str) -> None:
        """A line about one file: shown from ``-v``. At the default level only the files that need a look are reported."""
        if self.verbosity >= 1:
            self.progress(message)

    def _heartbeat(self, number: int, total: int) -> None:
        """The default level's progress: a line every percent or so (at least every 25 files), with the time left."""
        started = self._loop_started
        if number == 1 or number == total or number % max(25, total // 100) == 0:
            elapsed = time.monotonic() - started
            left = f"  about {human_duration(elapsed / number * (total - number))} left" if number >= 25 else ""
            pages = (f"  ·  {self._completed_early} album(s) complete"
                     if self._early is not None and self._completed_early else "")
            self.progress(f"[{number}/{total}] {100 * number // total}%{left}{pages}")

    def _attention(self, result: "ImportResult") -> None:
        """What happened to a file that was not matched, at the default level (``-v`` shows every file, with its reason)."""
        if result.outcome not in (SKIPPED, DUPLICATE, FAILED) or not result.note:
            return
        if self.verbosity >= 1:
            self.progress(f"    {result.outcome}: {result.note}")  # under the file's own line
        else:
            self.progress(f"{result.outcome}: {os.path.basename(result.path)} - {result.note}")

    def _announce_resume(self) -> None:
        """Say that this run continues an aborted one, then forget the record."""
        raw = self.library.get_meta(self.ABORT_KEY)
        if not raw or self.pretend:
            return
        try:
            state = json.loads(raw)
            self.progress(f"Resuming: the last import was aborted at {os.path.basename(state['file'])} "
                          f"({state['done']} of {state['total']} files looked at). Files already decided are not asked again.")
        except (ValueError, KeyError, TypeError):
            pass
        self.library.delete_meta(self.ABORT_KEY)
