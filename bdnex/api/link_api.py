"""Choose the album of a file on the page: search the album list or another source, a page address, a whole series by volume.

What it does is in the library (``library/review_batch``: ``link_now``, ``link_info``, ``propose_for_series_address``;
``importer/album_search``; ``importer/registry`` for the other sources), as two steps so nothing is written before you have seen the pairing:

* **plan** (``POST /api/browse/link/plan``): what the address or the picked album stands for, and which album each file would get. It may read
  a series page (fetched once, stored) or ask another site, so it is a change like any that reaches the site.
* **apply** (``POST /api/browse/link/apply``): link the files you kept. The links are written at once from what the plan knows; the pages of the
  albums are read afterwards by an ``import --fetch`` task.
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
from typing import Any

from fastapi import Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from bdnex.importer import covers
from bdnex.importer.registry import address_source_for, address_sources, load_address_sources, load_cover_readers, title_of
from bdnex.importer.source import SourceError
from bdnex.library import AlbumInfo, Library, journal, review_batch as batch
from bdnex.library.recheck import store_saved_cover_score
from fastapi import APIRouter
from bdnex.api.context import Context

MAX_FILES = 500
MAIN = "bedetheque"  # the source the files are matched with: its search is the album list's
MAX_HITS = 50
ON_MAIN = re.compile(r"https?://(www\.|m\.)?bedetheque\.com/", re.I)
_lock = threading.Lock()
_index: dict[str, Any] = {"key": None, "list": None}


class Plan(BaseModel):
    file_ids: list[int] = Field(min_length=1, max_length=MAX_FILES)
    text: str = Field(min_length=1, max_length=2000)  # an album number or address, a series page address, a Comic Vine address, a bdtheque address
    as_series: bool = False                           # `text` is an album of Bédéthèque: link the files to ITS series, by volume


class Link(BaseModel):
    file_id: int
    target: str  # bedetheque: the album's address; any other source: the `id` its plan gave (Comic Vine: the issue; bdtheque: the series page address)


class Look(BaseModel):
    file_id: int
    service: str = Field(max_length=100)  # the `name` of one of the `covers` of /api/browse/sources
    with_name: bool = False  # the file's name is sent too


class Apply(BaseModel):
    source: str  # bedetheque, or the name of an address source: comicvine, bdtheque, a plugin's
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
        found.load_index()  # (now, not in the first search)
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
             summary="Search the album list (offline: words in any order or a whole file name; typos and missing articles forgiven); `series` and `albums` are its two tick boxes")
    def albums_search(q: str = Query(..., min_length=1, max_length=200), limit: int = Query(20, ge=1, le=100),
                      series: bool = Query(False, description="also search the series (their address is a series page: the files get their volumes)"),
                      albums: bool = Query(True, description="search the albums (with `series=true` and `albums=false`: the series only)")):
        listing = album_list(settings)
        found_albums, total = listing.search(q, limit) if albums else ([], 0)
        found_series, more = listing.search_series(q, limit) if series else ([], 0)
        # each kind is searched on its own, so a name with many series cannot push every album out of the best `limit`
        merged = sorted([(c, s, "series") for c, s in found_series] + [(c, s, "album") for c, s in found_albums], key=lambda hit: -hit[1])[:limit]
        items = [hit_json(c, s, kind) for c, s, kind in merged]
        with Library.for_settings(settings, readonly=True) as lib:
            for item, (candidate, _, kind) in zip(items, merged):
                author, year = batch.known_about(lib, "bedetheque", candidate.source_id, series=kind == "series")
                item["about"] = ", ".join(part for part in (author, year) if part)  # (empty until its page was read once)
        return {"count": total + more, "items": items}

    @router.get("/api/browse/candidates", dependencies=guarded,
             summary="The albums one file could be, best first, with where each score comes from (what `bdnex candidates` lists)")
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

    @router.get("/api/browse/sources", dependencies=guarded,
             summary="Where an album can come from: the sites an address is known of, and which of them can be searched; and who can look at a cover (`covers`)")
    def sources():
        found, problems = load_address_sources(settings)
        readers, unread = load_cover_readers(settings)
        main = {"name": MAIN, "title": "Bédéthèque", "search": True, "help": "Offline, over every series and album of Bédéthèque: words in any order, a typo is forgiven.", "missing": ""}
        return {"items": [main, *({"name": s.name, "title": title_of(s), "search": hasattr(s, "search"), "help": getattr(s, "search_help", ""),
                                   "missing": s.missing() if hasattr(s, "missing") else ""} for s in found.values())], "problems": problems + [p for p in unread if p not in problems],
                "covers": [{"name": r.name, "title": title_of(r), "sends": r.sends, "help": getattr(r, "help", ""), "missing": r.missing() if hasattr(r, "missing") else ""}
                           for r in readers.values()]}

    @router.get("/api/browse/sources/search", dependencies=guarded,
             summary="**Reaches the site:** search a source other than Bédéthèque by words (`/api/albumlist/search` is Bédéthèque's, offline)")
    def source_search(source: str = Query(..., max_length=100), q: str = Query(..., min_length=1, max_length=200)):
        asked = address_sources(settings).get(source)
        if asked is None or not hasattr(asked, "search"):
            raise HTTPException(404, f"no source called {source!r} can be searched")
        try:
            hits = [hit for hit in asked.search(q.strip()) if asked.claims(hit.address)][:MAX_HITS]  # (one it would not know again could not be linked)
        except Exception as err:  # (a plugin's own error, whatever it is, is said and not a crash of the page)
            logging.getLogger(__name__).warning("the search of %s failed: %s", source, err)
            raise HTTPException(409, str(err) if isinstance(err, SourceError) else f"{title_of(asked)}: {err or type(err).__name__}") from err
        return {"items": [{"id": h.address, "label": h.label, "url": h.address, "about": h.detail, "type": "series" if h.series else "album"} for h in hits]}

    @router.post("/api/browse/cover/read", dependencies=guarded,
              summary="**Sends the cover** of one file to the service that is named (nothing leaves with `ocr`): what it read or found. Nothing is linked or written")
    def cover_read(body: Look, request: Request):
        can_change(request)  # it may cost money, and the picture leaves
        reader = load_cover_readers(settings)[0].get(body.service)
        if reader is None:
            raise HTTPException(404, f"nothing called {body.service!r} can look at a cover")
        missing = reader.missing() if hasattr(reader, "missing") else ""
        if missing:
            raise HTTPException(409, f"{title_of(reader)}: {missing}.")
        with Library.for_settings(settings, readonly=True) as lib:
            file, = files_of(lib, [body.file_id])
            kind = lib.file_by_id(body.file_id)["format"]
        page = covers.front_cover(file["path"], kind) if os.path.exists(file["path"]) else None
        if not page:
            raise HTTPException(409, "No first page could be read from this file.")
        try:
            found = reader.look(page, file["name"] if body.with_name and reader.sends else "")
        except Exception as err:  # (a plugin's own error, whatever it is)
            logging.getLogger(__name__).warning("%s could not look at a cover: %s", body.service, err)
            raise HTTPException(409, str(err) if isinstance(err, SourceError) else f"{title_of(reader)}: {err or type(err).__name__}") from err
        known = [hit for hit in found.hits if ON_MAIN.match(hit.address) or address_source_for(settings, hit.address)][:MAX_HITS]
        request.state.detail = {"service": body.service, "cost": round(found.cost, 5)}
        return {"words": found.words, "cost": found.cost, "note": found.note, "fields": {key: {"value": f.value, "printed": f.printed, "agrees": f.agrees, "source": f.source} for key, f in found.fields.items()},
                "items": [{"id": h.address, "label": h.label, "url": h.address, "about": h.detail, "type": "series" if h.series else "album"} for h in known],
                "left_out": len(found.hits) - len(known)}  # (pages of a site no source reads)

    @router.post("/api/browse/link/plan", dependencies=guarded,
              summary="**Reaches the site:** what an address, an album or a Comic Vine volume stands for, and the album each file would get (nothing is linked yet)")
    def link_plan(body: Plan, request: Request):
        can_change(request)  # reading a series page fetches and stores it; Comic Vine counts against its hourly limit
        text = body.text.strip()
        with Library.for_settings(settings) as lib:
            files = files_of(lib, body.file_ids)
            paths = [f["path"] for f in files]
            try:
                by_address = address_source_for(settings, text)
                if by_address:
                    result = plan_by_address(by_address, files, paths, text)
                else:
                    result = plan_bedetheque(settings, lib, files, paths, text, body.as_series)
            except HTTPException:
                raise
            except batch.NoVolumeFound as err:  # (the page has no album to pick from: with some, the plan offers them)
                raise HTTPException(409, str(err) + by_hand(err, files)) from err
            except (SourceError, ValueError, OSError) as err:  # (OSError: a plugin's own request that failed)
                raise HTTPException(409, str(err)) from err
        request.state.detail = {"files": len(files), "plan": result["source"], "text": text[:120]}
        return result

    @router.post("/api/browse/link/apply", dependencies=guarded,
              summary="**Change:** link the files to the albums of a plan (written at once; the pages are read by a task)")
    def link_apply(body: Apply, request: Request):
        can_change(request)
        known = [MAIN, *address_sources(settings)]
        if body.source not in known:
            raise HTTPException(400, f"`source` is {', '.join(known[:-1])} or {known[-1]}")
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
        address_links: list[tuple[int, AlbumInfo, str]] = []
        with Library.for_settings(settings) as lib, journal.record(lib, f"Link {len(body.links)} file(s) to their albums"):  # one step for undo and redo
            files = {f["file_id"]: f for f in files_of(lib, [link.file_id for link in body.links])}
            source = source_of(settings, lib)
            by_address = address_sources(settings).get(body.source)
            for link in body.links:
                file = files[link.file_id]
                row = row_of(file)
                try:
                    if by_address is None:
                        candidate = source.candidate_for(link.target)
                        if candidate is None:
                            raise ValueError(f"{link.target!r} is not an album of the list")
                        batch.link_now(lib, row, candidate)
                    else:
                        info = by_address.album(link.target, file["path"])
                        batch.link_info(lib, row, info)
                        address_links.append((row.album_id, info, file["path"]))
                except HTTPException:
                    raise
                except (SourceError, ValueError, KeyError, OSError) as err:
                    messages.append(f"{file['name']}: {err}")
                    continue
                linked.append(file["path"])
                messages.append(f"{file['name']}: {row.message}")
            for album_id, info, path in address_links:
                if hasattr(by_address, "cover"):  # a picture, not the site's API: a help, never a reason to fail
                    kept = by_address.cover(info)
                    if kept and album_id is not None:
                        lib.set_cover_file(album_id, kept)
                store_saved_cover_score(lib, settings, path)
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
    if as_series or len(files) != 1:  # one album for several files can only mean its series
        found = batch.propose_for_series(source, candidate, paths)
        if found is None:
            if as_series:
                raise ValueError("That album is not in a series, or no file name has a volume number (T03, Tome 3...): "
                                 "link one file to one album instead.")
            raise ValueError(f"That is one album, and you ticked {len(files)} files. They could not be paired with the albums of its series "
                             "(it has none, or no file name has a volume number like T03). Search for the series instead, or tick one file to give it this album.")
        plan = series_plan(files, found, lib)
        if not as_series:
            plan["note"] = f"That is one album and you ticked {len(files)} files, so these are the albums of its series. {plan['note']}"
        return plan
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


def plan_by_address(source, files, paths, text: str) -> dict[str, Any]:
    """The plan of a source you give an address to (`importer/source.py:AddressSource`)."""
    found = source.propose(text, paths)

    def offer(o):
        return target(o.id, o.label)

    rows = [{"file_id": f["file_id"], "name": f["name"], "target": offer(found.rows[f["path"]]) if f["path"] in found.rows else None} for f in files]
    plan = {"source": source.name, "title": found.title, "choices": [offer(o) for o in found.choices], "rows": rows}
    if found.note:
        plan["note"] = found.note
    return plan
