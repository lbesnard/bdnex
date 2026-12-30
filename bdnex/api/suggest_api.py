"""Suggestions for the search boxes (the top of every page, the Imports page's own and the Trash page's): series, albums and people whose name looks like what is typed so far.

The names are read once into memory (folded: no case, no accents) and every key typed is answered from there with the album list's own search
(`album_search.search_folded`: every word, the letters in order as `fzf` does, a typo), so a key costs a few milliseconds and no query of the
library. The lists are read again when the library file has changed, at most every `REFRESH` seconds (an import that writes all the time must
not make every key read 30000 names). Nothing here writes.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import NamedTuple

from fastapi import APIRouter, Depends, Query

from bdnex.api.browse_api import CheckCache, parse_scope
from bdnex.api.context import Context
from bdnex.importer.album_search import search_folded
from bdnex.library import browse, Library
from bdnex.library.query import fold

REFRESH = 20.0  # seconds: the least time between two readings of the names
REFRESH_WINDOW = 4.0  # (the inbox's names are few, and what was just imported should show)
PER_KIND = 5  # suggestions of each kind: a longer list is not read
TRASH = "trash"  # the window of the Trash page: the files that wait there, and the albums they had
MIN_LETTERS = 2  # one letter matches thousands of names
SURE = 82  # a name that does not hold every typed word is only suggested when the search is this sure of it (a typo), never as noise


class Entry(NamedTuple):
    id: int
    label: str
    note: str
    volume: int | None  # (what the search sorts equal scores by)
    url: str  # (and then by this: the same order every time)
    missing: bool = False  # an album the library knows (wishlist, a page read) but holds no file of


class Names:
    """The names of the library (or, with ``window``, of the files the Imports page lists: what came in from the inbox; or of the files in the trash), folded, and what
    `search_folded` keeps while a word is typed. A window also lists the names of its files: a file nobody matched yet has no album to find."""

    def __init__(self, lib: Library, window: str | None = None):
        self.series, self.albums, self.people, self.albums_search, self.files = [], [], [], [], []
        self.series_name: dict[str, str] = {}  # album -> its series' name, folded
        where, wp = browse.imported_where(window) if window and window != TRASH else ("1", [])
        table = "trash" if window == TRASH else "files"
        join = f"FROM {table} f JOIN albums a ON a.id = f.album_id" if window else "FROM albums a"
        for row in lib.conn.execute(f"SELECT s.id, s.name, COUNT(DISTINCT a.id) {join} JOIN series s ON s.id = a.series_id WHERE {where} GROUP BY s.id", wp):
            self.series.append(Entry(row[0], row[1], f"{row[2]} album(s)", None, f"s{row[0]}"))
        for row in lib.conn.execute("SELECT DISTINCT a.id, a.title, a.volume, a.year, s.name, " + ("0" if window else "NOT EXISTS (SELECT 1 FROM files x WHERE x.album_id = a.id)") + f" {join} LEFT JOIN series s ON s.id = a.series_id WHERE {where}", wp):
            note = " · ".join(part for part in (row[4], f"T{row[2]}" if row[2] is not None else None, str(row[3]) if row[3] else None) if part)
            self.albums.append(Entry(row[0], row[1], note, row[2], f"a{row[0]}", bool(row[5])))
            self.albums_search.append(fold(f"{row[4] or ''} {row[1]}"))
            self.series_name[f"a{row[0]}"] = fold(row[4] or "")
        people = (f"SELECT DISTINCT p.id, p.name FROM {table} f JOIN album_credits c ON c.album_id = f.album_id JOIN people p ON p.id = c.person_id "
                  f"WHERE {where}") if window else "SELECT id, name FROM people"
        for row in lib.conn.execute(people, wp if window else []):
            self.people.append(Entry(row[0], row[1], "", None, f"p{row[0]}"))
        if window:
            names = {row[1].rsplit("/", 1)[-1]: row[0] for row in lib.conn.execute(f"SELECT f.id, f.path FROM {table} f WHERE {where}", wp)}
            self.files = [Entry(number, name, "", None, f"f{number}") for name, number in names.items()]  # (a name once: choosing it finds every file that has it)
        self.series_search = [fold(e.label) for e in self.series]
        self.people_search = [fold(e.label) for e in self.people]
        self.files_search = [fold(e.label) for e in self.files]
        self.caches: dict[str, dict] = {"series": {}, "albums": {}, "people": {}, "files": {}}
        self.folded = {e.url: f for entries, folded in ((self.series, self.series_search), (self.albums, self.albums_search), (self.people, self.people_search),
                                                         (self.files, self.files_search)) for e, f in zip(entries, folded)}
        self.window = window

    def look(self, text: str) -> dict:
        out = {}
        kinds = [("series", self.series, self.series_search), ("albums", self.albums, self.albums_search), ("people", self.people, self.people_search)]
        if self.window:
            kinds.append(("files", self.files, self.files_search))
        for kind, entries, folded in kinds:
            words = fold(text).split()
            found, _ = search_folded(entries, folded, text, PER_KIND * 6, self.caches[kind])  # (more than shown: some are dropped below)
            keep = [(e, score) for e, score in found if score >= SURE or all(word in self.folded[e.url] for word in words)]
            if kind == "albums":  # the series name typed: the series line says it, its albums would fill the list
                keep = [(e, score) for e, score in keep if not all(word in self.series_name[e.url] for word in words)]
            out[kind] = [{"id": e.id, "label": e.label, "note": e.note, **({"missing": True} if e.missing else {})} for e, _ in keep[:PER_KIND]]
        return out


KEEPERS: dict = {}


class Keeper:
    """The names of one library, and of each window of the Imports page asked for (a few: what is typed in that page's search box)."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.kept: dict = {}  # window -> (names, stamp, read_at)

    def get(self, settings, lib: Library, window: str | None = None) -> Names:
        stamp = CheckCache.stamp_of(settings)
        with self.lock:  # (one reading at a time: a second key waits for the first rather than reading again)
            hit = self.kept.get(window)
            if hit is None or (stamp != hit[1] and time.monotonic() - hit[2] >= (REFRESH_WINDOW if window else REFRESH)):
                hit = (Names(lib, window), stamp, time.monotonic())
                self.kept[window] = hit
                while len(self.kept) > 8:
                    self.kept.pop(next(k for k in self.kept if k is not None and k != window), None)
            return hit[0]


def router(ctx: Context) -> APIRouter:
    router = APIRouter()

    @router.get("/api/suggest", dependencies=ctx.guarded, summary="Series, albums and people whose name looks like `q` (the search box's drop-down)")
    def suggest(q: str = Query("", description="what is typed so far; the words in any order, letters in order, a typo is forgiven"),
                scope: str = Query("", description="only what the Imports page lists in this window (`to check`, `last 7 days`, `run:…`, as for `/api/browse/files`): its series, albums, people and file names; `trash`: only what is in the trash"),
                lib: Library = Depends(ctx.library)):
        window = TRASH if scope == TRASH else parse_scope(scope, ctx.settings.import_.unsorted or "")
        text = q.strip()
        if len(text) < MIN_LETTERS:
            return {"series": [], "albums": [], "people": [], **({"files": []} if window else {})}
        return KEEPERS.setdefault(str(ctx.settings.library_path), Keeper()).get(ctx.settings, lib, window).look(text)

    return router


def warm(settings) -> None:
    """At server start, in a thread of its own: read the names, so that the first key typed is as quick as the next. Never raises."""
    def work() -> None:
        try:
            if settings.library_path.exists():
                with Library.for_settings(settings, readonly=True) as lib:
                    KEEPERS.setdefault(str(settings.library_path), Keeper()).get(settings, lib)
        except Exception as err:
            logging.getLogger(__name__).info("the names for the search box were not read: %s", err)

    threading.Thread(target=work, name="bdnex-warm-names", daemon=True).start()
