"""Changing people on the web page: another name for one, or two spellings made one person.

The credits move in the library at once, and what each was called is remembered (``person_aliases``), so the next import does not make the old spelling
again. The comic files keep their old tags until you write them (Tasks page). Each change is one step Undo takes back."""

from __future__ import annotations

from fastapi import Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from bdnex.library import Library, authors, journal
from fastapi import APIRouter
from bdnex.api.context import MAX_LIMIT, Context

MAX_PEOPLE = 200  # people merged in one go


class Rename(BaseModel):
    id: int
    name: str = Field(min_length=1, max_length=300)


class Merge(BaseModel):
    keep_id: int
    ids: list[int] = Field(max_length=MAX_PEOPLE)  # (an empty list is refused by the handler, after the guard: every writing route answers 403 first)


class Split(BaseModel):
    id: int
    names: list[str] = Field(max_length=20)  # (fewer than two is refused by the library: a 400 after the guard)


def router(ctx: Context) -> APIRouter:
    router = APIRouter()
    settings, guarded, can_change, jobs, library = ctx.settings, ctx.guarded, ctx.can_change, ctx.jobs, ctx.library

    def work(request: Request, label, change):
        """Do ``change(library)`` as one undoable step. While a task runs it waits its turn behind it (``{"queued": job}``), like linking and confirming."""
        can_change(request)

        def do():
            with Library.for_settings(settings) as lib:
                try:
                    with journal.record(lib, label):
                        return change(lib)
                except LookupError as err:
                    raise HTTPException(404, str(err)) from err
                except ValueError as err:
                    raise HTTPException(400, str(err)) from err

        if jobs.busy() or jobs.queued():
            job = jobs.submit(label, lambda log: {"result": do()})
            request.state.detail = {"queued": True, "job": job.id}
            return {"queued": job.id}
        return do()

    @router.get("/api/people/{person_id}/author", dependencies=guarded,
             summary="One author: what you have of them by role and, once their page on the site was read (task `author-read`), each series of their bibliography with what you have of it")
    def people_author(person_id: int, lib: Library = Depends(library)):
        found = authors.overview(lib, person_id)
        if found is None:
            raise HTTPException(404, f"no person {person_id}")
        return found

    @router.get("/api/people/{person_id}/author/series/{site_id}", dependencies=guarded,
             summary="The volumes of one series of an author's bibliography, from the series page when it was read (task `author-read` with `series`): `volumes` is null until then")
    def people_author_series(person_id: int, site_id: int, lib: Library = Depends(library)):
        found = authors.overview(lib, person_id)
        listed = {s["id"]: s for s in ((found or {}).get("series") or [])}
        if site_id not in listed:
            raise HTTPException(404, f"series {site_id} is not on this author's page")
        return {"id": site_id, "name": listed[site_id]["name"], "url": listed[site_id]["url"], "volumes": authors.series_volumes(lib, listed[site_id]["url"])}

    @router.post("/api/people/rename", dependencies=guarded,
              summary="**Change:** another name for a person (the old one is remembered; a name already taken makes the two one person)")
    def people_rename(body: Rename, request: Request):
        def change(lib):
            old = lib.conn.execute("SELECT name FROM people WHERE id = ?", (body.id,)).fetchone()
            done = lib.rename_person(body.id, body.name)
            request.state.detail = {"id": body.id, "from": old["name"] if old else None, "to": done["name"], "merged": done["merged"]}
            return done

        return work(request, f"Rename a person to “{' '.join(body.name.split())[:60]}”", change)

    @router.post("/api/people/merge", dependencies=guarded,
              summary="**Change:** make several people one (`ids` become `keep_id`: their credits, and their names as other spellings)")
    def people_merge(body: Merge, request: Request):
        def change(lib):
            if not set(body.ids) - {body.keep_id}:
                raise ValueError("choose at least one other person to merge into him")
            done = lib.merge_people(body.keep_id, body.ids)
            request.state.detail = {"keep_id": body.keep_id, "ids": body.ids, **done}
            return done

        return work(request, f"Merge {len(set(body.ids) - {body.keep_id})} people", change)

    @router.post("/api/people/split", dependencies=guarded,
              summary="**Change:** one person who is really several (`Moebius, Giraud`) becomes those people (`names`): his credits go to each, his name is remembered as standing for all of them")
    def people_split(body: Split, request: Request):
        def change(lib):
            old = lib.conn.execute("SELECT name FROM people WHERE id = ?", (body.id,)).fetchone()
            done = lib.split_person(body.id, body.names)
            request.state.detail = {"id": body.id, "from": old["name"] if old else None, "to": [p["name"] for p in done["people"]], "credits": done["credits"]}
            return done

        return work(request, f"Split a person into {len(body.names)}", change)

    @router.get("/api/people/joined", dependencies=guarded,
             summary="For names typed in a form: which look like two people written with a comma (`Moebius, Giraud`: not anyone's, each part is) and who they would be")
    def people_joined(name: list[str] = Query([], description="a typed name, repeat for several", max_length=200), lib: Library = Depends(library)):
        found = {}
        for one in name[:200]:
            parts = lib.looks_joined(one)
            if parts:
                found[one] = parts
        return {"joined": found}

    @router.get("/api/people", dependencies=guarded, summary="Authors: each credited name once, with the albums they have by role")
    def people(q: str = Query("", description="part of a name"), limit: int = Query(100, ge=1, le=MAX_LIMIT),
               offset: int = Query(0, ge=0), lib: Library = Depends(library)):
        return {**lib.people_summary(q, limit, offset), "offset": offset, "limit": limit}

    return router
