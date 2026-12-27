"""What the AI decided and what you made of it, as one file to download (``library/ai_history.py``)."""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from bdnex.api.context import Context
from bdnex.library import ai_history


def router(ctx: Context) -> APIRouter:
    routes = APIRouter()

    @routes.get("/api/ai/export", dependencies=ctx.guarded, summary="What the AI decided on each file and what you made of it, as one file to download")
    def ai_export():
        return JSONResponse(ai_history.export(ctx.settings), headers={"Content-Disposition": 'attachment; filename="bdnex-ai-export.json"'})

    return routes
