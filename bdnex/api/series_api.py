"""Series: what you own and what is missing."""

from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from bdnex import ratings
from bdnex.api.context import Context
from bdnex.library import journal, series_list, Library
from bdnex.ui import missing_cmd


class SeriesComplete(BaseModel):
    complete: bool = True


def router(ctx: Context) -> APIRouter:
    router = APIRouter()
    settings, guarded, library = ctx.settings, ctx.guarded, ctx.library

    @router.get("/api/series", dependencies=guarded, summary="Series, what you own and what is missing")
    def series(name: str = Query("", description="words of the series name"), missing: bool = False,
               genre: str = Query("", max_length=100, description="a genre of the albums you have of it"),
               year: Optional[int] = Query(None, description="a year of the albums you have of it"),
               sort: str = Query("name", description="name, missing, owned, complete (share you have), year (latest) or rating (the average of its albums) or weighted (the same with few votes counting for less)"), desc: bool = False,
               without: str = Query("", description="`integrale`, `hs`, `other` (comma-separated): left out of the counts and of what is missing"),
               lib: Library = Depends(library)):
        try:
            return series_list.listing(lib, name.split(), missing, genre, year, sort, desc, [w for w in without.split(",") if w])
        except ValueError as err:
            raise HTTPException(400, str(err)) from err

    @router.get("/api/missing", dependencies=guarded, summary="The shopping list: the albums of your series you do not have (`bdnex missing`)")
    def missing(name: str = Query("", max_length=200, description="words of the series name"),
                specials: bool = Query(False, description="also the albums with no volume number (hors-séries, intégrales, other editions)"),
                new: Optional[int] = Query(None, ge=1, le=36500, description="only what appeared in the last days, as seen when a series page was read again"),
                how: Optional[Literal["list", "markdown", "csv"]] = Query(None, description="the list as `text` in this shape, instead of `items`"),
                lib: Library = Depends(library)):
        rows, unknown = missing_cmd.gaps(lib, name.split(), specials, new)
        answer = {"count": len(rows), "series": len({r["series_id"] for r in rows}), "unknown": unknown}
        if how:
            return {**answer, "text": missing_cmd.render(rows, how)}
        wished = lib.wished_by_source_id()
        return {**answer, "items": [{**row, "album_id": wished.get(row["source_id"]), "wanted": row["source_id"] in wished} for row in rows]}

    @router.post("/api/series/{series_id}/complete", dependencies=guarded,
              summary="**Change:** say a series is complete (nothing is missing from it, whatever the site lists), or not")
    def series_complete(series_id: int, body: SeriesComplete, request: Request):
        def work():
            with Library.for_settings(settings) as lib, journal.record(lib, "Series complete" if body.complete else "Series not complete"):
                if not lib.set_series_complete(series_id, body.complete):
                    raise HTTPException(404, f"no series {series_id}")
            return {"complete": body.complete}, {"series_id": series_id, "complete": body.complete}
        return ctx.run_or_queue(request, "Series complete" if body.complete else "Series not complete", work)

    @router.get("/api/series/{series_id}", dependencies=guarded, summary="One series: each volume, owned or missing")
    def series_detail(series_id: int, lib: Library = Depends(library)):
        row = lib.conn.execute("SELECT * FROM series WHERE id = ?", (series_id,)).fetchone()
        if row is None:
            raise HTTPException(404, f"no series {series_id}")
        import json as _json

        known = _json.loads(row["extra"]).get("albums")
        mine = {r["source_id"]: dict(r) for r in lib.conn.execute(
            "SELECT a.id, a.source_id, a.title, a.volume, a.alternate_number, a.cover_file, a.url, a.rating, json_extract(a.extra, '$.rating_votes') AS votes, "
            "(SELECT COUNT(*) FROM files f WHERE f.album_id = a.id) AS files FROM albums a WHERE a.series_id = ?", (series_id,))}
        wished = lib.wished_ids()
        mean = ratings.library_mean(lib.conn)
        volumes = []
        for entry in known if known is not None else []:
            have = mine.pop(str(entry["source_id"]), None)
            volumes.append({"volume": entry.get("volume"), "title": entry.get("title"), "url": entry.get("url"),
                            "special": sorted(series_list.special_kinds(entry.get("volume"), entry.get("title"))),
                            "album_id": have["id"] if have else None, "owned": bool(have and have["files"]),
                            "wanted": bool(have and have["id"] in wished), "has_cover": bool(have and have["cover_file"]),
                            "rating": ratings.rated(have["rating"]) if have else None, "votes": have["votes"] if have and isinstance(have["votes"], int) else None,
                            "weighted": ratings.weighted(have["rating"], have["votes"] if isinstance(have["votes"], int) else None, mean) if have else None})
        for have in mine.values():  # albums of the series the source's list does not show (or no list at all)
            volumes.append({"volume": have["volume"], "title": have["title"], "url": have["url"], "album_id": have["id"],
                            "special": sorted(series_list.special_kinds(have["volume"], have["alternate_number"])),
                            "owned": bool(have["files"]), "wanted": have["id"] in wished, "has_cover": bool(have["cover_file"]),
                            "rating": ratings.rated(have["rating"]), "votes": have["votes"] if isinstance(have["votes"], int) else None,
                            "weighted": ratings.weighted(have["rating"], have["votes"] if isinstance(have["votes"], int) else None, mean)})
        volumes.sort(key=lambda v: (v["volume"] is None, v["volume"] or 0, v["title"] or ""))
        return {"id": row["id"], "name": row["name"], "url": row["url"], "list_known": known is not None, "complete": bool(row["complete"]), "volumes": volumes}

    return router
