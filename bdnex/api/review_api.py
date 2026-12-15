"""Matches that wait for a look, and the answers to them."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from bdnex.api.browse_api import details_of
from bdnex.api.context import terms, Context, MAX_LIMIT
from bdnex.api.jobs import Busy, JobError
from bdnex.library import browse, Library
from bdnex.library.query import QueryError


class ReviewAnswer(BaseModel):
    action: str                 # keep | unlink | rematch | album
    album: Optional[str] = None  # `album`: the album's number at the source, or its page address
    interactive: bool = False    # `rematch`: let the task ask which album, on the page


def router(ctx: Context) -> APIRouter:
    router = APIRouter()
    settings, jobs, allow_changes, guarded, changing, library = ctx.settings, ctx.jobs, ctx.allow_changes, ctx.guarded, ctx.changing, ctx.library

    @router.get("/api/review", dependencies=guarded, summary="Matches that wait for a look (a different cover, or what the album page says)")
    def review(lib: Library = Depends(library)):
        items = []
        confirmed = browse.checked_ids(lib)  # (a flag an older version left on a file you confirmed is not a match waiting for you)
        for row in lib.query(["review:true"], files=True):
            if row["file_id"] in confirmed:
                continue
            album = lib.get_album(row["id"]) if row["id"] is not None else None
            kept = album.get("cover_file") if album else None
            if album:
                album["series"] = row["series"]
            shown = details_of(row, album, bool(kept and (settings.cover_path / kept).exists()))
            items.append({"file_id": row["file_id"], "path": row["path"], "format": row["format"], "reason": row["review"],
                          "cover_score": row.get("cover_score"), "file": shown["file"],
                          "album": {"id": row["id"], "title": row["title"], "series": row["series"], "volume": row["volume"],
                                    "has_cover": bool(kept and (settings.cover_path / kept).exists()), **(shown["album"] or {})}})
        return {"count": len(items), "items": items}

    @router.get("/api/review/batch", dependencies=guarded,
             summary="The next files to check: the doubtful ones, and with `unmatched` / `all` more")
    def review_batch_view(q: str = "", size: int = Query(50, ge=1, le=MAX_LIMIT), unmatched: bool = False,
                          all: bool = False, again: bool = False, lib: Library = Depends(library)):
        from bdnex.library import review_batch

        try:
            rows = review_batch.next_batch(lib, settings, size, terms(q), unmatched=unmatched, everything=all, again=again)
        except QueryError as err:
            raise HTTPException(400, f"bad query: {err}") from err
        items = [{"file_id": r.file_id, "path": r.path, "folder": r.folder, "kind": r.kind, "album": r.album,
                  "album_id": r.album_id, "album_url": r.album_url, "score": r.score, "cover": r.cover, "why": r.why,
                  "facts": r.facts, "previous": r.previous} for r in rows]
        return {"count": len(items), "total": rows.total, "items": items}

    @router.post("/api/review/{file_id}/decide", dependencies=changing,
              summary="**Change:** decide a file of a batch (`keep`, `unlink` or `leave`), flagged or not; it is marked checked")
    def decide_review(file_id: int, answer: ReviewAnswer, request: Request):
        from bdnex.library import review_batch

        if answer.action not in ("keep", "unlink", "leave"):
            raise HTTPException(400, "`action` is `keep`, `unlink` or `leave`")
        with Library.for_settings(settings) as lib:
            file = lib.file_by_id(file_id)
            if file is None:
                raise HTTPException(404, f"no file {file_id}")
            row = review_batch.Row(file["path"], "", None, None, None, None, file.get("cover_score"), "ok", [], file_id)
            review_batch.decide(lib, row, answer.action)
            request.state.detail = {"file": file["path"], "answer": answer.action}
            return {"ok": True, "status": row.status}

    @router.post("/api/review/{file_id}", dependencies=changing,
              summary="Answer a review: `keep`, `unlink`, `rematch` (a task that asks which album) or `album` (use that album)")
    def answer_review(file_id: int, answer: ReviewAnswer, request: Request):
        if answer.action not in ("keep", "unlink", "rematch", "album"):
            raise HTTPException(400, "`action` is `keep`, `unlink`, `rematch` or `album`")
        with Library.for_settings(settings) as lib:
            row = lib.file_by_id(file_id)
            if row is None or not row.get("review"):
                raise HTTPException(404, f"file {file_id} is not waiting for a review")
            if answer.action in ("keep", "unlink"):
                from bdnex.library.review_batch import settle

                settle(lib, row, answer.action)  # the same answers, the same effects as `bdnex review`
                request.state.detail = {"file": row["path"], "answer": answer.action}
                return {"ok": True}
        # rematch / album: the matching is a task (it reads a page, and may ask), started like any other
        options = {"preview": False, "paths": [row["path"]], "interactive": answer.interactive, "album": answer.album}
        try:
            job = jobs.start("rematch" if answer.action == "rematch" else "apply-album", options, allow_changes=allow_changes)
        except JobError as err:
            raise HTTPException(400, str(err)) from err
        except Busy as err:
            raise HTTPException(409, str(err)) from err
        request.state.detail = {"file": row["path"], "answer": answer.action, "album": answer.album, "job": job.id}
        return {"ok": True, "job": job.public()}

    return router
