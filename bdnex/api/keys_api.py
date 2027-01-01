"""The API keys of the Settings page: make one, see them, revoke one. The keys themselves are in :mod:`bdnex.api.auth`."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from bdnex.api import auth
from bdnex.api.context import Context


class NewKey(BaseModel):
    name: str
    rights: list[str]
    days: Optional[int] = None  # none: it does not end


def router(ctx: Context) -> APIRouter:
    router = APIRouter()

    @router.get("/api/keys", dependencies=ctx.guarded, summary="The API keys: name, rights, when made, last used and ending (never the key itself), and the rights there are")
    def key_list(request: Request):
        return {"login": bool(ctx.password or ctx.token), "items": ctx.keys.listed(),
                "areas": [{"name": name, "title": title, "what": what, "boxes": list(boxes)} for name, (title, what, boxes) in auth.AREAS.items()]}

    @router.post("/api/keys", dependencies=ctx.guarded, summary="**Change:** make an API key. The answer is the only place its value (`key`) is ever shown")
    def key_create(body: NewKey, request: Request):
        ctx.can_change(request)
        if not ctx.password and not ctx.token:
            raise HTTPException(409, "this server has no login, so it lets everybody in and a key would protect nothing: set `api.password` first")
        try:
            for right in auth.rights_of(body.rights):
                ctx.needs(request, right)  # a key never makes one that may do more than itself
            value, key = ctx.keys.create(body.name, body.rights, body.days)
        except ValueError as err:
            raise HTTPException(400, str(err)) from err
        except OSError as err:
            raise HTTPException(500, f"the key could not be saved, so it was not made: {err}") from err
        request.state.detail = {"api_key": key["name"], "rights": key["rights"]}
        return {**key, "key": value}

    @router.delete("/api/keys/{key_id}", dependencies=ctx.guarded, summary="**Change:** revoke an API key: it stops working at once")
    def key_revoke(key_id: str, request: Request):
        ctx.can_change(request)
        try:
            key = ctx.keys.revoke(key_id)
        except OSError as err:
            raise HTTPException(500, f"the key no longer works, but that could not be saved: it would work again after a restart ({err})") from err
        if key is None:
            raise HTTPException(404, "no such key")
        request.state.detail = {"api_key_revoked": key["name"]}
        return {"revoked": key["name"]}

    return router
