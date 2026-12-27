"""The AI page: how many files a run would look at, and what the AI decided with what you made of it, as one file to download (``library/ai_history.py``)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse

from bdnex.api.context import Context
from bdnex.importer import ai, covers
from bdnex.importer.source import SourceError
from bdnex.library import Library, ai_history, thumbs
from bdnex.library.query import QueryError
from bdnex.ui import review_ai


def suggestion_of(settings, lib: Library, file_id: int) -> Optional[dict[str, Any]]:
    """The album the AI suggests for a file it linked to nothing (``None``: none)."""
    from bdnex.api.link_api import label_of, source_of

    value = lib.attrs_of("file", file_id).get(ai.SUGGESTS)
    if not value:
        return None
    score, cover, url = value.split(" ", 2)
    candidate = source_of(settings, lib).candidate_for(url)
    return {"score": int(score), "cover": None if cover == "-" else int(cover), "url": url, "id": candidate.source_id, "label": label_of(candidate)} if candidate else None


def router(ctx: Context) -> APIRouter:
    routes = APIRouter()

    @routes.get("/api/ai/export", dependencies=ctx.guarded, summary="What the AI decided on each file and what you made of it, as one file to download")
    def ai_export():
        return JSONResponse(ai_history.export(ctx.settings), headers={"Content-Disposition": 'attachment; filename="bdnex-ai-export.json"'})

    @routes.get("/api/ai/count", dependencies=ctx.guarded, summary="How many files the AI would look at (`q`: a search term, several times for several), and about what they cost. Nothing is sent")
    def ai_count(q: list[str] = Query([]), again: bool = False, lib: Library = Depends(ctx.library)):
        try:
            return {"kinds": review_ai.count(lib, ctx.settings, q, again), "hundred": review_ai.price_of_a_hundred(ctx.settings)}
        except QueryError as err:
            raise HTTPException(400, str(err)) from err

    @routes.get("/api/files/{file_id}/suggestion/cover", dependencies=ctx.guarded, summary="The cover of the album the AI suggests for a file, fetched once and kept")
    def suggestion_cover(file_id: int, width: Optional[int] = Query(None, ge=60, le=800), lib: Library = Depends(ctx.library)):
        from bdnex.api.link_api import source_of

        found = suggestion_of(ctx.settings, lib, file_id)
        if found is None or not found["id"].isalnum():
            raise HTTPException(404, "the AI suggests no album for this file")
        folder = Path(ctx.settings.cover_path) / "ai"
        target = folder / f"{found['id']}.jpg"
        if not target.is_file():
            source = source_of(ctx.settings, lib)  # (offline: a page that is not stored is not asked of the site for this, and the address of the cover is then a guess)
            candidate, address = source.candidate_for(found["url"]), None
            try:
                address = source.cover_url_of(candidate) if hasattr(source, "cover_url_of") else None
            except (SourceError, OSError, ValueError):
                pass
            try:
                data = source.fetch_cover(address or source.guess_cover_url(candidate))
                covers.check_cover_image(data)
            except (SourceError, OSError, ValueError) as err:
                raise HTTPException(404, f"no cover: {err}") from err
            folder.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        return FileResponse(thumbs.get(ctx.settings, target, width), headers={"Cache-Control": "private, max-age=3600"})

    @routes.post("/api/files/{file_id}/suggestion/dismiss", dependencies=ctx.guarded, summary="**Change:** the album the AI suggests is not this file's: forget it (to accept it, link the file)")
    def suggestion_dismiss(file_id: int, request: Request):
        return ctx.file_change(request, file_id, lambda lib, row: {"dismissed": lib.remove_attr("file", file_id, ai.SUGGESTS)}, "Dismiss the AI's suggestion")

    return routes
