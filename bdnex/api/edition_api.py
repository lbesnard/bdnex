"""The editions of an album on the page: which one a file is (the original or a reprint with its own cover, ISBN and page count), the cover of each
to compare with the file's own, the best one by cover, and the covers downloaded in the background.

Reading costs nothing: the editions come from the album's data or the page already stored, and the covers from disk. Downloading a cover reaches
the site, so it is a change like any that does (``can_change``) and runs as a task behind the others. Choosing is one change on one file (one step for undo)."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Optional

from fastapi import Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from bdnex.library import Library, editions, thumbs
from fastapi import APIRouter
from bdnex.api.context import Context

logger = logging.getLogger(__name__)


class Pick(BaseModel):
    edition: Optional[str] = None  # the site's number of the edition; empty: not chosen (the album's own facts, the original's)


def router(ctx: Context) -> APIRouter:
    router = APIRouter()
    settings, guarded, library, can_change, jobs, file_change = ctx.settings, ctx.guarded, ctx.library, ctx.can_change, ctx.jobs, ctx.file_change

    @router.get("/api/files/{file_id}/editions", dependencies=guarded,
             summary="The editions of the file's album (the original and its reprints), each with its cover and facts, the one the file's cover looks like, and the one chosen")
    def file_editions(file_id: int, lib: Library = Depends(library)):
        row = lib.file_by_id(file_id)
        if row is None:
            raise HTTPException(404, f"no file {file_id}")
        return editions.panel(settings, lib, row)

    @router.get("/api/albums/{album_id}/editions/{edition_id}/cover", dependencies=guarded, summary="The cover of one edition of an album, once downloaded")
    def edition_cover(album_id: int, edition_id: str, width: Optional[int] = Query(None, ge=60, le=800), lib: Library = Depends(library)):
        album = lib.get_album(album_id)
        found = editions.find(editions.editions_of(lib, album), edition_id)
        if album is None or found is None:
            raise HTTPException(404, f"no edition {edition_id} for album {album_id}")
        target = editions.cover_file(settings, album, found)
        if target is None or not target.is_file() or settings.cover_path.resolve() not in target.resolve().parents:
            raise HTTPException(404, "this edition's cover is not downloaded yet")
        return FileResponse(thumbs.get(settings, target, width), headers={"Cache-Control": "private, max-age=3600" if width else "private, max-age=600"})

    @router.post("/api/files/{file_id}/editions/covers", dependencies=guarded,
              summary="**Reaches the site:** download, in the background, the covers of the album's editions that are not on disk yet")
    def fetch_covers(file_id: int, request: Request):
        can_change(request)
        with Library.for_settings(settings, readonly=True) as lib:
            row = lib.file_by_id(file_id)
            if row is None:
                raise HTTPException(404, f"no file {file_id}")
            album = lib.get_album(row["album_id"]) if row.get("album_id") is not None else None
            missing = editions.missing_covers(settings, album, editions.editions_of(lib, album)) if album else []
        if not missing:
            return {"queued": None, "missing": 0}
        job = jobs.submit(f"Download {len(missing)} edition cover(s) of {album['title']}", lambda log: download(album["id"]))
        request.state.detail = {"album": album["id"], "covers": len(missing), "job": job.id}
        return {"queued": job.id, "missing": len(missing)}

    def download(album_id: int) -> dict[str, Any]:
        from bdnex.importer.registry import create_source

        with Library.for_settings(settings) as lib:
            album = lib.get_album(album_id)
            options = editions.editions_of(lib, album)
            source = create_source(settings.source, lib, settings)
            saved = editions.download_covers(settings, source, album, options)
        return {"saved": saved}

    @router.post("/api/files/{file_id}/edition", dependencies=guarded, summary="**Change:** say which edition of its album a file is (empty: not chosen)")
    def pick(file_id: int, body: Pick, request: Request):
        def act(lib, row):
            try:
                editions.choose(lib, row["path"], body.edition or None, by_hand=True)
            except ValueError as err:
                raise HTTPException(409, str(err)) from err
            return {"edition": body.edition or None}
        return file_change(request, file_id, act, "Edition")

    @router.post("/api/files/{file_id}/edition/auto", dependencies=guarded,
              summary="**Change:** choose the edition the file's cover looks like, when it is clearly one (else nothing changes)")
    def pick_by_cover(file_id: int, request: Request):
        def act(lib, row):
            _, _, best = editions.suggestion_for(lib, settings, row)
            if best is None:
                raise HTTPException(409, "no edition stands out by its cover: download the covers, or choose by hand")
            editions.choose(lib, row["path"], str(best.edition["id"]))
            return {"edition": str(best.edition["id"]), "name": editions.name(best.edition), "score": best.score}
        return file_change(request, file_id, act, "Edition by cover")

    @router.post("/api/albums/{album_id}/editions/auto", dependencies=guarded,
              summary="**Change:** for every file of an album, choose the edition its cover looks like when it is clearly one")
    def album_by_cover(album_id: int, request: Request):
        from bdnex.library import journal

        def work():
            with Library.for_settings(settings) as lib:
                if lib.get_album(album_id) is None:
                    raise HTTPException(404, f"no album {album_id}")
                chosen, left = [], []
                with journal.record(lib, "Editions by cover"):
                    for row in lib.files_for_album(album_id):
                        _, _, best = editions.suggestion_for(lib, settings, row)
                        if best is None:
                            left.append(Path(row["path"]).name)
                        else:
                            editions.choose(lib, row["path"], str(best.edition["id"]))
                            chosen.append({"file": Path(row["path"]).name, "name": editions.name(best.edition), "score": best.score})
            return {"chosen": chosen, "left": left}, {"album": album_id, "chosen": len(chosen), "left": len(left)}
        return ctx.run_or_queue(request, "Editions by cover", work)

    return router
