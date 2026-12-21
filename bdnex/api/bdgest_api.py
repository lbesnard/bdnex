"""Wish for the albums of a bdgest.com Top 5 (a month, or a year): read the page, show what is in it, let the person untick what they do not want.

The page is fetched with the fetcher of the ``fetch`` configuration and kept compressed in the library (``importer/bdgest.py``), so asking for it
again reads it offline, with the parser of today (``refresh`` asks the site again). Nothing is wished for here: the page of the wishlist sends the
ticked albums to ``POST /api/wishlist``, as it does for an album found by search."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from fastapi import HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from bdnex import wishlist
from bdnex.importer import bdgest, covers
from bdnex.library import Library, thumbs
from fastapi import APIRouter
from bdnex.api.context import Context
from bdnex.api import link_api

COVER = re.compile(r"^https://www\.bedetheque\.com/cache/thb_couv/(?P<name>[\w.\-]{1,120}\.(?:jpe?g|png|gif|webp))$", re.I)  # nothing else is fetched for a cover


class Preview(BaseModel):
    kind: str = "month"            # month | year | address
    year: Optional[int] = None
    month: Optional[int] = None    # 1 to 12 (a month)
    origin: int = 0                # 0 all, 1 Franco-Belge, 2 Manga, 3 Comics (a year)
    url: Optional[str] = None      # kind "address": an address of the site as the person pasted it
    refresh: bool = False          # ask the site again, whatever the library holds


def make_fetch(settings):
    """The page fetcher (a function of its own so that a test can put a fake one)."""
    from bdnex.fetchers import build_fetcher

    return build_fetcher(settings)


def router(ctx: Context) -> APIRouter:
    router = APIRouter()
    settings, guarded, can_change = ctx.settings, ctx.guarded, ctx.can_change
    source_of = link_api.source_of

    @router.post("/api/bdgest/preview", dependencies=guarded,
              summary="**Reaches the site (unless the page is already kept):** the albums of a bdgest.com Top 5 of a month or a year, each marked `new`, `wished` or `owned`")
    def bdgest_preview(body: Preview, request: Request):
        can_change(request)  # the page is fetched and kept; a read-only server does not reach the site
        if body.kind == "address":
            found = bdgest.recognise(body.url or "")
            if found is None:
                raise HTTPException(400, "that is not an address of a bdgest.com Top 5: https://www.bdgest.com/top?DL=09%2F2026 (a month) or https://www.bdgest.com/top/annuel?annee=2026 (a year)")
        else:
            try:
                if body.kind == "month":
                    found = bdgest.recognise(bdgest.month_url(body.year or 0, body.month or 0))
                elif body.kind == "year":
                    found = bdgest.recognise(bdgest.year_url(body.year or 0, body.origin))
                else:
                    raise ValueError("`kind` is month, year or address")
            except ValueError as err:
                raise HTTPException(400, str(err)) from err
        from bdnex.importer.bedetheque.bedetheque import BlockedError

        with Library.for_settings(settings) as lib:
            reader = bdgest.Bdgest(lib, make_fetch(settings))
            try:
                page, fetched, kept = reader.page(found["url"], found["kind"], recache=body.refresh)
            except (bdgest.NotATopPage, BlockedError) as err:
                raise HTTPException(409, str(err)) from err
            except (OSError, ValueError) as err:  # the fetcher could not get it (not set up, the site down, the page saved by hand is not there)
                raise HTTPException(502, f"the page could not be fetched: {err}") from err
            for one in page["lists"]:
                for item in one["items"]:
                    item["state"] = wishlist.state_of(lib, item["album_id"])
                    item["has_cover"] = bool(item.get("cover") and COVER.match(item["cover"]))
        request.state.detail = {"url": found["url"], "kept": kept, "albums": sum(len(one["items"]) for one in page["lists"])}
        return {**page, "url": found["url"], "fetched": fetched, "from_library": kept}

    @router.get("/api/bdgest/cover", dependencies=guarded,
             summary="A cover thumbnail of a Top 5 page (Bédéthèque's `cache/thb_couv/…` only), fetched once and kept: the page's content policy does not let it load a picture from another site")
    def bdgest_cover(url: str = Query(..., max_length=300), width: Optional[int] = Query(None, ge=60, le=800)):
        found = COVER.match(url)
        if found is None:
            raise HTTPException(400, "only a cover thumbnail of bedetheque.com can be loaded here")
        folder = Path(settings.cover_path) / "bdgest"
        target = folder / found["name"]
        if not target.is_file():
            with Library.for_settings(settings, readonly=True) as lib:
                try:
                    data = source_of(settings, lib).fetch_cover(url)
                    covers.check_cover_image(data)
                except (OSError, ValueError) as err:
                    raise HTTPException(404, f"no cover: {err}") from err
            folder.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        return FileResponse(thumbs.get(settings, target, width), headers={"Cache-Control": "private, max-age=86400"})

    return router
