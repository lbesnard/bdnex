"""The AI page: how many files a run would look at, and what the AI decided with what you made of it, as one file to download (``library/ai_history.py``)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse

from bdnex.api.context import Context
from bdnex.library import Library, ai_history
from bdnex.library.query import QueryError
from bdnex.ui import review_ai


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

    return routes
