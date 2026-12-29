"""Albums: listing, one album, editing them by hand, their covers, your marks and what a file could be."""

from __future__ import annotations

import contextlib
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from bdnex import ratings
from bdnex.api.context import terms, Context, MAX_LIMIT
from bdnex.library import browse, journal, Library, thumbs
from bdnex.library.edits import MAX_BULK
from bdnex.library.query import QueryError
from bdnex.organizer import template as tpl_module


class MarksChange(BaseModel):
    q: str
    set: dict[str, str] = {}
    remove: list[str] = []
    albums: bool = False       # mark the albums the query finds, not the files
    preview: bool = False


class AlbumEdit(BaseModel):
    preview: bool = True        # a preview shows the changes and stores nothing
    fields: dict[str, Any]      # the album's fields as `bdnex edit` shows them: title, volume, credits {role: [names]}, ...
    kind: Optional[str] = None  # `oneshot`: the album leaves its series; `series`: a one-shot joins `fields.series` (kept across re-imports)
    restore: list[str] = []     # fields (the form's keys) to put back to what the site says: your edit of each is forgotten
    only_file: Optional[int] = None  # a file id: when other files share the album, this file gets an album of its own first, and only it changes


class BulkEdit(BaseModel):
    q: str                      # which albums, as in `bdnex ls`
    set: list[str]              # `publisher=Soleil`, `genres=Humour; Fantasy`, `credits.Writer=A; B` (as `bdnex edit --set`)
    preview: bool = True


def router(ctx: Context) -> APIRouter:
    router = APIRouter()
    settings, jobs, guarded, library, can_change = ctx.settings, ctx.jobs, ctx.guarded, ctx.library, ctx.can_change

    @router.get("/api/stats", dependencies=guarded, summary="What the library holds, as `bdnex stats --json`")
    def stats(q: str = Query("", description="only these albums and files (`bdnex ls` terms)"), lib: Library = Depends(library)):
        from bdnex.ui import stats_cmd

        try:
            return stats_cmd.summary(lib, terms(q))
        except QueryError as err:
            raise HTTPException(400, f"bad query: {err}") from err

    @router.get("/api/fields", dependencies=guarded, summary="The fields a query can use, with their kind and help")
    def fields():
        from bdnex.ui import stats_cmd

        return {"items": stats_cmd.field_list()}

    @router.get("/api/albums", dependencies=guarded, summary="Albums matching a query")
    def albums(q: str = Query("", description="`bdnex ls` terms"), limit: int = Query(100, ge=1, le=MAX_LIMIT),
               offset: int = Query(0, ge=0), lib: Library = Depends(library)):
        try:
            total, rows = lib.page(terms(q), limit=limit, offset=offset)
        except QueryError as err:
            raise HTTPException(400, f"bad query: {err}") from err
        return {"count": total, "offset": offset, "limit": limit, "items": rows}

    @router.get("/api/albums/{album_id}", dependencies=guarded, summary="One album, with its files")
    def album(album_id: int, lib: Library = Depends(library)):
        found = lib.get_album(album_id)
        if found is None:
            raise HTTPException(404, f"no album {album_id}")
        found["files"] = lib.files_for_album(album_id)
        found["weighted"] = ratings.weighted(found.get("rating"), ratings.votes_of(found), ratings.library_mean(lib.conn))
        from bdnex.library.models import effective

        found["in_use"] = {key: effective(found, key) for key in ("collection", "cycle")}  # what the edit form shows: yours, else the site's
        from bdnex.library import manual

        found["site"] = manual.site_form(settings, lib, album_id) or {}  # what the site says, offline: the edit form's Restore buttons
        found["path_fields"] = sorted(tpl_module.form_fields_used(settings.paths))  # the fields the form colours: they decide where the file goes
        found["marks"] = lib.attrs_of("album", album_id)
        names = sorted({name for people in (found.get("credits") or {}).values() for name in people})
        found["people"] = {r["name"]: {"id": r["id"], "site": r["bedetheque_id"]} for r in lib.conn.execute(  # a credit opens its author's popup
            f"SELECT id, name, bedetheque_id FROM people WHERE name IN ({','.join('?' * len(names))})", names)} if names else {}
        from bdnex.library import editions as edition_list

        options = edition_list.editions_of(lib, found)
        found["editions"] = [{"id": str(e["id"]), "name": edition_list.name(e), "text": edition_list.describe(e)} for e in options]
        # each file as the Library's card has it (`row`: the heart, what was read, how it was linked, the scores): the popup shows the same things with the same code
        from bdnex.api import komga_api
        from bdnex.api.browse_api import chosen_edition, row_json

        ids = [file["id"] for file in found["files"]]
        rows, hearts, read = {row.file_id: row for row in browse.rows_of(lib, settings, ids)}, browse.favorite_ids(lib, ids), komga_api.read_states(settings, lib)
        for file in found["files"]:
            file["marks"] = lib.attrs_of("file", file["id"])
            file["row"] = {**row_json(rows[file["id"]]), "favorite": file["id"] in hearts, "read": read.get(file["id"]),
                           "editions": chosen_edition(settings, found, options, file.get("edition"))}
        return found

    def apply_edits(lib_edit: Library, changes: dict[int, dict[str, Any]], label: str = "Edit albums") -> None:
        with journal.record(lib_edit, label):  # one step for undo and redo
            for album_id, change in changes.items():
                lib_edit.edit_album(album_id, change)

    @router.post("/api/albums/{album_id}/edit", dependencies=guarded,
              summary="**Change (unless a preview):** edit an album's metadata by hand, as `bdnex edit` does")
    def album_edit(album_id: int, body: AlbumEdit, request: Request):
        from bdnex.library import edits

        if not body.preview:
            can_change(request)
            if jobs.busy():
                raise HTTPException(409, "a task is running: wait for it to finish, or cancel it")
        lib = Library.for_settings(settings, readonly=body.preview)
        stack = contextlib.ExitStack()  # a real edit is one step for undo and redo (a preview writes nothing)
        step = stack.enter_context(journal.record(lib, f"Edit album {album_id}")) if not body.preview else None
        try:
            album = lib.get_album(album_id)
            if album is None:
                raise HTTPException(404, f"no album {album_id}")
            if step is not None:
                names = sorted({*body.fields, *(["kind"] if body.kind else []), *(["restore"] if body.restore else [])})
                step.label = f"Edit “{album.get('title') or album_id}”: {', '.join(names)[:80]}"
            problems: list[str] = []
            split = ""
            if body.only_file is not None:
                from bdnex.library import twins

                file = lib.file_by_id(body.only_file)
                if file is None or file.get("album_id") != album_id:
                    raise HTTPException(404, "that file is not linked to this album")
                others = [f for f in lib.files_for_album(album_id) if f["path"] != file["path"]]
                if others:
                    split = f"this file gets an album of its own (it shared this one with {len(others)} other file(s)): only it changes"
                    if not body.preview:
                        album_id = twins.own_album(lib, file["path"], album.get("volume"), album.get("alternate_number"))
                        album = lib.get_album(album_id)
            if body.kind not in (None, "", "oneshot", "series"):
                raise HTTPException(400, "`kind` is `oneshot` or `series` (or left out)")
            fields = {k: v for k, v in body.fields.items() if k not in body.restore}  # a restored field is not also an edit
            restore = list(dict.fromkeys(body.restore))
            if restore:
                from bdnex.library import manual

                known = {key for key, _, _ in manual.FIELDS} | {"genres"}
                if not set(restore) <= known:
                    raise HTTPException(400, f"cannot restore: {', '.join(sorted(set(restore) - known))}")
                site = manual.site_form(settings, lib, album_id)
                if site is None:
                    raise HTTPException(400, "this album is not from the site (or its page is not stored): there is nothing to go back to")
            leaves = body.kind == "oneshot" and album["kind"] == "series"
            joins = ""
            if body.kind == "oneshot" or (body.kind == "series" and album["kind"] != "series"):
                typed = fields.pop("series", None)  # not an edit: a one-shot has no series, and a series to join is not a rename
                if body.kind == "series":
                    joins = str(typed or "").strip()
                    if not joins:
                        raise HTTPException(400, "type the name of the series the album joins")
            change = edits.doc_changes(album, fields, problems)
            if problems:
                raise HTTPException(400, "; ".join(problems))
            lines = edits.describe_changes({album_id: album}, {album_id: change}) if change else []
            if split:
                lines.insert(0, split)
            if leaves:
                lines.append(f"series: {album.get('series')!r} -> (none): the album leaves its series and becomes a one-shot")
            if change and not body.preview:
                apply_edits(lib, {album_id: change})
            if joins:
                lines.append(f"series: (none) -> {joins!r}: the album joins that series")
            for key in restore:
                lines.append(f"{key}: back to what the site says ({(site.get(key) or '(nothing)')[:60]!r}); your edit of it is forgotten")
            if restore and not body.preview:
                manual.forget_edits(lib, album_id, restore)
            if leaves and not body.preview:
                lib.make_oneshot(album_id)
            if joins and not body.preview:
                lib.assign_series(album_id, joins)
            change = change or ({"split": True} if split and not body.preview else {})
            change = change or ({"kind": "oneshot"} if leaves else {"kind": "series"} if joins else {"restore": restore} if restore else {})
            return {"changed": bool(change), "stored": bool(change) and not body.preview, "changes": lines,
                    "album": lib.get_album(album_id) if not body.preview else album}
        except (ValueError, KeyError) as err:
            raise HTTPException(400, str(err)) from err
        finally:
            stack.close()  # (the step is kept here)
            lib.close()

    @router.post("/api/edit", dependencies=guarded,
              summary="**Change (unless a preview):** one change on every album a query finds, as `bdnex edit --set`")
    def bulk_edit(body: BulkEdit, request: Request):
        from bdnex.library import edits

        if not body.q.strip():
            raise HTTPException(400, "give a query: this changes every album it finds")
        if not body.set:
            raise HTTPException(400, "nothing to set")
        if not body.preview:
            can_change(request)
            if jobs.busy():
                raise HTTPException(409, "a task is running: wait for it to finish, or cancel it")
        try:
            assignments = edits.parse_assignments(body.set)
        except ValueError as err:
            raise HTTPException(400, f"bad value: {err}") from err
        lib = Library.for_settings(settings, readonly=body.preview)
        try:
            try:
                rows = [r for r in lib.query(terms(body.q)) if r.get("id")]
            except QueryError as err:
                raise HTTPException(400, f"bad query: {err}") from err
            if len(rows) > MAX_BULK:
                raise HTTPException(400, f"{len(rows)} albums: narrow the query (at most {MAX_BULK} at once)")
            albums = {r["id"]: lib.get_album(r["id"]) for r in rows}
            changes, problems, skipped = {}, [], 0
            for album in albums.values():
                if "series" in assignments and album["kind"] != "series":
                    skipped += 1
                    continue
                change = edits.doc_changes(album, dict(assignments), problems)
                if change:
                    changes[album["id"]] = change
            if problems:
                raise HTTPException(400, "; ".join(problems[:5]))
            if not body.preview:
                apply_edits(lib, changes, f"Edit {len(changes)} album(s): {', '.join(sorted(a.split('=', 1)[0] for a in body.set))[:80]}")
            return {"matched": len(albums), "changed": len(changes), "skipped": skipped, "stored": not body.preview and bool(changes),
                    "changes": edits.describe_changes(albums, changes)[:400]}
        except (ValueError, KeyError) as err:
            raise HTTPException(400, str(err)) from err
        finally:
            lib.close()

    @router.get("/api/albums/{album_id}/cover", dependencies=guarded, summary="The album's cover image")
    def cover(album_id: int, width: Optional[int] = Query(None, ge=60, le=800), lib: Library = Depends(library)):
        found = lib.get_album(album_id)
        if found is None:
            raise HTTPException(404, f"no album {album_id}")
        kept = found.get("cover_file")
        target = (settings.cover_path / kept) if kept else None
        # the stored name is relative to cover.dir; never serve anything that resolves outside of it
        if target is None or not target.is_file() or settings.cover_path.resolve() not in target.resolve().parents:
            raise HTTPException(404, "this album has no saved cover (`bdnex import --fetch` downloads it)")
        return FileResponse(thumbs.get(settings, target, width), headers={"Cache-Control": "private, max-age=3600" if width else "private, max-age=600"})

    @router.get("/api/categories", dependencies=guarded, summary="The categories in use (Manga, Comics, BD...), each with its number of albums")
    def categories(lib: Library = Depends(library)):
        return {"categories": lib.category_counts()}

    @router.get("/api/candidates", dependencies=guarded,
             summary="The albums each file could be, with where each score comes from (`bdnex candidates`)")
    def candidates(q: str = Query("", description="`bdnex ls --files` terms (files without album are included)"),
                   low: bool = Query(False, description="only the files whose match is in doubt"),
                   per_file: int = Query(5, ge=1, le=10, description="candidates per file"),
                   limit: int = Query(10, ge=1, le=50, description="files in this window"), offset: int = Query(0, ge=0),
                   cover: bool = Query(False, description="also compare covers (a request for each candidate whose cover is "
                                                          "not saved: keep `limit` small)"),
                   lib: Library = Depends(library)):
        from bdnex.importer import candidates, covers

        if cover and limit * per_file > 25:  # a GET that sends requests to the site: a few at a time
            raise HTTPException(400, "with `cover`, `limit` x `per_file` is at most 25 (each candidate whose cover is not "
                                     "saved is a request to the site)")
        try:
            items = candidates.build_report(settings, lib, terms(q), low=low, limit=per_file,
                                                cover=cover and covers.opencv_installed(), first=offset, files=limit)
        except candidates.NotReady as err:
            raise HTTPException(409, str(err)) from err
        except QueryError as err:
            raise HTTPException(400, f"bad query: {err}") from err
        return {"offset": offset, "limit": limit, "cover_compared": cover and covers.opencv_installed(), "items": items}

    @router.post("/api/marks", dependencies=guarded,
              summary="**Change (unless a preview):** put or remove your own marks on the files (or albums) a query finds, as `bdnex mark`")
    def marks(body: MarksChange, request: Request):
        from bdnex.ui import mark_cmd

        if not body.q.strip():
            raise HTTPException(400, "give a query: this changes every file it finds")
        if not body.set and not body.remove:
            raise HTTPException(400, "nothing to do: give `set` and/or `remove`")
        if not body.preview:
            can_change(request)
            if jobs.busy():
                raise HTTPException(409, "a task is running: wait for it to finish, or cancel it")
        puts = [(name.strip().lower(), str(value)) for name, value in body.set.items()]
        removes = [name.strip().lower() for name in body.remove]
        kind = "album" if body.albums else "file"
        with Library.for_settings(settings, readonly=body.preview) as lib:
            try:
                rows = lib.query(terms(body.q), files=not body.albums)
                ids = [r["id"] if body.albums else r["file_id"] for r in rows if (r["id"] if body.albums else r["file_id"])]
                if not body.preview:
                    mark_cmd.apply_marks(lib, kind, ids, puts, removes)
            except (QueryError, ValueError) as err:
                raise HTTPException(400, str(err)) from err
        request.state.detail = {"q": body.q, "kind": kind, "set": dict(puts), "remove": removes, "matched": len(ids)}
        return {"matched": len(ids), "changed": 0 if body.preview else len(ids), "kind": kind}

    return router
