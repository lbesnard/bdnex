"""How the library and the server are doing: history, health, the front page, backups, checks, undo and redo."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Optional

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from bdnex.api.context import Context, MAX_LIMIT
from bdnex.api.jobs import progress_of
from bdnex.library import browse, journal, Library


LOW_DISK_BYTES = 20 * 1024 ** 3


def low_disk(free: int, total: int) -> bool:
    """Is the disk nearly full? Under 20 GB free; on a small disk, under 5% of it. (5% alone would be 600 GB on a 12 TB disk.)"""
    return free < min(LOW_DISK_BYTES, total // 20)


def trash_warning(settings, files: int, size: int) -> Optional[dict[str, int]]:
    """``{"free": bytes, "size": bytes}`` when the disk of the trash is nearly full and emptying the trash would help, else ``None``."""
    folder = Path(settings.trash_path)
    if not files or not folder.exists():  # (no folder: a disk that is not mounted; another disk's room would be wrong)
        return None
    try:
        usage = shutil.disk_usage(folder)
    except OSError:
        return None
    return {"free": usage.free, "size": size} if low_disk(usage.free, usage.total) else None


def router(ctx: Context) -> APIRouter:
    router = APIRouter()
    settings, jobs, watcher, history, token, password, version, build, guarded, library, can_change = ctx.settings, ctx.jobs, ctx.watcher, ctx.history, ctx.token, ctx.password, ctx.version, ctx.build, ctx.guarded, ctx.library, ctx.can_change

    @router.get("/api/history", dependencies=guarded, summary="What the page and the API changed: who, when, what (newest first)")
    def history_view(limit: int = Query(100, ge=1, le=MAX_LIMIT), offset: int = Query(0, ge=0)):
        total, items = history.recent(limit, offset)
        return {"count": total, "offset": offset, "limit": limit, "items": items}

    @router.get("/api/health", dependencies=guarded, summary="Is the server up, and which library does it read?")
    def health(lib: Library = Depends(library)):
        return {"status": "ok", "version": version, "schema": lib.schema_version, "token_required": bool(token), "login_required": bool(password)}

    # ------------------------------------------------------------------ more to look at
    def to_check_count(lib):
        """Folders to check by hand (``None`` until they are worked out: that is done in the background, the first time)."""
        from bdnex.api import browse_api
        from bdnex.library import folders

        checks, _ = browse_api.CHECKS.get(settings, refresh=False)  # the last answer will do here: the Library tree asks for a fresh one
        if not browse_api.CHECKS.known:
            return None
        fine = folders.fine_folders(lib)
        return sum(1 for folder in checks if folder not in fine)

    @router.get("/api/backups", dependencies=guarded, summary="The copies of the library kept in `backups/` (newest first), and what `backup.*` says")
    def backups():
        from bdnex.library import backup as _backup

        folder = _backup.folder_of(settings)
        state = _backup.read_state(folder)
        kept = []
        for path in _backup.copies(folder):
            try:
                info = path.stat()
            except OSError:
                continue  # (pruned while we looked)
            kept.append({"name": path.name, "size": info.st_size, "at": info.st_mtime})
        return {"folder": str(folder), "enabled": settings.backup.enabled, "every_hours": settings.backup.every_hours,
                "keep_days": settings.backup.keep_days, "error": state.get("error"), "copies": kept}

    @router.get("/api/overview", dependencies=guarded, summary="Counts and the state of the library, for the front page")
    def overview(request: Request, lib: Library = Depends(library)):
        from bdnex.api import browse_api

        def counted() -> dict[str, Any]:  # what only a change of the library changes: it reads every file, so it is kept until then
            count = lambda sql: lib.conn.execute(sql).fetchone()[0]  # noqa: E731
            return {
                **lib.stats(),
                "to_check": to_check_count(lib),
                "formats": {r[0]: r[1] for r in lib.conn.execute("SELECT format, COUNT(*) FROM files GROUP BY format ORDER BY 2 DESC")},
                "decades": {str(r[0]) + "s": r[1] for r in lib.conn.execute(
                    f"SELECT (year / 10) * 10 AS decade, COUNT(*) FROM albums WHERE year IS NOT NULL AND id NOT IN ({lib.WISHED}) GROUP BY decade ORDER BY decade")},
                "review": count(f"SELECT COUNT(*) FROM files f WHERE f.review IS NOT NULL AND NOT {browse.CONFIRMED_SQL}"),
                "trash": count("SELECT COUNT(*) FROM trash"),
                "trash_size": count("SELECT COALESCE(SUM(size), 0) FROM trash"),
                "partial": count(f"SELECT COUNT(*) FROM albums WHERE COALESCE(json_extract(extra, '$.partial'), 0) = 1 AND id NOT IN ({lib.WISHED})"),
                "with_cover": count(f"SELECT COUNT(*) FROM albums WHERE cover_file IS NOT NULL AND id NOT IN ({lib.WISHED})"),
                **journal.status(lib),
            }

        kept = browse_api.ANSWERS.get(settings, ("overview", browse_api.CHECKS.version, browse_api.CHECKS.known), counted)
        return {
            **kept,
            "collection": settings.collection_path,
            "trash_warning": trash_warning(settings, kept["trash"], kept["trash_size"]),  # asked every time: the room left changes without the library changing
            "album_list": int(lib.get_meta("sitemap_albums") or 0),  # albums in the downloaded list (`init`): 0 = not downloaded yet; read every time, a download does not change the library
            "bootstrap": (settings.library_path.parent / "bootstrap.tar.gz").is_file(),  # a file from `bdnex export`, waiting to be used: the setup offers it
            "sources": [{"name": src.alias, "path": src.folder, "mode": src.mode} for src in settings.import_.sources],
            "allow_changes": ctx.may(request, "library:write"), "rights": sorted(request.state.rights), "changes_on": ctx.allow_changes, "busy": jobs.busy(None), "queued": jobs.queued(None), "running": [{"id": j.id, "label": j.label, "started": j.started, "last": next((ln.strip() for ln in reversed(j.lines) if ln.strip()), ""), "progress": progress_of(j), "asking": bool(j.question)} for j in jobs.jobs.values() if j.status == "running"][:3], "waiting": jobs.waiting(), "login_required": bool(password) and not request.state.who.startswith("key "), "build": build,
            "watch": {"enabled": settings.watch.enabled, "every": settings.watch.interval, "last": watcher.last_job,
                      "sources": len(settings.import_.sources)},
        }

    @router.get("/api/collection", dependencies=guarded, summary="The collection folder as the first run shows it: is it there, and how many comic files does it hold")
    def collection():
        import os

        from bdnex.config import user_config_path
        from bdnex.library.scan import iter_comic_files

        folder = settings.collection_path
        exists = bool(folder) and os.path.isdir(os.path.expanduser(folder))
        comics = sum(1 for _ in iter_comic_files(os.path.expanduser(folder))) if exists else 0
        return {"path": folder, "exists": exists, "comics": comics, "config": str(user_config_path())}

    @router.get("/api/update", dependencies=guarded, summary="A newer release than this bdnex, if GitHub knows one, and the last releases with their notes (api.check_updates)")
    def update_available():
        from bdnex.api import updates

        if not settings.api.check_updates:
            return {"enabled": False, "newer": None, "current": build["version"], "releases": []}
        return {"enabled": True, "newer": updates.newer(build["version"]), "current": build["version"], "releases": updates.releases(build["version"])}

    @router.get("/api/undo", dependencies=guarded, summary="The step Undo would take back and the one Redo would do again (the library's own edits)")
    def undo_status(lib: Library = Depends(library)):
        return journal.status(lib)

    def turn(request: Request, back: bool):
        can_change(request)
        if jobs.busy() or jobs.queued():
            raise HTTPException(409, "a task is running: wait for it to finish, or cancel it")
        with Library.for_settings(settings) as lib:
            try:
                done = journal.undo(lib) if back else journal.redo(lib)
            except LookupError as err:
                raise HTTPException(404, str(err)) from err
            except journal.Conflict as err:
                raise HTTPException(409, str(err)) from err
            request.state.detail = {"step": done["label"], "rows": done["rows"], "undone" if back else "redone": True}
            return {**done, **journal.status(lib)}

    @router.post("/api/undo", dependencies=guarded,
              summary="**Change:** take back the last edit of the library (never a comic file: `bdnex undo` takes back a write or a move). 409 when something else changed its rows since")
    def undo(request: Request):
        return turn(request, True)

    @router.post("/api/redo", dependencies=guarded, summary="**Change:** do again the edit that was taken back")
    def redo(request: Request):
        return turn(request, False)

    @router.get("/api/config", dependencies=guarded, summary="The settings that matter to the page (no secrets)")
    def config(request: Request):
        return {"collection_path": settings.collection_path, "library": str(settings.library_path),
                "cover_dir": str(settings.cover_path), "paths": {"series": settings.paths.series, "oneshot": settings.paths.oneshot,
                                                                 "rules": [r.model_dump() for r in settings.paths.rules]},
                "sources": [src.model_dump() for src in settings.import_.sources],
                "write": settings.write.model_dump(), "api": {"host": settings.api.host, "port": settings.api.port,
                                                              "token_required": bool(token), "login_required": bool(password),
                                                              "allow_changes": ctx.may(request, "library:write"), "rights": sorted(request.state.rights)}}

    @router.get("/api/check/groups", dependencies=guarded, summary="The groups of checks the Health page runs one at a time")
    def check_groups():
        from bdnex.library.health import GROUPS

        return {"items": [{"name": name, "title": title, "about": about} for name, (title, about) in GROUPS.items()]}

    @router.get("/api/check", dependencies=guarded, summary="Is the library consistent with itself and with the disk?")
    def check_view(matches: bool = Query(False, description="also weigh every match against its album page (`bdnex check --matches`)"),
                   only: list[str] = Query(None, description="only these groups of checks (`/api/check/groups`); none given: all of them"),
                   lib: Library = Depends(library)):
        from bdnex.library.health import GROUPS, check

        if only and any(name not in GROUPS for name in only):
            raise HTTPException(422, f"no such group of checks; they are {', '.join(GROUPS)}")
        found = check(lib, settings, matches=matches, only=only or None)
        def shown(f):
            entry = {"key": f.key, "group": f.group, "problem": f.problem, "items": f.items, "advice": f.advice, "fixable": f.fixable, "facet": f.facet}
            if f.key == "matches":  # its lines come in threes (path, album, why): give them as records too
                entry["matches"] = [{"path": f.items[i], "album": f.items[i + 1].strip(), "reason": f.items[i + 2].strip()}
                                    for i in range(0, len(f.items) - 2, 3)]
            return entry
        return {"count": len(found), "items": [shown(f) for f in found]}

    return router
