"""The Imports page: what the folder watch does and what waits in the import folders (``bdnex/importer/arrivals.py``).

What was imported is a view of the library (the filter ``Added`` of the Library page); this page adds what the library cannot show: the files that
have not been imported yet, whether the watch is on, when it looks next, and its latest runs. ``Look now`` starts the same task the watch starts."""

from __future__ import annotations

import time
from typing import Any

from fastapi import Request

from bdnex.importer import arrivals
from bdnex.library import Library

RUNS = 8  # the watch's latest runs shown


def register(app, settings, guarded, can_change, jobs, watcher) -> None:
    @app.get("/api/imports", dependencies=guarded,
             summary="The folder watch (on or off, when it looks next, its latest runs) and what waits in the import folders: new, still being copied, skipped")
    def imports_state() -> dict[str, Any]:
        found: dict[str, Any] = {"sources": [], "counts": {"imported": 0, "skipped": 0, "changing": 0, "new": 0, "clearable": 0}, "files": {"skipped": [], "changing": [], "new": []}, "max": arrivals.LIST_MAX}
        if settings.library_path.exists() and settings.import_.sources:
            with Library.for_settings(settings, readonly=True) as lib:
                found = arrivals.look(lib, settings, settings.watch.settle)
        runs = [job for job in jobs.all() if job.command == "watch"][:RUNS]
        return {**found,
                "watch": {"enabled": settings.watch.enabled, "interval": settings.watch.interval, "settle": settings.watch.settle,
                          "last_at": watcher.last_at, "next_at": watcher.next_at if settings.watch.enabled else None, "now": time.time()},
                "runs": [{"id": job.id, "status": job.status, "started": job.started, "finished": job.finished,
                          "tail": [line for line in job.lines if line.strip()][-3:]} for job in runs],
                "added": {"day": _added(settings, "-1 day"), "week": _added(settings, "-7 days")}, "unsorted": _unsorted(settings)}

    @app.post("/api/imports/look", dependencies=guarded,
              summary="**Change:** look at the import folders now (the task the watch starts; it waits behind a running task)")
    def look_now(request: Request) -> dict[str, Any]:
        can_change(request)
        started = watcher.look(now=True)
        request.state.detail = {"started": started}
        return {"started": started, "job": watcher.last_job if started else None, "reason": watcher.reason}


def _added(settings, ago: str) -> int:
    """Files put in the library in the last day or week."""
    if not settings.library_path.exists():
        return 0
    with Library.for_settings(settings, readonly=True) as lib:
        return lib.conn.execute("SELECT COUNT(*) FROM files WHERE added >= datetime('now', ?)", (ago,)).fetchone()[0]



def _unsorted(settings) -> dict[str, Any]:
    """The holding folder (``import.unsorted``): its name, and how many files of the library are in it (they are listed by the Library, on that folder)."""
    name = (settings.import_.unsorted or "").strip().strip("/")
    from bdnex.importer import unsorted

    if not name or unsorted.folder(settings) is None:
        return {"folder": None, "count": 0}
    count = 0
    if settings.library_path.exists():
        with Library.for_settings(settings, readonly=True) as lib:
            count = lib.conn.execute("SELECT COUNT(*) FROM files WHERE substr(path, 1, ?) = ?", (len(name) + 1, name + "/")).fetchone()[0]
    return {"folder": name, "count": count}
