"""The wishlist: albums you want and do not have yet (``bdnex wish``, the Wishlist page).

A wanted album is an album record of the library, with no file, carrying the album mark ``wanted`` (its value is the day it was added). That is all
it is, so ``attr:wanted`` finds them in any query, an undo takes an addition back, and the album is not swept away as unused. When a file is linked
to the album, whatever way (an import, the page, the review screen) the wish is granted and the mark goes: two triggers of the schema do it.

The logic is here, once: the command and the web page both call it.
"""

from __future__ import annotations

import datetime
import logging
from typing import Any, Optional

from bdnex.library import Library
from bdnex.library.query import fold

MARK = "wanted"
logger = logging.getLogger(__name__)


class Refused(ValueError):
    """The album cannot be wished for (not an album of the list, or one you already have)."""


def add(library: Library, source, text: str, today: Optional[str] = None) -> dict[str, Any]:
    """Wish for the album at ``text`` (its page address or its number on the site). The record is made from what the album list says, without
    reading the page (``fetch`` does that, later). ``already``: it was wished for before. Raises :class:`Refused`."""
    from bdnex.importer.bedetheque import parser

    candidate = source.candidate_for(text)
    if candidate is None:
        raise Refused(f"{text!r} is not an album of the list: give the address of its page (…-123456.html) or its number")
    info = parser.partial_album_info(candidate)
    album_id = library.find_album(info.source, info.source_id)
    if album_id is None:
        album_id = library.add_album(info)
    elif library.files_for_album(album_id):
        raise Refused(f"you already have {label(library, album_id)}")
    already = MARK in library.attrs_of("album", album_id)
    if not already:
        library.set_attr("album", album_id, MARK, today or datetime.date.today().isoformat())
    return {"album_id": album_id, "label": label(library, album_id), "already": already}


def state_of(library: Library, album_id: str) -> str:
    """Where an album of Bédéthèque (by its number on the site) stands: ``owned`` (a file is linked to it), ``wished`` or ``new``."""
    found = library.find_album("bedetheque", album_id)
    if found is None:
        return "new"
    if library.files_for_album(found):
        return "owned"
    return "wished" if MARK in library.attrs_of("album", found) else "new"


def remove(library: Library, album_id: int) -> bool:
    """Take the wish back; the record goes too when nothing else of yours is on it. Returns whether it was wished for."""
    was = library.remove_attr("album", album_id, MARK)
    if was:
        library.delete_album_if_unused(album_id)
    return was


def label(library: Library, album_id: int) -> str:
    from bdnex.ui.describe import label as describe

    return describe(library.get_album(album_id) or {})


def _all(library: Library) -> list[dict[str, Any]]:
    """Every wished album with what the library says of it, in three queries (a wishlist can hold thousands): the album list's own search for the fields,
    one for the days, one for the genres and the covers."""
    from bdnex.ui.describe import label as describe

    conn = library.conn
    added = {r[0]: r[1] for r in conn.execute("SELECT album_id, value FROM album_attrs WHERE key = ?", (MARK,))}
    if not added:
        return []
    covered = {r[0] for r in conn.execute("SELECT id FROM albums WHERE cover_file IS NOT NULL AND id IN (SELECT album_id FROM album_attrs WHERE key = ?)", (MARK,))}
    uncovered = {r[0] for r in conn.execute("SELECT id FROM albums WHERE cover_url IS NOT NULL AND cover_url != '' AND cover_file IS NULL "
                                            "AND id IN (SELECT album_id FROM album_attrs WHERE key = ?)", (MARK,))}  # its page names a cover that was never downloaded
    genres: dict[int, list[str]] = {}
    for album_id, name in conn.execute("SELECT ag.album_id, g.name FROM album_genres ag JOIN genres g ON g.id = ag.genre_id "
                                       "WHERE ag.album_id IN (SELECT album_id FROM album_attrs WHERE key = ?) ORDER BY g.name", (MARK,)):
        genres.setdefault(album_id, []).append(name)
    found = []
    for row in library.query([f"attr:{MARK}"], files=False):
        album_id = row["id"]
        found.append({"album_id": album_id, "label": describe(row), "series": row.get("series"), "volume": row.get("volume"), "year": row.get("year"),
                      "publisher": row.get("publisher"), "authors": row.get("authors") or None, "genres": genres.get(album_id, []), "url": row.get("url"),
                      "has_cover": album_id in covered, "added": added.get(album_id, ""), "read": not row.get("partial"),
                      "to_fetch": bool(row.get("partial")) or album_id in uncovered})
    return found


def rows(library: Library) -> list[dict[str, Any]]:
    """The wanted albums, oldest wish first: what the list says of them, the day they were added, and whether their page was read."""
    return sorted(_all(library), key=lambda r: (r["added"], r["album_id"]))


SORTS = {"added": lambda r: (r["added"], r["album_id"]),
         "title": lambda r: (fold(r["label"]),),
         "series": lambda r: (fold(r["series"] or r["label"]), r["volume"] if r["volume"] is not None else 10**6, fold(r["label"])),
         "year": lambda r: (r["year"] is None, r["year"] or 0, fold(r["label"])),
         "authors": lambda r: (not r["authors"], fold(r["authors"] or ""), fold(r["label"])),
         "publisher": lambda r: (not r["publisher"], fold(r["publisher"] or ""), fold(r["label"]))}


def listing(library: Library, sort: str = "added", desc: bool = False, q: str = "", genre: str = "", year: Optional[int] = None,
            limit: int = 100, offset: int = 0) -> dict[str, Any]:
    """The wishlist as the page shows it: filtered (words of the title, series, authors or publisher, one genre, one year), sorted, and cut into a
    page. The sort and the filters are done here, on the whole list, so that a page loaded later (the list loads as you scroll) goes on from the same
    order. ``genres`` and ``years`` count what the whole wishlist holds, for the page's filters. Raises ``ValueError`` for an unknown sort."""
    if sort not in SORTS:
        raise ValueError(f"sort by {', '.join(SORTS)}")
    every = _all(library)
    words = [fold(w) for w in q.split()]
    shown = [r for r in every
             if all(w in fold(" ".join(filter(None, [r["label"], r["series"], r["authors"], r["publisher"]]))) for w in words)
             and (not genre or genre in r["genres"]) and (year is None or r["year"] == year)]
    shown.sort(key=SORTS[sort], reverse=desc)
    genres: dict[str, int] = {}
    years: dict[int, int] = {}
    for r in every:
        for name in r["genres"]:
            genres[name] = genres.get(name, 0) + 1
        if r["year"]:
            years[r["year"]] = years.get(r["year"], 0) + 1
    return {"total": len(every), "count": len(shown), "unread": sum(1 for r in every if not r["read"]),
            "missing": sum(1 for r in every if r["to_fetch"]), "offset": offset, "limit": limit,
            "items": shown[offset:offset + limit], "genres": sorted(genres.items(), key=lambda kv: (-kv[1], fold(kv[0]))),
            "years": sorted(years.items(), reverse=True)}


def fetch(library: Library, settings, source, say=print) -> dict[str, int]:
    """Read the page and download the cover of the wanted albums that miss them. A page that cannot be read is
    left for the next time. The pages come through the configured fetcher, so this is slow: it is a task on the page."""
    from bdnex.importer import covers

    done = {"read": 0, "covers": 0, "failed": 0}
    wanted = rows(library)
    for number, row in enumerate(wanted, 1):
        album = library.get_album(row["album_id"]) or {}
        if not row["read"]:
            say(f"[{number}/{len(wanted)}] reading {row['label']}")
            try:
                library.add_album(source.album_info(row["url"]))
                done["read"] += 1
            except source.fetch_errors as err:
                say(f"    page unavailable: {err}")
                done["failed"] += 1
                continue
            album = library.get_album(row["album_id"]) or {}
        if album.get("cover_url") and not album.get("cover_file") and settings.cover.download:
            try:
                data = source.fetch_cover(album["cover_url"])
                covers.check_cover_image(data)
                library.set_cover_file(album["id"], covers.save_cover(settings.cover_path, album["source"], album["source_id"], data))
                done["covers"] += 1
            except (covers.CoverError, *source.fetch_errors) as err:  # a cover is a help, never a reason to stop
                say(f"    cover not downloaded: {err}")
    return done
