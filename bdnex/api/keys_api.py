"""The API keys of the Settings page: make one, see them, revoke one. The keys themselves are in :mod:`bdnex.api.auth`."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from bdnex.api import auth
from bdnex.api.context import Context


class NewKey(BaseModel):
    name: str
    access: str = "read"
    days: Optional[int] = None  # none: it does not end


def router(ctx: Context) -> APIRouter:
    router = APIRouter()

    @router.get("/api/keys", dependencies=ctx.guarded, summary="The API keys: name, access, when made, last used and ending (never the key itself). Needs a login or a `full` key")
    def key_list(request: Request):
        ctx.needs(request, "full")
        return {"login": bool(ctx.password or ctx.token), "access": [{"name": name, "what": what} for name, what in auth.ACCESS.items()], "items": ctx.keys.listed()}

    @router.post("/api/keys", dependencies=ctx.guarded, summary="**Change:** make an API key. The answer is the only place its value (`key`) is ever shown")
    def key_create(body: NewKey, request: Request):
        ctx.can_change(request, "full")
        if not ctx.password and not ctx.token:
            raise HTTPException(409, "this server has no login, so it lets everybody in and a key would protect nothing: set `api.password` first")
        try:
            value, key = ctx.keys.create(body.name, body.access, body.days)
        except ValueError as err:
            raise HTTPException(400, str(err)) from err
        except OSError as err:
            raise HTTPException(500, f"the key could not be saved, so it was not made: {err}") from err
        request.state.detail = {"api_key": key["name"], "access": key["access"]}
        return {**key, "key": value}

    @router.delete("/api/keys/{key_id}", dependencies=ctx.guarded, summary="**Change:** revoke an API key: it stops working at once")
    def key_revoke(key_id: str, request: Request):
        ctx.can_change(request, "full")
        try:
            key = ctx.keys.revoke(key_id)
        except OSError as err:
            raise HTTPException(500, f"the key no longer works, but that could not be saved: it would work again after a restart ({err})") from err
        if key is None:
            raise HTTPException(404, "no such key")
        request.state.detail = {"api_key_revoked": key["name"]}
        return {"revoked": key["name"]}

    return router
