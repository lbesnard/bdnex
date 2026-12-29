"""The library browser of the page: the folder tree, the filters and the files of a selection (read only).

``library/browse.py`` and ``library/folders.py`` as JSON. Deciding a
file (keep / unlink) is the existing ``POST /api/review/{id}/decide``.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from typing import Any, Optional

from fastapi import Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from bdnex import ratings
from bdnex.library import Library, browse, bulk, folders, journal, labels, manual
from bdnex.organizer import template as tpl
from fastapi import APIRouter
from bdnex.api import komga_api
from bdnex.api.context import MAX_LIMIT, Context

MAX_TICKED = 2000  # files one form may change (a bulk edit is checked first, then written in one go)
LONG = 200  # a filter group with more values than this (authors, series) lists its biggest ones; `q` narrows it


def node_json(node: folders.FolderNode, info: Optional[dict[str, dict]] = None) -> dict[str, Any]:
    """A folder with the counts of everything below it; past :data:`folders.MANY` children they come in groups by first letter. A folder to check by
    hand says why (``check``, with the series names and the destinations in ``info``) and whether you said it is fine."""
    out = {"name": node.name, "path": node.path, "group": node.group, "files": node.files, "total": node.total, "confirmed": node.below_checked,
           "issues": node.below_issues, "medium": node.below_medium, "status": node.status, "check": node.check, "fine": node.fine,
           "below_check": node.below_check,
           "children": [node_json(child, info) for child in node.shown_children()]}
    if node.check and info and node.path in info:
        out["series"], out["dests"] = info[node.path]["series"], info[node.path]["dests"]
    return out


class CheckCache:
    """The folders to check by hand (``folders.to_check``). It needs where ``bdnex move`` would put every file (two seconds for 17,000 files), so it is
    worked out in a thread of its own, once per state of the library file; the tree is answered at once with what is known and says ``checking`` until
    the new answer is in (the page asks again). The folders you marked fine are not part of it (they are read at each answer: marking one needs no new plan)."""

    MIN_GAP = 5.0   # seconds between the end of one recompute and the start of the next, at least
    WAIT_FACTOR = 4  # ... and this many times what the last one took: the server spends at most a fifth of its time on it, on any machine

    def __init__(self, clock=time.monotonic) -> None:
        self.lock = threading.Lock()
        self.clock = clock
        self.stamp: Optional[tuple] = None
        self.checks: dict[str, dict] = {}
        self.known = False
        self.version = 0  # grows with each answer: what was built from an older one is out of date
        self.running = False
        self.finished = -self.MIN_GAP  # (when the last one ended: the first one may start at once)
        self.took = 0.0  # seconds the last one took

    @staticmethod
    def stamp_of(settings) -> Optional[tuple]:
        stamps = []
        for suffix in ("", "-wal"):
            try:
                info = os.stat(f"{settings.library_path}{suffix}")
                stamps.append((info.st_mtime_ns, info.st_size))
            except OSError:
                if not suffix:
                    return None
                stamps.append(0)
        return (str(settings.library_path), *stamps)

    def work(self, settings, stamp) -> None:
        began = self.clock()
        try:
            with Library.for_settings(settings, readonly=True) as lib:
                found = folders.to_check(lib, PLAN.fresh(lib, settings)[0])  # (the same plan as the virtual library's)
            with self.lock:
                self.checks, self.stamp, self.known = found, stamp, True
                self.version += 1
        except Exception as err:  # (a template that cannot say, a library that cannot be read: no marker, the tree still shows)
            logging.getLogger(__name__).info("the folders to check could not be worked out: %s", err)
        finally:
            with self.lock:
                self.running = False
                self.finished = self.clock()
                self.took = self.finished - began

    def get(self, settings, wait: bool = False, refresh: bool = True) -> tuple[dict[str, dict], bool]:
        """``(the folders to check, whether that is up to date)``. ``wait``: work it out now instead of in the background (tests).

        The answer is out of date at every commit of the library, and an import commits all the time: working it out afresh each time (two
        seconds of CPU for 17,000 files, much more on a small machine) kept a server busy with nothing else. So a new answer waits until the last
        one ended ``MIN_GAP`` seconds ago and ``WAIT_FACTOR`` times as long as it took (a slow host is left alone longer), and is only worked out
        when someone asks for it (``refresh``): the front page's count (``refresh=False``) is content with the last answer, and asks for the
        first one only when there is none."""
        stamp = self.stamp_of(settings)
        with self.lock:
            if self.known and self.stamp == stamp:
                return self.checks, True
            too_soon = self.known and (not refresh or self.clock() - self.finished < max(self.MIN_GAP, self.WAIT_FACTOR * self.took)) and not wait
            start = not self.running and not too_soon
            if start:
                self.running = True
        if start:
            if wait:
                self.work(settings, stamp)
            else:
                threading.Thread(target=self.work, args=(settings, stamp), name="bdnex-to-check", daemon=True).start()
        with self.lock:
            return self.checks, bool(self.known and self.stamp == stamp)


CHECKS = CheckCache()


class StampCache:
    """The answer to a question about the library, kept until the library file changes (and, for a key that says so, until the folders to check do).

    The front page asks the same two questions (the folder tree and the overview) every couple of seconds while a task runs, and each one reads
    every file of the library: seconds of CPU on a big collection, with no change in between. The library file's own stamp (``CheckCache.stamp_of``:
    date and size of the file and its write-ahead log) tells when something was written. What is kept is only ever read, never changed."""

    SETTLED = 1_000_000_000  # nanoseconds: a write is only trusted to show in the stamp once the file has stood still this long

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.items: dict[Any, tuple] = {}

    def get(self, settings, key, compute):
        stamp = CheckCache.stamp_of(settings)  # read before the answer is worked out: a write during the work leaves a stamp that is already old
        if stamp is None:
            return compute()
        with self.lock:
            hit = self.items.get(key)
            if hit is not None and hit[0] == stamp:
                return hit[1]
        value = compute()
        newest = max((part[0] for part in stamp[1:] if part), default=0)
        if time.time_ns() - newest > self.SETTLED:  # a file dated a moment ago may be written again within the clock's step: not kept yet
            with self.lock:
                self.items[key] = (stamp, value)  # the keys are a handful, never a request's own words
        return value


ANSWERS = StampCache()

class PlanCache:
    """Where a move puts every file of the library: ``(planned, why not)``, seconds of CPU on a big collection, so it is kept.

    It is out of date as soon as the library file changes. Who can live with the last answer for a moment (the virtual library: ``stale_ok``)
    gets it at once and a new one is worked out in a thread; who can not waits for the new one. It is never patched for one album: where a
    file goes can depend on the others (two editions that share a name)."""

    MIN_GAP = CheckCache.MIN_GAP          # as for the folders to check: an import commits all the time, and the server has other things to do
    WAIT_FACTOR = CheckCache.WAIT_FACTOR

    def __init__(self, clock=time.monotonic) -> None:
        self.lock = threading.Lock()
        self.working = threading.Lock()  # one plan of the whole library at a time: a second asker waits for the same one
        self.clock = clock
        self.key: Any = None
        self.stamp: Optional[tuple] = None  # None: what is kept is already out of date
        self.value: Optional[tuple] = None
        self.running = False
        self.finished = -self.MIN_GAP
        self.took = 0.0

    @staticmethod
    def key_of(settings) -> str:
        return json.dumps([str(settings.library_path), settings.collection_path, settings.paths.model_dump(), settings.write.model_dump(),
                           settings.duplicates.model_dump()], sort_keys=True, default=str)

    def fresh(self, lib: Library, settings) -> tuple:
        key = self.key_of(settings)
        with self.working:
            stamp = CheckCache.stamp_of(settings)  # read before the work: a write during it leaves a stamp that is already old
            with self.lock:
                if self.value is not None and self.key == key and stamp is not None and self.stamp == stamp:
                    return self.value
            began = self.clock()
            refused: dict[int, str] = {}
            with lib.snapshot():  # a save during the seconds this takes is in the plan for all of its files or for none
                value = (browse.plan(lib, settings, refused=refused), refused)
            newest = max((part[0] for part in (stamp or ())[1:] if part), default=0)
            settled = stamp is not None and time.time_ns() - newest > StampCache.SETTLED
            with self.lock:
                self.key, self.value, self.stamp = key, value, stamp if settled else None
                self.finished = self.clock()
                self.took = self.finished - began
            return value

    def work(self, settings) -> None:
        try:
            with Library.for_settings(settings, readonly=True) as lib:
                self.fresh(lib, settings)
        except Exception as err:  # (the last answer stays; the next request tries again)
            logging.getLogger(__name__).info("the virtual library could not be worked out: %s", err)
        finally:
            with self.lock:
                self.running = False
                self.finished = self.clock()

    def due(self, stamp: Optional[tuple]) -> bool:
        """May a new plan start? The long wait (``WAIT_FACTOR``) is for a library that is being written all the time. One that has stood still for
        ``MIN_GAP`` was changed once (an edit, a task that ended) and somebody is looking at the old folders: it would be minutes of waiting for nothing."""
        since = self.clock() - self.finished
        if since >= max(self.MIN_GAP, self.WAIT_FACTOR * self.took):
            return True
        written = max((part[0] for part in (stamp or ())[1:] if part), default=0)
        return since >= self.MIN_GAP and stamp is not None and time.time_ns() - written > self.MIN_GAP * 1e9

    def get(self, lib: Library, settings) -> tuple[tuple, bool]:
        """``((planned, why not), whether that is up to date)``, without waiting when there is anything to show."""
        stamp = CheckCache.stamp_of(settings)
        start = False
        with self.lock:
            kept = self.value if self.key == self.key_of(settings) else None
            current = kept is not None and stamp is not None and self.stamp == stamp
            if kept is not None and not current and not self.running and self.due(stamp):
                self.running = start = True
        if kept is None:
            return self.fresh(lib, settings), True
        if start:
            threading.Thread(target=self.work, args=(settings,), name="bdnex-virtual", daemon=True).start()
        return kept, current


PLAN = PlanCache()


def tree(library: Library, strong: float, checks: Optional[dict[str, dict]] = None, ready: bool = True,
         planned: Optional[dict[int, str]] = None, ids: Optional[set[int]] = None) -> dict[str, Any]:
    """The folder tree, one function for every list that has one: the Library, the Imports page (``ids``: only the files of its window of time) and the
    virtual library (``planned``: every file in the folder a move would put it in; a file it can not place is in no folder, and there are no ``checks``,
    which are about the folders on the disk)."""
    levels = [(i, path if planned is None else planned[i], level) for i, path, level in browse.file_levels(library, strong)
              if (ids is None or i in ids) and (planned is None or i in planned)]
    root = folders.build(folders.progress(library, strong, levels))
    fine = folders.fine_folders(library)
    marked = {folder: {**entry, "fine": folder in fine} for folder, entry in (checks or {}).items()}
    count = folders.annotate(root, marked)
    return {**node_json(root, marked), "to_check": count, "checking": not ready}


def facet_groups(library: Library, strong: float, group: Optional[str] = None, q: str = "", scope: Optional[str] = None) -> list[dict[str, Any]]:
    found = browse.facets(library, strong, scope)
    needle = q.strip().casefold()
    out = []
    for name in browse.GROUPS:
        if (group and name != group) or (scope and name == "Added") or (name == "Read" and name not in found):
            continue
        values = found.get(name, [])
        if needle:
            values = [(v, n) for v, n in values if needle in v.casefold()]
        total = len(values)
        shown = values if (group or name in browse.NO_LETTERS or total <= LONG) else values[:LONG]
        out.append({"name": name, "total": total, "described": name in browse.NO_LETTERS,
                    "values": [{"value": v, "count": n, "hint": browse.DESCRIBED.get(v, "")} for v, n in shown]})
    return out


def parse_scope(scope: str, home: str = "") -> Optional[str]:
    """A window of ``Added`` ('last 7 days'), or ``None`` for no window (empty, or 'any time'): the files that came in it are the whole view."""
    if not scope or scope == "any time":
        return None
    if scope == "to check":
        return f"to check|{home}"  # (the holding folder's files: what waits for the user's check)
    if re.fullmatch(r"run:\d+(\.\d+)?:\d+(\.\d+)?", scope):
        return f"{scope}|{home}" if home else scope  # (one run of the watch: the Imports page's click on a run; what it put in the holding folder is part of it)
    if scope not in browse.ADDED_SQL:
        raise HTTPException(400, f"scope is one of: to check, {', '.join(browse.ADDED_SQL)}, any time")
    return f"{scope}|{home}" if home else scope  # (with the holding folder: what was put there came from the inbox too)


def parse_facets(raw: list[str], scope: Optional[str] = None) -> list[tuple[str, tuple[str, str]]]:
    selections = [("facet", ("Imported", scope))] if scope else []
    for item in raw:
        group, sep, value = item.partition(":")
        if not sep or group not in browse.GROUPS:
            raise HTTPException(400, f"a filter is `Group:value` with a group among {', '.join(browse.GROUPS)}")
        selections.append(("facet", (group, value)))
    return selections


def search_of(q: str) -> list[tuple[str, list[str]]]:
    """The selection a search text makes (nothing for an empty one); a quote left open is a 400."""
    from bdnex.library.query import split_terms  # (not the shell's split: `bout d'homme` has an apostrophe that is only a letter)

    try:
        terms = split_terms(q)
    except ValueError as err:
        raise HTTPException(400, f"bad query: {err}") from err
    return [("search", terms)] if terms else []


def view_ids(lib, settings, folder: list[str], facet: list[str], q: str, scope: str, virtual: bool = False) -> list[int]:
    """The ids of every file of a Library view (its folders, filters, search and window of time), however many: what a page that works on
    "the current view" (the Duplicates page) is limited to. A bad filter or query is a 400."""
    komga_api.read_states(settings, lib)  # (a `Read:` filter is answered from it)
    selections = [("planned" if virtual else "folder", value) for value in folder] + parse_facets(facet, parse_scope(scope, settings.import_.unsorted or "")) + search_of(q)
    try:
        return browse.rows_for_many(lib, settings, selections, PLAN.get(lib, settings)[0][0] if virtual else None, ids_only=True)
    except ValueError as err:
        raise HTTPException(400, str(err)) from err


def row_json(row) -> dict[str, Any]:
    return {"file_id": row.file_id, "path": row.path, "name": row.path.rsplit("/", 1)[-1], "folder": row.stored_folder, "album": row.album,
            "album_id": row.album_id, "album_url": row.album_url, "score": row.score, "cover": row.cover, "link": row.link,
            "level": browse.level_of(row.link, row.previous), "review": row.previous, "why": row.why, "facts": row.facts,
            "dest": row.dest, "dest_why": row.dest_why, "spare": row.spare, "corrupted": row.corrupted, "format": row.format, "edition": row.edition, "kind": row.album_kind, "volume": row.volume, "category": row.category, "fields": row.fields,
            "rating": row.rating, "votes": row.votes, "weighted": row.weighted}


def details_of(file: dict[str, Any], album: Optional[dict[str, Any]], cover_exists: bool = False) -> dict[str, Any]:
    """What the file says (its own tags, its pages, its size) and what the album says (the fields a wrong match shows in), for the pages
    that put the two side by side (Review, Library). ``file`` and ``album`` are library records."""
    from bdnex.describe import credit_list, credits_line

    embedded = file.get("embedded") or {}
    changed = max([v for v in ((album or {}).get("changed_at"), file.get("changed_at")) if v], default=None)  # (when the album or the file last changed, as the filters read it)
    owed = lambda sent: bool(album) and bool(changed) and (not sent or changed > sent)  # noqa: E731
    out: dict[str, Any] = {"file": {"corrupted": bool(file.get("corrupted")), "size": file.get("size"), "pages": file.get("page_count"),
                                    "says": {k: str(embedded[k])[:120] for k in ("Series", "Title", "Number", "Year", "Publisher", "Writer") if embedded.get(k)},
                                    "written": file.get("written_at"), "komga": file.get("komga_at"),
                                    "owed": {"tags": owed(file.get("written_at")), "komga": owed(file.get("komga_at"))}},
                           "album": None}
    if album:
        out["album"] = {"id": album.get("id"), "title": album.get("title"), "series": (album.get("series_record") or {}).get("name") or album.get("series"),
                        "volume": album.get("volume"), "year": album.get("year"), "publisher": album.get("publisher"), "language": album.get("language"),
                        "pages": album.get("pages"), "authors": credits_line(album), "credits": credit_list(album), "summary": (album.get("summary") or "")[:400], "url": album.get("url"),
                        "has_cover": cover_exists,
                        "rating": album.get("rating") or None, "votes": ratings.votes_of(album)}
    return out


def chosen_edition(settings, album: Optional[dict[str, Any]], options: list, edition: Any) -> dict[str, Any]:
    """The edition a file is said to be (``options``: its album's), and whether that edition's own cover is on disk: the one to put beside the file's."""
    from bdnex.library import editions

    chosen = editions.find(options, edition)
    return {"count": len(options), "chosen": editions.name(chosen) if chosen else None, "chosen_id": str(chosen["id"]) if chosen else None,
            "chosen_cover": bool(chosen and album and editions.cover_file(settings, album, chosen))}


class Files(BaseModel):
    file_ids: list[int] = Field(min_length=1, max_length=MAX_TICKED)


class BulkDecision(Files):
    action: str = "keep"                    # keep (confirm the match) | unlink


class VersionLabel(BaseModel):
    name: str


class FolderFine(BaseModel):
    folder: str
    fine: bool = True


class BulkChange(Files):
    values: dict[str, str] = {}            # only the fields that changed; an empty text clears a field
    kind: Optional[str] = None             # series | oneshot | None (as they are)
    volumes: dict[int, Optional[int]] = {}  # file id -> volume
    specials: dict[int, Optional[str]] = {}  # file id -> HS 1, INT...: a tome with no number
    restore: list[str] = []                # fields to put back to what the site says
    mark: Optional[bool] = None            # also confirm the files; left out: only when the form says which album they are (series, title, volume, kind)
    only_these: bool = False               # a file that shares its album with files outside the selection gets an album of its own first: only these change
    version: str = ""                      # make each file another version of its album with this name (Noir et blanc, Dossier…)


def _name_of(path: str) -> str:
    return path.rsplit("/", 1)[-1]


def form_fields(one_album: bool = False) -> list[tuple[str, str, str]]:
    """The fields the form offers for many files: what they share, and the few that differ file to file.
    For files of ONE album every field is there (title, ISBN, pages, the date too): a value on many albums would be a mistake, on one it is the edit.
    The same for ONE file that has no album yet (nothing online): its title is what makes the album that is written by hand."""
    if one_album:
        return [f for f in manual.FIELDS if f[0] != "volume"]  # (the number has a box of its own for each file)
    return [f for f in manual.FIELDS if f[0] in (*manual.SHARED, "category", "subseries", "cycle", "alternate_number")]


def targets_of(lib: Library, file_ids: list[int]) -> list[bulk.Target]:
    targets = []
    for file_id in dict.fromkeys(file_ids):
        file = lib.file_by_id(file_id)
        if file is None:
            raise HTTPException(404, f"no file {file_id}")
        targets.append(bulk.Target(lib._resolve(file["path"]), file.get("album_id"), file_id))
    return targets


def router(ctx: Context) -> APIRouter:
    router = APIRouter()
    settings, guarded, library, can_change, jobs = ctx.settings, ctx.guarded, ctx.library, ctx.can_change, ctx.jobs
    max_limit = MAX_LIMIT

    strong = browse.strong_of(settings)

    @router.get("/api/browse/tree", dependencies=guarded,
             summary="The folders of the collection, with what each needs (confirmed / doubtful / medium counts, green cyan orange red)")
    def browse_tree(virtual: bool = Query(False, description="the folders as they will be after `bdnex move`"),
                    scope: str = Query("", description="only the folders and counts of the files added in this window, as for `/api/browse/files`"),
                    lib: Library = Depends(library)):
        window = parse_scope(scope, settings.import_.unsorted or "")
        ids = set(browse.rows_for_many(lib, settings, parse_facets([], window), ids_only=True)) if window else None
        if virtual:
            (planned, _), current = PLAN.get(lib, settings)
            return {**tree(lib, strong, planned=planned, ids=ids), "updating": not current}
        # (this also starts the background look at the folders when the library has changed, except while a task runs: it is pure Python, takes the
        # interpreter from the page and from the task, and the library changes all the time then: the first tree after the task asks for it)
        checks, ready = CHECKS.get(settings, refresh=not (jobs is not None and (jobs.busy() or jobs.queued())))
        # What is kept is the finished JSON: turning a tree of thousands of folders into text is most of what a repeated question costs.
        if ids is not None:  # (a window of time moves with the clock: not kept)
            return tree(lib, strong, checks, ready, ids=ids)
        body = ANSWERS.get(settings, ("tree", strong, ready, CHECKS.version), lambda: json.dumps(tree(lib, strong, checks, ready), ensure_ascii=False).encode())
        return Response(content=body, media_type="application/json")

    @router.post("/api/version-labels", dependencies=guarded,
              summary="**Change:** remember a name for \"another version of this album\" (it is offered next time)")
    def version_label_remember(body: VersionLabel, request: Request):
        can_change(request)
        with Library.for_settings(settings) as lib:
            try:
                added = labels.remember(lib, body.name)
            except ValueError as err:
                raise HTTPException(400, str(err)) from err
            request.state.detail = {"name": labels.clean(body.name), "added": added}
            return {"added": added, "labels": labels.version_labels(settings, lib), "remembered": labels.remembered(lib)}

    @router.post("/api/version-labels/forget", dependencies=guarded,
              summary="**Change:** stop offering a name you had remembered (the names of the configuration are changed in the settings)")
    def version_label_forget(body: VersionLabel, request: Request):
        can_change(request)
        with Library.for_settings(settings) as lib:
            gone = labels.forget(lib, body.name)
            request.state.detail = {"name": labels.clean(body.name), "forgotten": gone}
            return {"forgotten": gone, "labels": labels.version_labels(settings, lib), "remembered": labels.remembered(lib)}

    @router.post("/api/browse/folder-fine", dependencies=guarded,
              summary="**Change:** say that a folder the tree marks *to check* is fine as it is (or look at it again)")
    def browse_folder_fine(body: FolderFine, request: Request):
        can_change(request)
        with Library.for_settings(settings) as lib:
            folders.set_fine(lib, body.folder, body.fine)
        request.state.detail = {"folder": body.folder, "fine": body.fine}
        return {"folder": body.folder, "fine": body.fine}

    @router.get("/api/browse/find", dependencies=guarded,
             summary="Find files by a few letters, as fzf does (`gun t3`): the best 30, with their folder, album and colour, and every folder that holds a match")
    def browse_find(q: str = "", limit: int = Query(30, ge=1, le=100), lib: Library = Depends(library)):
        from bdnex.library import find

        total, items, folders = find.search(lib, settings, q[:200], limit)
        return {"count": total, "items": items, "folders": folders}  # `folders`: those that hold a match, for the tree

    @router.get("/api/browse/facets", dependencies=guarded,
             summary="The filters of the library browser: groups of values with the number of files for each")
    def browse_facets(group: str = Query("", description="one group only, all its values"), q: str = Query("", description="with `group`: values containing this text"),
                      scope: str = Query("", description="only the files added in this window (`last day`, `last 7 days`, `last 30 days`): the counts are of those files"),
                      lib: Library = Depends(library)):
        if group and group not in browse.GROUPS:
            raise HTTPException(400, f"no filter group {group!r}")
        komga_api.read_states(settings, lib)
        return {"groups": facet_groups(lib, strong, group or None, q, parse_scope(scope, settings.import_.unsorted or ""))}

    @router.get("/api/browse/files", dependencies=guarded,
             summary="The files of a selection: some folders, and filters `Group:value` (folders are alternatives, values of one group too, groups go together)")
    def browse_files(folder: list[str] = Query([], description="a stored folder, repeat for several"),
                     facet: list[str] = Query([], description="`Group:value`, repeat for several"),
                     q: str = Query("", description="a search in the language of `bdnex ls` (`series:nains year:2010..2015`): only the files of the albums it finds"),
                     scope: str = Query("", description="only the files added in this window (`last day`, `last 7 days`, `last 30 days`)"),
                     sort: str = Query("", description="a column to order by: " + ", ".join(browse.SORTABLE) + " (default: the path)"),
                     desc: bool = Query(False, description="the other way round"),
                     virtual: bool = Query(False, description="the files as they will be after `bdnex move`: in the order of their new paths, each with `dest`, `now` and `moving`"),
                     limit: int = Query(100, ge=1, le=max_limit), offset: int = Query(0, ge=0), lib: Library = Depends(library)):
        komga_api.read_states(settings, lib)  # (a `Read:` filter is answered from it)
        selections = [("planned" if virtual else "folder", value) for value in folder] + parse_facets(facet, parse_scope(scope, settings.import_.unsorted or "")) + search_of(q)
        planned, refused, paths, counts = None, {}, {}, {}
        if virtual:
            (planned, refused), current = PLAN.get(lib, settings)
            paths = {row[0]: row[1] for row in lib.conn.execute("SELECT id, path FROM files")}  # where they are is never out of date
        try:
            if virtual:
                ids = browse.rows_for_many(lib, settings, selections, planned, ids_only=True)
                placed = [i for i in ids if i in planned]
                counts = {"moving": sum(planned[i] != paths.get(i) for i in placed), "unplaced": len(ids) - len(placed), "updating": not current}
            if virtual and sort in ("", "file"):  # by the new path, which is not stored: ordered here
                rows = browse.virtual_rows(lib, ids, planned, paths, limit, offset, desc, strong)
            else:
                rows = browse.rows_for_many(lib, settings, selections, planned, limit, offset, sort, desc)
        except ValueError as err:
            raise HTTPException(400, str(err)) from err
        if not virtual:
            browse.fill_destinations(lib, settings, rows)
        hearts = browse.favorite_ids(lib, [row.file_id for row in rows])
        read = komga_api.read_states(settings, lib)
        items = [{**row_json(row), "favorite": row.file_id in hearts, "read": read.get(row.file_id)} for row in rows]
        if virtual:
            if not current:  # the plan is from before a change: the rows on screen are worked out now (milliseconds), so an edit shows at once
                shown = [item["file_id"] for item in items]
                why: dict[int, str] = {}
                live = browse.plan(lib, settings, files=shown, refused=why)
                planned = {**{i: d for i, d in planned.items() if i not in shown}, **live}
                refused = {**{i: w for i, w in refused.items() if i not in shown}, **why}
            for item in items:
                dest = planned.get(item["file_id"], "")
                now = paths.get(item["file_id"], "")
                item.update(dest=dest, now=now, moving=bool(dest) and dest != now)
                if not dest:
                    item["dest_why"] = refused.get(item["file_id"]) or ("it has no album yet: match it first" if item["album_id"] is None else "bdnex can not tell where it would go")
        return {"count": rows.total, "offset": offset, "limit": limit, "items": items, **counts}


    @router.get("/api/browse/file/{file_id}", dependencies=guarded,
             summary="What one file says (its tags, pages) next to what its album says: the details of the Library view's card")
    def browse_file(file_id: int, lib: Library = Depends(library)):
        file = lib.file_by_id(file_id)
        if file is None:
            raise HTTPException(404, f"no file {file_id}")
        album = lib.get_album(file["album_id"]) if file.get("album_id") is not None else None
        if album:
            record = lib.series_record(album["id"])
            album["series"] = (record or {}).get("name")
        from bdnex.library import editions, twins

        options = editions.editions_of(lib, album)  # offline: the album's data or its stored page
        shown = details_of(file, album)
        if shown["album"]:
            shown["album"]["weighted"] = ratings.weighted(album.get("rating"), ratings.votes_of(album), ratings.library_mean(lib.conn))
        from bdnex.api.ai_api import suggestion_of

        return {**shown, "suggestion": suggestion_of(settings, lib, file_id), "favorite": file_id in browse.favorite_ids(lib, [file_id]), "read": komga_api.read_states(settings, lib).get(file_id), "same_album": twins.same_album(lib, file),  # (its album's other files and version links, to go there)
                "editions": chosen_edition(settings, album, options, file.get("edition"))}  # (the card shows that edition's cover once it is on disk)

    @router.get("/api/browse/ids", dependencies=guarded,
             summary="The ids of every file of a selection (to tick them all), at most 2000")
    def browse_ids(folder: list[str] = Query([]), facet: list[str] = Query([]), q: str = Query(""), scope: str = Query(""),
                   virtual: bool = Query(False, description="the folders are those of the virtual library"), lib: Library = Depends(library)):
        komga_api.read_states(settings, lib)  # (a `Read:` filter is answered from it)
        selections = [("planned" if virtual else "folder", value) for value in folder] + parse_facets(facet, parse_scope(scope, settings.import_.unsorted or "")) + search_of(q)
        try:
            if virtual:  # what will land in these folders: the same files as the list shows
                planned = PLAN.get(lib, settings)[0][0]
                ids = browse.rows_for_many(lib, settings, selections, planned, ids_only=True)
                return {"count": len(ids), "ids": ids[:MAX_TICKED], "truncated": len(ids) > MAX_TICKED}
            rows = browse.rows_for_many(lib, settings, selections, None, MAX_TICKED, 0)
        except ValueError as err:
            raise HTTPException(400, str(err)) from err
        return {"count": rows.total, "ids": [row.file_id for row in rows], "truncated": rows.total > len(rows)}

    @router.post("/api/browse/bulk/form", dependencies=guarded,
              summary="What the edit form for these files shows: the value they share for each field (null: they differ), their kind and numbers")
    def bulk_form(body: Files, lib: Library = Depends(library)):
        targets = targets_of(lib, body.file_ids)
        shared = bulk.shared(lib, [t.album_id for t in targets])
        files = []
        for t in targets:
            album = lib.get_album(t.album_id) if t.album_id is not None else None
            number = (manual.guess(t.path)["volume"] if not album else  # no album yet: the number in the file's name, to be changed if wrong
                      str(album["volume"]) if album.get("volume") is not None else (album.get("alternate_number") or ""))
            files.append({"file_id": t.file_id, "name": t.path.rsplit("/", 1)[-1], "number": number, "kind": album["kind"] if album else None})
        folders_of = {t.path.rsplit("/", 2)[-2] for t in targets if "/" in t.path}
        chosen = {t.path for t in targets}
        albums = {t.album_id for t in targets}
        outside = sorted({f["path"] for a in albums if a is not None for f in lib.files_for_album(a) if f["path"] not in chosen})
        return {"fields": [{"key": k, "label": label, "hint": hint, "shared": shared.get(k)} for k, label, hint in form_fields((len(albums) == 1 and None not in albums) or len(targets) == 1)],
                "without_album": sum(1 for t in targets if t.album_id is None),  # the form says what saving does for them
                "shared_with": len(outside),  # files outside the selection linked to the same album(s): a change would reach them too
                "kind": shared.get("kind"), "files": files, "version_labels": labels.version_labels(settings, lib), "version_labels_remembered": labels.remembered(lib), "path_fields": sorted(tpl.form_fields_used(settings.paths)), "series_hint": folders_of.pop() if len(folders_of) == 1 else "",
                "restorable": any(manual.is_site_album(lib, t.album_id) for t in targets)}

    @router.post("/api/browse/decide", dependencies=guarded,
              summary="**Change:** confirm (`keep`) or `unlink` every ticked file")
    def bulk_decide(body: BulkDecision, request: Request):
        from bdnex.library import review_batch

        can_change(request)
        if body.action not in ("keep", "unlink"):
            raise HTTPException(400, "`action` is `keep` or `unlink`")

        def decide_all() -> dict[str, int]:
            with Library.for_settings(settings) as lib, journal.record(lib, f"{'Confirm' if body.action == 'keep' else 'Unlink'} {len(body.file_ids)} file(s)"):
                targets = targets_of(lib, body.file_ids)
                done = 0
                for t in targets:
                    file = lib.file_by_id(t.file_id)
                    row = review_batch.Row(file["path"], "", None, None, None, None, file.get("cover_score"), "ok", [], t.file_id)
                    review_batch.decide(lib, row, body.action)
                    done += 1
                return {"done": done}

        if jobs.busy() or jobs.queued():  # a task is running: this waits its turn behind it
            job = jobs.submit(f"{'Confirm' if body.action == 'keep' else 'Unlink'} {len(body.file_ids)} file(s)", lambda log: decide_all())
            request.state.detail = {"queued": True, "job": job.id, "answer": body.action}
            return {"done": 0, "queued": job.id}
        result = decide_all()
        request.state.detail = {"files": result["done"], "answer": body.action}
        return result

    @router.post("/api/browse/trash", dependencies=guarded,
              summary="**Change:** move every ticked file to the trash (restorable from the Trash page); a file of a copy-only source, or not on the disk, is left and named")
    def bulk_trash(body: Files, request: Request):
        from bdnex import trash

        def work():
            moved, left = 0, []
            with Library.for_settings(settings) as lib:
                for file_id in dict.fromkeys(body.file_ids):
                    row = lib.file_by_id(file_id)
                    if row is None:
                        left.append(f"{file_id}: no such file")
                        continue
                    name = _name_of(row["path"])
                    source = settings.source_for(row["path"])
                    if source is not None and source.mode == "copy":
                        left.append(f"{name}: under a source that is only copied from, it is never changed")
                    elif not os.path.exists(row["path"]):
                        left.append(f"{name}: not on the disk (any more)")
                    else:
                        try:
                            trash.move_to_trash(lib, settings, row["path"], "moved to the trash from the Library page", row=row)
                            moved += 1
                        except OSError as err:
                            left.append(f"{name}: could not be moved ({err})")
            return {"trashed": moved, "left": left[:20], "left_count": len(left)}, {"files": moved, "left": len(left)}
        return ctx.run_or_queue(request, f"Trash {len(set(body.file_ids))} file(s)", work)

    @router.post("/api/browse/bulk", dependencies=guarded,
              summary="**Change:** set what the form changed on every ticked file (everything is checked first: one refusal writes nothing)")
    def bulk_apply(body: BulkChange, request: Request):
        can_change(request)
        what = [*sorted(body.values), *(["kind"] if body.kind else []), *(["volumes"] if body.volumes or body.specials else []),
                *([f"version {body.version.strip()}"] if body.version.strip() else []), *(["confirm"] if body.mark else [])]

        def change(lib, targets, check_only=False):
            by_path = {t.path: t.file_id for t in targets}
            path_of = {file_id: path for path, file_id in by_path.items()}
            try:
                out = bulk.apply(lib, targets, body.values, body.kind or None,
                                 {path_of[i]: v for i, v in body.volumes.items() if i in path_of},
                                 mark=body.mark, specials={path_of[i]: v for i, v in body.specials.items() if i in path_of},
                                 restore=body.restore or None, site_of=lambda album_id: manual.site_form(settings, lib, album_id), own=body.only_these,
                                 check_only=check_only)
            except (ValueError, KeyError) as err:
                raise HTTPException(400, str(err)) from err
            if not out.ok:
                raise HTTPException(400, "nothing written: " + "; ".join(out.problems[:5]))
            return out

        def apply_all() -> dict[str, Any]:
            with Library.for_settings(settings) as lib, journal.record(lib, f"Edit {len(body.file_ids)} file(s): {', '.join(what)[:80]}"):  # one step for undo and redo
                targets = targets_of(lib, body.file_ids)
                out = change(lib, targets)
                made, failed = 0, []
                if body.version.strip():  # each file becomes another version of its album: its own album `Title (Noir et blanc)`, linked to the first
                    from bdnex.library import twins

                    for t in targets:
                        try:
                            twins.keep_as_version(lib, t.path, "version", body.version.strip())
                            made += 1
                        except ValueError as err:  # (a file with no album: said, the others go on)
                            failed.append(f"{_name_of(t.path)}: {err}")
                return {"changed": out.changed, "created": out.created, "marked": out.marked, "skipped": len(out.skipped), "skipped_names": out.skipped[:5],
                        "versions": made, "version_failed": failed[:5]}

        if jobs.busy() or jobs.queued():  # a task is running: the edit waits its turn behind it, like a confirm or an unlink
            with Library.for_settings(settings, readonly=True) as lib:  # a form that would be refused is refused now, not found out in the queue
                change(lib, targets_of(lib, body.file_ids), check_only=True)

            def later(log) -> dict[str, Any]:
                try:
                    return apply_all()
                except HTTPException as err:  # (said by the task: nobody waits on the answer of this request any more)
                    raise RuntimeError(str(err.detail)) from err

            job = jobs.submit(f"Edit {len(body.file_ids)} file(s)", later)
            request.state.detail = {"queued": True, "job": job.id, "files": len(body.file_ids), "fields": sorted(body.values)}
            return {"queued": job.id}
        result = apply_all()
        request.state.detail = {"files": len(body.file_ids), "fields": sorted(body.values), "kind": body.kind, "changed": result["changed"], "version": body.version.strip()}
        return result

    return router
