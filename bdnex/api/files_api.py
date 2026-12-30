"""Files: listing, the heart, spare versions, the trash, and the pictures of their pages."""

from __future__ import annotations

import functools
import os
import shutil
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from bdnex.api.context import terms, Context, MAX_LIMIT
from bdnex.formatting import trim_heap
from bdnex.library import journal, Library
from bdnex.library.query import QueryError, trash_ids


class TrashDelete(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=5000)


class FileSpare(BaseModel):
    spare: bool = True


class FileFavorite(BaseModel):
    favorite: bool = True


class FilesFavorite(BaseModel):
    file_ids: list[int] = Field(max_length=2000)  # (an empty list is refused by the handler, after the guard)
    favorite: bool = True


class FileTrash(BaseModel):
    reason: str = "moved to the trash from the web page"


def router(ctx: Context) -> APIRouter:
    router = APIRouter()
    settings, guarded, library, can_change, file_change = ctx.settings, ctx.guarded, ctx.library, ctx.can_change, ctx.file_change

    @router.post("/api/files/{file_id}/spare", dependencies=guarded, summary="**Change:** mark a file as a spare version of its album (or not)")
    def file_spare(file_id: int, body: FileSpare, request: Request):
        def act(lib, row):
            if body.spare:  # a spare version needs a main file: the only file of an album is never an extra version of it
                if row.get("album_id") is None:
                    raise HTTPException(409, "this file has no album: link it to one first (a spare version is an extra file of an album)")
                if not [f for f in lib.files_for_album(row["album_id"]) if f["path"] != row["path"] and not f["spare"]]:
                    raise HTTPException(409, "this is the main file of its album and no other file holds it: make another file the main one first "
                                             "(a spare version needs a main file, or `move` would send the only copy to the spare versions folder)")
            lib.set_file_fields(row["path"], spare=int(body.spare))
            return {"spare": body.spare, "note": "`move` puts it in the spare versions folder" if body.spare else "`move` puts it with its album"}
        return file_change(request, file_id, act, "Spare version" if body.spare else "Not a spare version")

    @router.post("/api/files/{file_id}/favorite", dependencies=guarded,
              summary="**Change:** put the heart on a file, or take it off (the mark `favorite`: `attr:favorite`, and the Library's Favorites filter)")
    def file_favorite(file_id: int, body: FileFavorite, request: Request):
        def act(lib, row):
            if body.favorite:
                lib.set_attr("file", row["id"], "favorite", "yes")
            else:
                lib.remove_attr("file", row["id"], "favorite")
            return {"favorite": body.favorite}
        return file_change(request, file_id, act, "Favorite" if body.favorite else "Not a favorite")

    @router.post("/api/favorites", dependencies=guarded,
              summary="**Change:** put the heart on several files (or take it off), as one step for Undo")
    def files_favorite(body: FilesFavorite, request: Request):
        can_change(request)
        if not body.file_ids:
            raise HTTPException(400, "give at least one file")

        def work():
            with Library.for_settings(settings) as lib, journal.record(lib, f"{'Favorite' if body.favorite else 'Not a favorite'}: {len(body.file_ids)} file(s)"):
                unknown = [file_id for file_id in dict.fromkeys(body.file_ids) if lib.file_by_id(file_id) is None]
                if unknown:  # checked first: one that does not exist must not leave the others changed
                    raise HTTPException(404, f"no file {unknown[0]}")
                for file_id in dict.fromkeys(body.file_ids):
                    if body.favorite:
                        lib.set_attr("file", file_id, "favorite", "yes")
                    else:
                        lib.remove_attr("file", file_id, "favorite")
            return {"files": len(set(body.file_ids)), "favorite": body.favorite}, {"files": len(body.file_ids), "favorite": body.favorite}
        return ctx.run_or_queue(request, f"{'Favorite' if body.favorite else 'Not a favorite'}: {len(body.file_ids)} file(s)", work)

    @router.post("/api/files/{file_id}/unlink", dependencies=guarded, summary="**Change:** forget which album a file belongs to")
    def file_unlink(file_id: int, request: Request):
        def act(lib, row):
            lib.set_file_album(row["path"], None)
            return {"unlinked": True, "note": "`bdnex import` matches it again whenever you like"}
        return file_change(request, file_id, act, "Unlink")

    @router.post("/api/files/{file_id}/trash", dependencies=guarded, summary="**Change:** move a file to the trash (it can be restored)")
    def file_trash(file_id: int, body: FileTrash, request: Request):
        from bdnex import trash

        def act(lib, row):
            source = settings.source_for(row["path"])
            if source is not None and source.mode == "copy":
                raise HTTPException(409, "this file is under a source that is only copied from: it is never changed")
            if not os.path.exists(row["path"]):
                raise HTTPException(409, "this file is not on the disk (any more)")
            try:
                entry = trash.move_to_trash(lib, settings, row["path"], body.reason[:200] or "moved to the trash from the web page", row=row)
            except OSError as err:
                raise HTTPException(500, f"could not move it: {err}") from err
            return {"trashed": True, "trash_id": entry}
        return file_change(request, file_id, act)

    @router.get("/api/files", dependencies=guarded, summary="Files matching a query")
    def files(q: str = Query("", description="`bdnex ls --files` terms"),
              limit: int = Query(100, ge=1, le=MAX_LIMIT), offset: int = Query(0, ge=0),
              lib: Library = Depends(library)):
        try:
            total, rows = lib.page(terms(q), files=True, limit=limit, offset=offset)
        except QueryError as err:
            raise HTTPException(400, f"bad query: {err}") from err
        return {"count": total, "offset": offset, "limit": limit, "items": rows}

    @router.post("/api/trash/delete", dependencies=guarded,
              summary="**Change:** delete for good the ticked entries of the trash (`ids`); a record that points outside the trash is only forgotten, a file that cannot be deleted keeps its record")
    def trash_delete(body: TrashDelete, request: Request):
        from bdnex import trash

        def work():
            wanted, problems = set(body.ids), []
            with Library.for_settings(settings) as lib:
                count, freed = trash.empty(lib, [e for e in lib.trash_entries() if e["id"] in wanted], settings, problems)
            return {"deleted": count, "freed": freed, "problems": problems[:10]}, {"deleted": count, "freed": freed}
        return ctx.run_or_queue(request, f"Delete {len(body.ids)} file(s) of the trash for good", work, access="full")

    @router.get("/api/trash", dependencies=guarded, summary="Files waiting in the trash, the room they take and the room left on that disk")
    def trash(lib: Library = Depends(library)):
        rows = lib.trash_entries()
        from bdnex import trash as trashing

        changes = trashing.changes_of(lib, rows)
        for row in rows:  # a record made while another collection folder was set (or whose file was deleted by hand) points at nothing here
            row["in_trash"] = Path(row["trash_path"]).exists()
            row["made"] = changes.get(row["id"])  # the converted / repaired file next to this original: its size, the change in percent, how much to worry
        folder = Path(settings.trash_path)
        free = None
        if folder.exists() or not rows:  # (files listed but no folder: a disk that is not mounted; another disk's room would be wrong)
            try:
                free = shutil.disk_usage(next(p for p in (folder, *folder.parents) if p.exists())).free  # (the folder is made with the first file)
            except OSError:
                pass
        return {"count": len(rows), "items": rows, "folder": str(folder), "size": sum(r["size"] or 0 for r in rows if r["in_trash"]), "free": free}

    @router.get("/api/trash/search", dependencies=guarded, summary="Which entries of the trash a search finds (`q`, the words of `bdnex ls`): their `ids`, in order")
    def trash_search(q: str = "", lib: Library = Depends(library)):
        try:
            return {"ids": trash_ids(lib.conn, terms(q))}
        except QueryError as err:
            raise HTTPException(400, str(err)) from err

    @router.get("/api/files/{file_id}/cover", dependencies=guarded, summary="The first page of a file, as a small picture")
    def file_cover(file_id: int, width: int = Query(320, ge=60, le=800), lib: Library = Depends(library)):
        from bdnex.importer import covers
        from bdnex import pictures

        from bdnex.library import filecovers

        row = lib.file_by_id(file_id)
        if row is None:
            raise HTTPException(404, f"no file {file_id}")

        @functools.lru_cache(maxsize=1)  # (one read of the archive per request, whatever path is taken below)
        def first_page():
            return covers.front_cover(row["path"], row["format"]) if Path(row["path"]).exists() else None
        if width <= filecovers.WIDTH:  # the usual sizes: the kept small picture (made once, from the file, when it is not there)
            kept = filecovers.get(settings, row, first_page)
            if kept:
                return Response(filecovers.scaled(kept, width), media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})
        image = first_page()
        small = pictures.small_png(image, width=width) if image else None
        if not small:
            raise HTTPException(404, "no first page could be read from this file")
        return Response(small[0], media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})

    @router.get("/api/files/{file_id}/page/{number}", dependencies=guarded,
             summary="One page of a file (1 is the first), as a picture at most `width` pixels wide: to read the credits of a doubtful match")
    def file_page(file_id: int, number: int, width: int = Query(900, ge=100, le=1600), lib: Library = Depends(library)):
        from bdnex.importer import covers
        from bdnex import pictures

        row = lib.file_by_id(file_id)
        if row is None:
            raise HTTPException(404, f"no file {file_id}")
        if number < 1:
            raise HTTPException(400, "pages are numbered from 1")
        image, count = covers.page_image(row["path"], row["format"], number - 1) if Path(row["path"]).exists() else (None, 0)
        if number > count:  # (the reader clamps to the last page; a viewer asking past it is a mistake)
            raise HTTPException(404, f"this file has {count} page(s)")
        small = pictures.small_png(image, width=width) if image else None
        del image
        trim_heap()  # (the full-size page is freed: hand its memory back)
        if not small:
            raise HTTPException(404, "this page could not be read from the file")
        return Response(small[0], media_type="image/png", headers={"Cache-Control": "private, max-age=3600", "X-Page-Count": str(count)})

    @router.get("/api/files/{file_id}/download", dependencies=guarded, summary="The file itself, as it is on the disk (nothing is converted or written)")
    def file_download(file_id: int, lib: Library = Depends(library)):
        row = lib.file_by_id(file_id)
        if row is None:
            raise HTTPException(404, f"no file {file_id}")
        path = Path(row["path"])
        if not path.is_file():
            raise HTTPException(404, "the file is not on the disk")
        return FileResponse(path, filename=path.name, headers={"Cache-Control": "no-store"})

    return router
