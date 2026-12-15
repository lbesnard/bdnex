"""Choose the album of a file on the page: search the album list, a page address, a whole series by volume, Comic Vine.

The same pieces the review screen uses (``library/review_batch``: ``link_now``, ``link_info``, ``propose_for_series_address``;
``importer/album_search``; ``importer/comicvine``), as two steps so nothing is written before you have seen the pairing:

* **plan** (``POST /api/browse/link/plan``): what the address or the picked album stands for, and which album each file would get. It may read
  a series page (fetched once, stored) or ask Comic Vine, so it is a change like any that reaches the site.
* **apply** (``POST /api/browse/link/apply``): link the files you kept. The links are written at once from what the plan knows; the pages of the
  albums are read afterwards by an ``import --fetch`` task.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

from fastapi import Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from bdnex.importer import bdtheque, comicvine
from bdnex.library import Library, journal, review_batch as batch
from fastapi import APIRouter
from bdnex.api.context import Context

MAX_FILES = 500
_lock = threading.Lock()
_index: dict[str, Any] = {"key": None, "list": None}


class Plan(BaseModel):
    file_ids: list[int] = Field(min_length=1, max_length=MAX_FILES)
    text: str = Field(min_length=1, max_length=2000)  # an album number or address, a series page address, a Comic Vine address, a bdtheque address
    as_series: bool = False                           # `text` is an album of Bédéthèque: link the files to ITS series, by volume


class Link(BaseModel):
    file_id: int
    target: str  # bedetheque: the album's address; comicvine: the issue id; bdtheque: the series page address


class Apply(BaseModel):
    source: str  # bedetheque | comicvine | bdtheque
    links: list[Link] = Field(min_length=1, max_length=MAX_FILES)
    fetch: bool = True  # read the pages of the new links afterwards (a task)


SIGNATURE_EVERY = 5.0  # seconds between looks at whether the stored sitemaps changed (a reading of a few rows)


def album_list(settings):
    """The album list, loaded once (a few seconds, 370,000 albums) and searched from memory. Not kept with its library connection. Built again when the
    stored sitemaps change (`bdnex init`, an import that fetched them again): it used to be kept for good, so the search missed the new albums and the old
    list stayed in memory beside the new one."""
    from bdnex.importer.album_search import AlbumList
    from bdnex.importer.registry import create_source, offline_settings

    key = str(settings.library_path)
    with _lock:
        now = time.monotonic()
        if _index["key"] == key and _index["list"] is not None and now - _index.get("checked", 0.0) < SIGNATURE_EVERY:
            return _index["list"]
        with Library.for_settings(settings, readonly=True) as lib:
            source = create_source(settings.source, lib, offline_settings(settings))
            if not source.is_ready() or not hasattr(source, "catalogue"):
                raise HTTPException(409, "The album list is not downloaded yet: run `bdnex init` first.")
            signature = source._sitemap_signature() if hasattr(source, "_sitemap_signature") else ""
            if _index["key"] == key and _index["list"] is not None and _index.get("signature") == signature:
                _index["checked"] = now  # the same sitemaps: the list in memory is still the album list
                return _index["list"]
            _index.update(key=None, list=None)  # (let go of the old list first: the new one must not be built beside it)
            found = AlbumList(source)
            found.load_series()  # (before the library closes)
        found.source = None  # (the library is closed: nothing may use the source again)
        _index.update(key=key, list=found, signature=signature, checked=now)
        return found


def warm(settings) -> None:
    """At server start, in a thread of its own: build the album list (what the album search uses) and the index of the likely albums (what
    "Match with an album…" lists first). Each takes seconds of Python on a big list and the first request used to pay for it (and the two, started
    together, slowed each other down); now they are ready by the time you open the dialog, even straight after a restart. One after the other, so
    they do not compete; a request that comes while one is being built waits for it instead of building a second copy. Never raises; nothing when
    there is no library or no album list yet."""
    def work() -> None:
        try:
            if not settings.library_path.exists():
                return
            album_list(settings)
            from bdnex.importer.registry import create_source, offline_settings

            with Library.for_settings(settings, readonly=True) as lib:
                source = create_source(settings.source, lib, offline_settings(settings))
                if source.is_ready() and hasattr(source, "warm"):
                    source.warm()
        except Exception as err:  # (the album list not downloaded yet, a library that cannot be read: the first request says so)
            logging.getLogger(__name__).info("the album list was not warmed up: %s", err)

    threading.Thread(target=work, name="bdnex-warm-albums", daemon=True).start()


def label_of(candidate) -> str:
    from bdnex.importer.bedetheque import parser
    from bdnex.describe import label

    info = parser.partial_album_info(candidate)
    return label({"series": info.series.name if info.series else None, "volume": info.volume, "alternate_number": info.alternate_number,
                  "title": info.title})


def hit_json(candidate, score: float = 0.0, kind: str = "album") -> dict[str, Any]:
    # a series is named by its index entry (`name` is its readable title); its address is a series page, which is not an album's to be read as one
    label = candidate.name if kind == "series" else label_of(candidate)
    return {"id": candidate.url, "label": label, "url": candidate.url, "volume": candidate.volume, "score": round(score), "type": kind}


def source_of(settings, lib):
    from bdnex.importer.registry import create_source, offline_settings

    return create_source(settings.source, lib, offline_settings(settings))


def files_of(lib: Library, ids: list[int]) -> list[dict[str, Any]]:
    found = []
    for file_id in dict.fromkeys(ids):
        file = lib.file_by_id(file_id)
        if file is None:
            raise HTTPException(404, f"no file {file_id}")
        found.append({"file_id": file_id, "path": file["path"], "name": file["path"].rsplit("/", 1)[-1]})
    return found


def row_of(file: dict[str, Any]) -> batch.Row:
    return batch.Row(file["path"], "", None, None, None, None, None, "ok", [], file["file_id"])


def router(ctx: Context) -> APIRouter:
    router = APIRouter()
    settings, guarded, library, can_change, jobs, allow_changes = ctx.settings, ctx.guarded, ctx.library, ctx.can_change, ctx.jobs, ctx.allow_changes

    @router.get("/api/albumlist/search", dependencies=guarded,
             summary="Search the album list (offline, every word must be in the name; a typo or missing letters fall back to a fuzzy match), as the screen's `o`; `series` and `albums` are its two tick boxes")
    def albums_search(q: str = Query(..., min_length=1, max_length=200), limit: int = Query(20, ge=1, le=100),
                      series: bool = Query(False, description="also search the series (their address is a series page: the files get their volumes)"),
                      albums: bool = Query(True, description="search the albums (with `series=true` and `albums=false`: the series only)")):
        listing = album_list(settings)
        found_albums, total = listing.search(q, limit) if albums else ([], 0)
        found_series, more = listing.search_series(q, limit) if series else ([], 0)
        # each kind is searched on its own, so a name with many series cannot push every album out of the best `limit` (as the screen does)
        merged = sorted([(c, s, "series") for c, s in found_series] + [(c, s, "album") for c, s in found_albums], key=lambda hit: -hit[1])[:limit]
        items = [hit_json(c, s, kind) for c, s, kind in merged]
        with Library.for_settings(settings, readonly=True) as lib:
            for item, (candidate, _, kind) in zip(items, merged):
                author, year = batch.known_about(lib, "bedetheque", candidate.source_id, series=kind == "series")
                item["about"] = ", ".join(part for part in (author, year) if part)  # (empty until its page was read once)
        return {"count": total + more, "items": items}

    @router.get("/api/browse/candidates", dependencies=guarded,
             summary="The albums one file could be, best first, with where each score comes from (the screen's `t`; what `bdnex candidates` lists)")
    def browse_candidates(file_id: int, limit: int = Query(8, ge=1, le=10), lib: Library = Depends(library)):
        from bdnex.importer import candidates

        file = lib.file_by_id(file_id)
        if file is None:
            raise HTTPException(404, f"no file {file_id}")
        try:
            items = list(candidates.iter_report(settings, lib, [f"fileid:{file_id}"], limit=limit))
        except candidates.NotReady as err:
            raise HTTPException(409, str(err)) from err
        return {"items": items[0]["candidates"] if items else []}

    @router.get("/api/comicvine/volumes", dependencies=guarded,
             summary="Search Comic Vine for a volume (a series) by name: one request (cached); needs `comicvine.api_key`")
    def comicvine_volumes(q: str = Query(..., min_length=1, max_length=200)):
        try:
            hits = comicvine.search_volumes(settings, q)
        except comicvine.ComicvineError as err:
            raise HTTPException(409, str(err)) from err
        return {"items": [{"id": h.url, "label": h.name, "year": h.year, "publisher": h.publisher, "issues": h.issues, "url": h.url} for h in hits]}

    @router.post("/api/browse/link/plan", dependencies=guarded,
              summary="**Reaches the site:** what an address, an album or a Comic Vine volume stands for, and the album each file would get (nothing is linked yet)")
    def link_plan(body: Plan, request: Request):
        can_change(request)  # reading a series page fetches and stores it; Comic Vine counts against its hourly limit
        text = body.text.strip()
        with Library.for_settings(settings) as lib:
            files = files_of(lib, body.file_ids)
            paths = [f["path"] for f in files]
            try:
                if comicvine.is_address(text):
                    result = plan_comicvine(settings, files, paths, text)
                elif bdtheque.is_address(text):
                    result = plan_bdtheque(settings, files, text)
                else:
                    result = plan_bedetheque(settings, lib, files, paths, text, body.as_series)
            except HTTPException:
                raise
            except batch.NoVolumeFound as err:  # (the page has no album to pick from: with some, the plan offers them)
                raise HTTPException(409, str(err) + by_hand(err, files)) from err
            except (comicvine.ComicvineError, ValueError) as err:
                raise HTTPException(409, str(err)) from err
        request.state.detail = {"files": len(files), "plan": result["source"], "text": text[:120]}
        return result

    @router.post("/api/browse/link/apply", dependencies=guarded,
              summary="**Change:** link the files to the albums of a plan (written at once; the pages are read by a task)")
    def link_apply(body: Apply, request: Request):
        can_change(request)
        if body.source not in ("bedetheque", "bdtheque", "comicvine"):
            raise HTTPException(400, "`source` is bedetheque, bdtheque or comicvine")
        if jobs.busy() or jobs.queued():
            # a task is running: the links wait their turn behind it (and the ones queued before), and are written when it is over
            job = jobs.submit(f"Link {len(body.links)} file(s) to their albums", lambda log: apply_links(body))
            request.state.detail = {"queued": True, "job": job.id, "source": body.source}
            return {"linked": 0, "messages": [], "job": None, "queued": job.id}
        result = apply_links(body)
        request.state.detail = {"linked": result["linked"], "source": body.source, "job": result["job"]}
        return result

    def apply_links(body: Apply) -> dict[str, Any]:
        messages: list[str] = []
        linked: list[str] = []
        covers: list[tuple[int, Any]] = []
        with Library.for_settings(settings) as lib, journal.record(lib, f"Link {len(body.links)} file(s) to their albums"):  # one step for undo and redo
            files = {f["file_id"]: f for f in files_of(lib, [link.file_id for link in body.links])}
            source = source_of(settings, lib)
            for link in body.links:
                file = files[link.file_id]
                row = row_of(file)
                try:
                    if body.source == "bedetheque":
                        candidate = source.candidate_for(link.target)
                        if candidate is None:
                            raise ValueError(f"{link.target!r} is not an album of the list")
                        batch.link_now(lib, row, candidate)
                    elif body.source == "bdtheque":
                        info = batch.read_bdtheque(settings, link.target, file["path"])
                        batch.link_info(lib, row, info)
                    elif body.source == "comicvine":
                        info = comicvine.read_issue(settings, f"4000-{int(link.target)}")
                        batch.link_info(lib, row, info)
                        covers.append((row.album_id, info))
                    else:
                        raise HTTPException(400, "`source` is bedetheque, bdtheque or comicvine")
                except HTTPException:
                    raise
                except (comicvine.ComicvineError, ValueError, KeyError, OSError) as err:
                    messages.append(f"{file['name']}: {err}")
                    continue
                linked.append(file["path"])
                messages.append(f"{file['name']}: {row.message}")
            for album_id, info in covers:  # a plain request to Comic Vine's picture (no API limit): a help, never a reason to fail
                kept = comicvine.fetch_cover(settings, info)
                if kept and album_id is not None:
                    lib.set_cover_file(album_id, kept)
        job = None
        if body.fetch and body.source == "bedetheque" and linked:  # the albums are matched, not complete: their pages are read in the background
            from bdnex.api.jobs import Busy, JobError

            try:
                job = jobs.start("import", {"preview": False, "paths": linked, "steps": ["fetch"], "files": "database_only", "interactive": False},
                                 allow_changes=allow_changes, queue=True).id  # after whatever runs, and after the earlier pages to read
            except (JobError, Busy) as err:
                messages.append(f"the pages were not requested ({err}): `bdnex import --fetch` does it")
        return {"linked": len(linked), "messages": messages, "job": job}

    return router


# ---------------------------------------------------------------------------------------------------- the plans
def target(album_id: str, label: str, detail: str = "", warn: bool = False) -> dict[str, Any]:
    return {"id": album_id, "label": label, "detail": detail, "warn": warn}


def by_hand(err, files) -> str:
    """The other way out when a series page does not fit: albums written by hand."""
    if not err.none_matched or len(files) < 2:
        return ""
    return (f" To keep them as the series “{err.name}” without the page: Edit the {len(files)} ticked… → Kind: Series, the series name, and each file's volume "
            "(read from its name, change it if wrong): one album of your own per file.")


def held_note(lib, candidate, paths: list[str]) -> str:
    """A file linked to an album that already has a main file becomes its spare version (``move`` puts it in the spare versions folder): said before it
    is linked, with the file that holds the album. Nothing when the album is new to the library or only holds the files being linked."""
    import os

    album_id = lib.find_album("bedetheque", candidate.source_id)
    if album_id is None:
        return ""
    mine = {os.path.abspath(p) for p in paths}
    held = [f for f in lib.files_for_album(album_id) if os.path.abspath(f["path"]) not in mine and not f["spare"]]
    if not held:
        return ""
    more = f" and {len(held) - 1} more" if len(held) > 1 else ""
    return f"⚠ this album already has {os.path.basename(held[0]['path'])}{more}: a file linked to it becomes its spare version (it goes to the spare versions folder)"


def plan_bedetheque(settings, lib, files, paths, text: str, as_series: bool) -> dict[str, Any]:
    source = source_of(settings, lib)
    if source.is_series_address(text):  # the page of a series: each file gets the album with its volume number
        page = batch.read_series_address(settings, text)
        try:
            found = batch.propose_for_series_address(source, text, paths, found=page)
        except batch.NoVolumeFound as err:
            if err.proposal is None or not err.proposal.albums:
                raise
            # no number fits (a second cycle numbered from 1 again, files numbered through the cycles...): the person can still say which is which
            found = err.proposal
            found.warning = f"{err} Nothing is matched by number: pick the album of each file yourself below." + by_hand(err, files)
        return series_plan(files, found, lib)
    candidate = source.candidate_for(text)
    if candidate is None:
        raise ValueError(f"{text!r} is not an album of Bédéthèque: give the address of its page (…-123456.html), its number, "
                         "or the address of a series page (…/serie-N-BD-….html)")
    if as_series:
        found = batch.propose_for_series(source, candidate, paths)
        if found is None:
            raise ValueError("That album is not in a series, or no file name has a volume number (T03, Tome 3...): "
                             "link one file to one album instead.")
        return series_plan(files, found, lib)
    if len(files) != 1:
        raise ValueError("An album is one file's: tick one file, or use the series of the album (to link several by volume).")
    note = held_note(lib, candidate, paths)
    return {"source": "bedetheque", "title": label_of(candidate), "choices": [],
            "rows": [{"file_id": files[0]["file_id"], "name": files[0]["name"], "target": target(candidate.url, label_of(candidate), note, bool(note))}]}


def series_plan(files, found, lib=None) -> dict[str, Any]:
    paths = [f["path"] for f in files]

    def one(f):
        album = found.mapping[f["path"]]
        detail = f"volume {album.volume}" if album.volume is not None else ""
        note = held_note(lib, album, paths) if lib is not None else ""
        return target(album.url, label_of(album), (detail + ("  " if detail and note else "") + note), bool(note))

    rows = [{"file_id": f["file_id"], "name": f["name"], "target": one(f) if f["path"] in found.mapping else None} for f in files]
    left = sum(1 for r in rows if r["target"] is None)
    choices = [{"id": a.url, "label": label_of(a)} for a in found.albums]  # a file can be given any album of the page by hand
    note = found.warning or f"{len(rows) - left} of {len(rows)} file(s) find their volume" + (f" ({left} left as they are)" if left else "")
    return {"source": "bedetheque", "title": found.name, "choices": choices, "rows": rows, "note": note}


def plan_bdtheque(settings, files, text: str) -> dict[str, Any]:
    if len(files) != 1:
        raise ValueError("A bdtheque.com page is one album: tick one file.")
    canonical = bdtheque.canonical(text) or text
    info = batch.read_bdtheque(settings, canonical, files[0]["path"])  # the page is fetched once and stored
    return {"source": "bdtheque", "title": info.title, "choices": [],
            "rows": [{"file_id": files[0]["file_id"], "name": files[0]["name"], "target": target(canonical, f"{info.series.name + ' - ' if info.series else ''}{info.title}")}]}


def plan_comicvine(settings, files, paths, text: str) -> dict[str, Any]:
    kind = comicvine.parse(text)[0]
    if kind == "issue":
        if len(files) != 1:
            raise ValueError("A Comic Vine issue is one album: tick one file, or give the address of the volume (…/4050-NNNN/) to link several.")
        info = comicvine.read_issue(settings, text)
        return {"source": "comicvine", "title": info.title, "choices": [],
                "rows": [{"file_id": files[0]["file_id"], "name": files[0]["name"],
                          "target": target(str(comicvine.parse(text)[1]), f"{info.series.name + ' - ' if info.series else ''}{info.title}")}]}
    answer = comicvine.read_volume(settings, text, paths)  # ONE request: the volume with the list of its issues
    issues = sorted((e for e in answer.volume.issues if getattr(e, "id", None)),
                    key=lambda e: (not str(e.number or "").isdigit(), int(e.number) if str(e.number or "").isdigit() else 0))
    name = lambda e: f"{e.name or 'issue'} (#{e.number})"  # noqa: E731
    rows = [{"file_id": f["file_id"], "name": f["name"],
             "target": target(str(answer.matches[f["path"]].id), name(answer.matches[f["path"]])) if f["path"] in answer.matches else None} for f in files]
    kept = sum(1 for r in rows if r["target"])
    if not issues:
        raise ValueError(f"{answer.name}: Comic Vine lists no issue for this volume.")
    return {"source": "comicvine", "title": f"{answer.name} (Comic Vine)", "rows": rows, "choices": [target(str(e.id), name(e)) for e in issues],
            "note": f"{kept} of {len(rows)} file(s) find their issue. Linking reads {kept} issue page(s): {kept} of Comic Vine's 200 requests an hour (one was used to read the volume)."}
