"""The duplicates page: the groups of files that look like one book, and deciding them (the logic is ``library/dupes.py``).

Reading is free; deciding follows the rules of every change (``allow_changes``, the token, no task running). A decision names every file of
the group; it is checked first and nothing is changed when one answer is refused.
"""

from __future__ import annotations

from typing import Optional

from fastapi import Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from bdnex.library import Library, dupes, journal, labels
from fastapi import APIRouter
from bdnex.api.context import Context

MAX_PAGE = 50
DISMISSALS = ("not a duplicate", "kept as they are")


class Choice(BaseModel):
    file_id: int
    action: str = Field(description="`keep` (the main file), `spare` (a spare version of the same album), `version` (an album of its own), `trash`, or `unlink` (it stays on the disk with no album)")
    note: str = Field("", description="for `version`: what sets it apart (`N&B`, `Scénario`)")


class Decision(BaseModel):
    key: str
    choices: list[Choice]


class Dismissal(BaseModel):
    key: str
    how: str = "not a duplicate"


class KeyOnly(BaseModel):
    key: str


class Everything(BaseModel):
    preview: bool = True
    limit: int = Field(500, ge=1, le=2000)


def rows_of(library: Library, key: str) -> list[dict]:
    try:
        ids = [int(part) for part in key.split("-")]
    except ValueError as err:
        raise HTTPException(400, "not a group") from err
    rows = [library.file_by_id(i) for i in ids]
    if any(row is None for row in rows) or not rows:
        raise HTTPException(404, "this group is out of date (a file is gone): the page shows the current ones")
    return rows


def router(ctx: Context) -> APIRouter:
    router = APIRouter()
    settings, guarded, library, can_change, jobs = ctx.settings, ctx.guarded, ctx.library, ctx.can_change, ctx.jobs

    def allowed(request: Request) -> None:
        can_change(request)
        if jobs.busy():
            raise HTTPException(409, "a task is running: wait for it to finish, or cancel it")

    waiting: dict[str, int] = {}  # "what:group key" -> the queued job that will do it: deciding the same group again while it waits queues nothing more

    def pending_groups() -> set[str]:
        """The groups with a decision (resolve, dismiss) queued or running: their keys."""
        out = set()
        for what, job_id in list(waiting.items()):
            held = jobs.get(job_id)
            if held is not None and held.status in ("queued", "running") and what.split(":", 1)[0] in ("resolve", "dismiss"):
                out.add(what.split(":", 1)[1])
        return out

    def run_or_queue(request: Request, label: str, work, key: str = ""):
        """Do a change now, or, while a task runs, queue it behind the running one (as linking and confirming do): it is done when its turn comes, in order,
        and the page follows the job. ``work()`` returns ``(answer, detail)``; a refusal that comes only at its turn fails the job and says why there."""
        can_change(request)
        if jobs.busy() or jobs.queued():
            held = jobs.get(waiting[key]) if key and key in waiting else None
            if held is not None and held.status in ("queued", "running"):
                request.state.detail = {"queued": True, "job": held.id, "again": True}
                return {"queued": held.id, "already": True}  # (the same decision is waiting its turn: a second one would be done twice, or fail)

            def later(log):
                try:
                    return work()[0]
                except HTTPException as err:
                    raise RuntimeError(str(err.detail)) from err
                finally:
                    waiting.pop(key, None)
            job = jobs.submit(label, later)
            if key:
                waiting[key] = job.id
            request.state.detail = {"queued": True, "job": job.id}
            return {"queued": job.id}
        answer, detail = work()
        request.state.detail = detail
        return answer

    @router.get("/api/dupes", dependencies=guarded,
             summary="The files that look like one book, in groups: facts, where each would go, the file to keep (open ones, resolved ones, or both)")
    def dupes_list(state: str = Query("open", pattern="^(open|resolved|all)$"), why: str = Query("", description="one reason: `identical content`, `same album` or `similar cover`"),
                   offset: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=MAX_PAGE),
                   editions: bool = Query(False, description="also the files that are different editions of their album (you chose them), which are two books and not listed by default"),
                   staged: bool = Query(False, description="only the groups with a file that waits in the holding folder (what the watch imported and nobody accepted yet)"),
                   album: Optional[int] = Query(None, description="only the groups with a file of this album (its id)"),
                   lib: Library = Depends(library)):
        found = dupes.listing(lib, settings, state, why, offset, limit, editions, staged, album)
        if state == "open":  # a group decided and waiting its turn behind a running task is not open to decide again (the queue lives in memory: a restart drops it, and the group is back)
            hidden = pending_groups()
            found["items"] = [item for item in found["items"] if item["key"] not in hidden]
            found["total"] = max(0, found["total"] - len(hidden))
            found["counts"] = {**found["counts"], "open": max(0, found["counts"]["open"] - len(hidden))}
        found["covers_scanned"] = bool(lib.conn.execute("SELECT 1 FROM files WHERE cover_hash IS NOT NULL LIMIT 1").fetchone())
        found["reasons"] = list(dupes.WHY)
        found["version_labels"] = labels.version_labels(settings, lib)
        found["version_labels_remembered"] = labels.remembered(lib)
        return found

    @router.get("/api/dupes/group", dependencies=guarded,
             summary="One group as it is now (after a file was linked or edited), or `item: null` when its files are not a group any more")
    def dupes_group(key: str = Query(...), editions: bool = Query(False), lib: Library = Depends(library)):
        return {"item": dupes.one(lib, settings, key, editions)}

    @router.post("/api/dupes/resolve", dependencies=guarded,
              summary="**Change:** decide one group: which file stays, which are spare versions or versions of their own, which go to the trash (checked first)")
    def dupes_resolve(body: Decision, request: Request):
        def work():
            with Library.for_settings(settings) as lib, journal.record(lib, "Decide a duplicate pair"):
                rows = rows_of(lib, body.key)
                if dupes.key_of(rows) != body.key:
                    raise HTTPException(409, "this group changed: the page shows the current ones")
                choices = {c.file_id: {"action": c.action, "note": c.note} for c in body.choices}
                try:
                    done = dupes.apply(lib, settings, rows, choices, body.key)
                except dupes.Refused as err:
                    raise HTTPException(400, str(err)) from err
                except (OSError, ValueError) as err:
                    raise HTTPException(409, str(err)) from err
                return {"resolved": True, **done}, {"group": body.key, **done}
        return run_or_queue(request, "Decide a duplicate group", work, "resolve:" + body.key)

    @router.post("/api/dupes/dismiss", dependencies=guarded, summary="**Change:** these files are not duplicates (or are kept as they are): they are not listed again")
    def dupes_dismiss(body: Dismissal, request: Request):
        can_change(request)
        if body.how not in DISMISSALS:
            raise HTTPException(400, f"how is one of: {', '.join(DISMISSALS)}")

        def work():
            with Library.for_settings(settings) as lib:
                rows_of(lib, body.key)
                dupes.mark(lib, body.key, body.how)
            return {"resolved": True}, {"group": body.key, "how": body.how}
        return run_or_queue(request, "Mark a duplicate group as fine", work, "dismiss:" + body.key)

    @router.post("/api/dupes/reopen", dependencies=guarded, summary="**Change:** list a resolved group again")
    def dupes_reopen(body: KeyOnly, request: Request):
        def work():
            with Library.for_settings(settings) as lib:
                return {"reopened": dupes.unmark(lib, body.key)}, {"group": body.key}
        return run_or_queue(request, "List a duplicate group again", work, "reopen:" + body.key)

    @router.post("/api/dupes/identical", dependencies=guarded,
              summary="**Change:** for every group of identical files under one album: keep the suggested file and trash the others (`preview` says what it would do)")
    def dupes_identical(body: Everything, request: Request):
        with Library.for_settings(settings) as lib:
            found = dupes.best_of_identical(lib, settings, body.limit)
            summary = {"groups": len(found), "to_trash": sum(1 for _, _, ch in found for c in ch.values() if c["action"] == "trash"),
                       "examples": [{"keep": next(r["path"] for r in rows if ch[r["id"]]["action"] == "keep"),
                                     "trash": [r["path"] for r in rows if ch[r["id"]]["action"] == "trash"]} for _, rows, ch in found[:3]]}
            if body.preview:
                return {"preview": True, **summary}
            allowed(request)
            done = {"trashed": 0}
            failed: list[str] = []
            with journal.record(lib, f"Trash the copies of {len(found)} identical pair(s)"):
                for key, rows, choices in found:
                    try:
                        done["trashed"] += dupes.apply(lib, settings, rows, choices, key)["trashed"]
                    except (dupes.Refused, OSError, ValueError) as err:  # (one group that cannot: said, the others go on)
                        failed.append(f"{key}: {err}")
            request.state.detail = {"groups": len(found), **done}
            return {"preview": False, **summary, **done, "failed": failed[:5]}

    @router.get("/api/duplicates", dependencies=guarded, summary="The same book in several files")
    def duplicates_view(lib: Library = Depends(library)):
        from bdnex.library.health import duplicates

        groups = duplicates(lib)
        return {"count": len(groups), "items": [
            {"why": g["why"], "files": [{"file_id": f["id"], "path": f["path"], "format": f["format"], "size": f["size"],
                                         "pages": f["page_count"], "spare": bool(f["spare"])} for f in g["files"]]}
            for g in groups]}

    return router
