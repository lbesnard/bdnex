"""Suggestions for the search box at the top of every page: series, albums and people whose name looks like what is typed so far.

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

from bdnex.api.browse_api import CheckCache
from bdnex.api.context import Context
from bdnex.importer.album_search import search_folded
from bdnex.library import Library
from bdnex.library.query import fold

REFRESH = 20.0  # seconds: the least time between two readings of the names
PER_KIND = 5  # suggestions of each kind: a longer list is not read
MIN_LETTERS = 2  # one letter matches thousands of names
SURE = 82  # a name that does not hold every typed word is only suggested when the search is this sure of it (a typo), never as noise


class Entry(NamedTuple):
    id: int
    label: str
    note: str
    volume: int | None  # (what the search sorts equal scores by)
    url: str  # (and then by this: the same order every time)


class Names:
    """The names of the library, folded, and what `search_folded` keeps while a word is typed."""

    def __init__(self, lib: Library):
        self.series, self.albums, self.people, self.albums_search = [], [], [], []
        self.series_name: dict[str, str] = {}  # album -> its series' name, folded
        for row in lib.conn.execute("SELECT s.id, s.name, COUNT(a.id) FROM series s LEFT JOIN albums a ON a.series_id = s.id GROUP BY s.id"):
            self.series.append(Entry(row[0], row[1], f"{row[2]} album(s)", None, f"s{row[0]}"))
        for row in lib.conn.execute("SELECT a.id, a.title, a.volume, a.year, s.name FROM albums a LEFT JOIN series s ON s.id = a.series_id"):
            note = " · ".join(part for part in (row[4], f"T{row[2]}" if row[2] is not None else None, str(row[3]) if row[3] else None) if part)
            self.albums.append(Entry(row[0], row[1], note, row[2], f"a{row[0]}"))
            self.albums_search.append(fold(f"{row[4] or ''} {row[1]}"))
            self.series_name[f"a{row[0]}"] = fold(row[4] or "")
        for row in lib.conn.execute("SELECT id, name FROM people"):
            self.people.append(Entry(row[0], row[1], "", None, f"p{row[0]}"))
        self.series_search = [fold(e.label) for e in self.series]
        self.people_search = [fold(e.label) for e in self.people]
        self.caches: dict[str, dict] = {"series": {}, "albums": {}, "people": {}}
        self.folded = {e.url: f for entries, folded in ((self.series, self.series_search), (self.albums, self.albums_search), (self.people, self.people_search))
                       for e, f in zip(entries, folded)}

    def look(self, text: str) -> dict:
        out = {}
        for kind, entries, folded in (("series", self.series, self.series_search), ("albums", self.albums, self.albums_search), ("people", self.people, self.people_search)):
            words = fold(text).split()
            found, _ = search_folded(entries, folded, text, PER_KIND * 6, self.caches[kind])  # (more than shown: some are dropped below)
            keep = [(e, score) for e, score in found if score >= SURE or all(word in self.folded[e.url] for word in words)]
            if kind == "albums":  # the series name typed: the series line says it, its albums would fill the list
                keep = [(e, score) for e, score in keep if not all(word in self.series_name[e.url] for word in words)]
            out[kind] = [{"id": e.id, "label": e.label, "note": e.note} for e, _ in keep[:PER_KIND]]
        return out


KEEPERS: dict = {}


class Keeper:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.names: Names | None = None
        self.stamp = None
        self.read_at = 0.0

    def get(self, settings, lib: Library) -> Names:
        stamp = CheckCache.stamp_of(settings)
        with self.lock:  # (one reading at a time: a second key waits for the first rather than reading again)
            old = self.names is not None and (stamp == self.stamp or time.monotonic() - self.read_at < REFRESH)
            if not old:
                self.names, self.stamp, self.read_at = Names(lib), stamp, time.monotonic()
            return self.names


def router(ctx: Context) -> APIRouter:
    router = APIRouter()

    @router.get("/api/suggest", dependencies=ctx.guarded, summary="Series, albums and people whose name looks like `q` (the search box's drop-down)")
    def suggest(q: str = Query("", description="what is typed so far; the words in any order, letters in order, a typo is forgiven"), lib: Library = Depends(ctx.library)):
        text = q.strip()
        if len(text) < MIN_LETTERS:
            return {"series": [], "albums": [], "people": []}
        return KEEPERS.setdefault(str(ctx.settings.library_path), Keeper()).get(ctx.settings, lib).look(text)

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
