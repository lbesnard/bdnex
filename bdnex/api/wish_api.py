"""The wishlist on the web page: albums you want and do not have yet (``bdnex wish``, the logic is ``bdnex/wishlist.py``).

Wishing for an album is offline: its record comes from the album list. Its page and its cover are read afterwards by a task (``wish-fetch``, queued
behind whatever runs), because pages come through your page fetcher and take seconds each. A file linked to the album grants the wish: the mark goes
by itself (triggers of the schema), so there is nothing to clean."""

from __future__ import annotations

from typing import Optional

from fastapi import HTTPException, Query, Request
from pydantic import BaseModel, Field

from bdnex import wishlist
from bdnex.library import Library, journal
from fastapi import APIRouter
from bdnex.api.context import Context
from bdnex.api import link_api

MAX_ALBUMS = 3000  # in one request: far more than every month of a year of Tops, and still under the size a request may have (`context.MAX_BODY`)


class Remove(BaseModel):
    album_ids: list[int] = Field(max_length=500)  # (an empty list is refused by the handler, after the guard)


class Wish(BaseModel):
    albums: list[str] = Field(max_length=MAX_ALBUMS)  # album page addresses or numbers (an empty list is refused by the handler, after the guard: every writing route answers 403 first)
    fetch: bool = True  # read their pages afterwards (a task)
    origins: dict[str, str] = Field(default_factory=dict, max_length=MAX_ALBUMS)  # album (as in `albums`) -> its origin, when a Top 5 page said it: Franco-Belge, Manga or Comics


def warm(settings) -> None:
    """At server start, in a thread of its own: parse the stored Top pages (what tells the origin of an old wish), so that the first look at the
    wishlist does not wait for it. Never raises."""
    import logging
    import threading

    def work() -> None:
        try:
            if settings.library_path.exists():
                with Library.for_settings(settings, readonly=True) as lib:
                    wishlist.stored_origins(lib)
        except Exception as err:
            logging.getLogger(__name__).info("the stored Top pages were not read ahead: %s", err)

    threading.Thread(target=work, name="bdnex-warm-wishlist", daemon=True).start()


def router(ctx: Context) -> APIRouter:
    router = APIRouter()
    settings, guarded, can_change, jobs, allow_changes = ctx.settings, ctx.guarded, ctx.can_change, ctx.jobs, ctx.allow_changes
    source_of = link_api.source_of

    @router.get("/api/wishlist", dependencies=guarded,
             summary="The albums you want and have no file for: searched (`q`), filtered by `genre`, `year`, `kind` (series or oneshot) and `origin` (Franco-Belge, Manga, Comics or none), sorted (`sort`: added, title, series, year, authors, publisher, rating, weighted (the albums nobody rated last); `desc`; `rating` and `rating_on` filter on the stars) and paged (`limit`, `offset`)")
    def wishlist_items(q: str = Query("", max_length=200), genre: str = Query("", max_length=100), year: Optional[int] = None, kind: str = Query("", max_length=10), origin: str = Query("", max_length=20),
                       rating: str = Query("", max_length=4, description="at least 3, 3.5, 4 or 4.5 stars, or `none` (nobody rated it)"),
                       rating_on: str = Query("weighted", description="the number `rating` reads: `weighted` or `rating` (the site's own)"),
                       sort: str = Query("added"), desc: bool = False, limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0)):
        if not settings.library_path.exists():
            return {"items": [], "total": 0, "count": 0, "unread": 0, "genres": [], "years": [], "offset": 0, "limit": limit}
        with Library.for_settings(settings, readonly=True) as lib:
            try:
                return wishlist.listing(lib, sort, desc, q, genre, year, limit, offset, kind, origin, rating, rating_on)
            except ValueError as err:
                raise HTTPException(400, str(err)) from err

    @router.post("/api/wishlist", dependencies=guarded,
              summary="**Change:** wish for albums (by address or number; offline), then a task reads their pages and covers")
    def wishlist_add(body: Wish, request: Request):
        can_change(request)
        if not body.albums:
            raise HTTPException(400, "give at least one album")

        def do():
            added, messages = [], []
            with Library.for_settings(settings) as lib, journal.record(lib, f"Wish for {len(body.albums)} album(s)"):
                source = source_of(settings, lib)
                for text in body.albums:
                    try:
                        added.append(wishlist.add(lib, source, text, origin=body.origins.get(text)))
                    except wishlist.Refused as err:
                        messages.append(str(err))
            return {"added": added, "messages": messages}

        def read_them(done):
            """The pages and the covers of what was added, each a task in its own queue (whether the wishes were made at once or after waiting)."""
            done["job"] = None
            if body.fetch and done["added"]:
                from bdnex.api.jobs import Busy, JobError

                try:
                    done["job"] = jobs.start("wish-fetch", {"preview": False}, allow_changes=allow_changes, queue=True).id  # the pages: the site's queue
                    jobs.start("wish-covers", {"preview": False}, allow_changes=allow_changes, queue=True)  # the covers: a queue of their own, beside it
                except (JobError, Busy) as err:
                    done["messages"].append(f"their pages were not requested ({err}): `bdnex wish fetch` does it")
            return done

        def later(log):
            for _ in range(360):  # half an hour
                with Library.for_settings(settings) as lib:
                    if lib.writable_within(5):
                        break
            return read_them(do())

        with Library.for_settings(settings) as lib:
            free = lib.writable_within(1.5)  # (a task of another queue can hold the file: waiting for it here kept the button dead for 30 seconds, then failed)
        if not free or jobs.busy() or jobs.queued():  # the wishes wait their turn
            job = jobs.submit(f"Wish for {len(body.albums)} album(s)", later)
            request.state.detail = {"queued": True, "job": job.id}
            return {"added": [], "messages": [], "job": None, "queued": job.id}
        done = read_them(do())
        request.state.detail = {"added": len(done["added"])}
        return done

    @router.post("/api/wishlist/remove", dependencies=guarded, summary="**Change:** take several wishes back, as one step for Undo")
    def wishlist_remove_many(body: Remove, request: Request):
        can_change(request)
        if not body.album_ids:
            raise HTTPException(400, "give at least one album")
        with Library.for_settings(settings) as lib, journal.record(lib, f"Take {len(body.album_ids)} album(s) off the wishlist"):
            removed = [album_id for album_id in dict.fromkeys(body.album_ids) if wishlist.remove(lib, album_id)]
        request.state.detail = {"removed": len(removed)}
        return {"removed": len(removed), "not_wished": len(set(body.album_ids)) - len(removed)}

    @router.delete("/api/wishlist/{album_id}", dependencies=guarded, summary="**Change:** take a wish back")
    def wishlist_remove(album_id: int, request: Request):
        can_change(request)
        with Library.for_settings(settings) as lib, journal.record(lib, "Take an album off the wishlist"):
            if not wishlist.remove(lib, album_id):
                raise HTTPException(404, f"album {album_id} is not wanted")
        request.state.detail = {"album_id": album_id}
        return {"removed": album_id}

    return router
