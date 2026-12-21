"""The wishlist: albums you want and do not have yet (``bdnex wish``, the Wishlist page).

A wanted album is an album record of the library, with no file, carrying the album mark ``wanted`` (its value is the day it was added). That is all
it is, so ``attr:wanted`` finds them in any query, an undo takes an addition back, and the album is not swept away as unused. When a file is linked
to the album, whatever way (an import, the page, a review) the wish is granted and the mark goes: two triggers of the schema do it.

The logic is here, once: the command and the web page both call it.
"""

from __future__ import annotations

import datetime
import logging
from typing import Any, Callable, Optional

from bdnex import ratings
from bdnex.library import Library, thumbs
from bdnex.library.query import fold

MARK = "wanted"
ORIGIN_MARK = "origin"  # the site's origin of a wished album (a Top 5 page says it), a mark of the album: no schema
ORIGINS = ("Franco-Belge", "Manga", "Comics")
logger = logging.getLogger(__name__)


class Refused(ValueError):
    """The album cannot be wished for (not an album of the list, or one you already have)."""


def origin_of(name: Optional[str]) -> Optional[str]:
    """``Manga`` for ``manga`` or `` Manga ``; ``None`` for what is not one of the three origins (``Tout``, nothing)."""
    wanted = fold(name or "").strip()
    return next((o for o in ORIGINS if fold(o) == wanted), None)




def origins_in(page: dict[str, Any]) -> dict[str, str]:
    """The origin each album of a parsed Top 5 page has: its own (the page says it beside the title) or else the list's (the Manga podium)."""
    found: dict[str, str] = {}
    for one in page.get("lists", []):
        for item in one.get("items", []):
            name = origin_of(item.get("origin")) or origin_of(one.get("origin"))
            if name and item.get("album_id") and str(item["album_id"]) not in found:
                found[str(item["album_id"])] = name
    return found


SETTLED = "wishlist_origins_settled"  # (meta) set once the old wishes have their origin: see `settle_origins`


def _origins_on_stored_pages(library: Library) -> dict[str, str]:
    """What every Top 5 page the library keeps says of its albums (offline: the pages were read before): album number on the site -> origin."""
    from bdnex.importer import bdgest

    found: dict[str, str] = {}
    for (url,) in library.conn.execute("SELECT url FROM source_cache WHERE source = ? AND kind = ? ORDER BY url", (bdgest.SOURCE, bdgest.KIND)).fetchall():
        kind = (bdgest.recognise(url) or {}).get("kind")
        stored = library.cache_get(bdgest.SOURCE, bdgest.KIND, url) if kind else None
        if stored is None:
            continue
        try:
            for album, name in origins_in(bdgest.parse(stored.decode("utf-8", errors="replace"), kind)).items():
                found.setdefault(album, name)
        except bdgest.NotATopPage:
            continue
    return found


def settle_origins(library: Library) -> int:
    """One off: the albums wished for before the origin was noted get it, from the Top 5 pages the library keeps, written as the mark every newer wish has.
    They used to be worked out from those pages (thirty of them parsed) at every start of the server, which made the first look at the wishlist wait.
    Done once (``SETTLED``); a wish made later has its origin from the page it was made on. Returns how many wishes got an origin. Needs a library opened to write."""
    if library.get_meta(SETTLED):
        return 0
    conn = library.conn
    old = conn.execute("SELECT a.id, a.source_id FROM albums a WHERE a.source = 'bedetheque' AND a.id IN (SELECT album_id FROM album_attrs WHERE key = ?) "
                       "AND a.id NOT IN (SELECT album_id FROM album_attrs WHERE key = ?)", (MARK, ORIGIN_MARK)).fetchall()
    pages = _origins_on_stored_pages(library) if old else {}  # (the slow part, before the write)
    found = [(row[0], pages[str(row[1])]) for row in old if str(row[1]) in pages]
    with library.change():
        for album_id, name in found:
            library.set_attr("album", album_id, ORIGIN_MARK, name)
        library.set_meta(SETTLED)
    return len(found)


def add(library: Library, source, text: str, today: Optional[str] = None, origin: Optional[str] = None) -> dict[str, Any]:
    """Wish for the album at ``text`` (its page address or its number on the site). The record is made from what the album list says, without
    reading the page (``fetch`` does that, later). ``already``: it was wished for before. ``origin``: Franco-Belge, Manga or Comics, when a Top 5 page said it (kept as a mark, shown as a filter). Raises :class:`Refused`."""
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
    if origin_of(origin):
        library.set_attr("album", album_id, ORIGIN_MARK, origin_of(origin))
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
    from bdnex.describe import label as describe

    return describe(library.get_album(album_id) or {})


def _all(library: Library) -> list[dict[str, Any]]:
    """Every wished album with what the library says of it, in three queries (a wishlist can hold thousands): the album list's own search for the fields,
    one for the days, one for the genres and the covers."""
    from bdnex.describe import label as describe

    conn = library.conn
    added = {r[0]: r[1] for r in conn.execute("SELECT album_id, value FROM album_attrs WHERE key = ?", (MARK,))}
    if not added:
        return []
    covered = {r[0] for r in conn.execute("SELECT id FROM albums WHERE cover_file IS NOT NULL AND id IN (SELECT album_id FROM album_attrs WHERE key = ?)", (MARK,))}
    uncovered = {r[0] for r in conn.execute("SELECT id FROM albums WHERE cover_url IS NOT NULL AND cover_url != '' AND cover_file IS NULL "
                                            "AND id IN (SELECT album_id FROM album_attrs WHERE key = ?)", (MARK,))}  # its page names a cover that was never downloaded
    origins = {r[0]: r[1] for r in conn.execute("SELECT album_id, value FROM album_attrs WHERE key = ? AND album_id IN (SELECT album_id FROM album_attrs WHERE key = ?)", (ORIGIN_MARK, MARK))}
    genres: dict[int, list[str]] = {}
    for album_id, name in conn.execute("SELECT ag.album_id, g.name FROM album_genres ag JOIN genres g ON g.id = ag.genre_id "
                                       "WHERE ag.album_id IN (SELECT album_id FROM album_attrs WHERE key = ?) ORDER BY g.name", (MARK,)):
        genres.setdefault(album_id, []).append(name)
    marks = {r[0]: (ratings.rated(r[1]), r[2] if isinstance(r[2], int) else None) for r in conn.execute(
        "SELECT id, rating, json_extract(extra, '$.rating_votes') FROM albums WHERE id IN (SELECT album_id FROM album_attrs WHERE key = ?)", (MARK,))}
    mean = ratings.library_mean(conn)
    found = []
    for row in library.query([f"attr:{MARK}"], files=False):
        album_id = row["id"]
        rating, votes = marks.get(album_id, (None, None))
        found.append({"album_id": album_id, "rating": rating, "votes": votes, "weighted": ratings.weighted(rating, votes, mean), "label": describe(row), "series": row.get("series"), "volume": row.get("volume"), "year": row.get("year"),
                      "publisher": row.get("publisher"), "authors": row.get("authors") or None, "genres": genres.get(album_id, []), "url": row.get("url"),
                      "origin": origins.get(album_id), "has_cover": album_id in covered, "added": added.get(album_id, ""), "read": not row.get("partial"),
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
         "publisher": lambda r: (not r["publisher"], fold(r["publisher"] or ""), fold(r["label"])),
         "rating": lambda r: (r["rating"] or 0, r["votes"] or 0, fold(r["label"])),  # (an album nobody rated is last, whichever way: see `listing`)
         "weighted": lambda r: (r["weighted"] or 0, r["votes"] or 0, fold(r["label"]))}
RATED_SORTS = ("rating", "weighted")
RATING_FILTERS = ("3", "3.5", "4", "4.5", "none")  # at least this many stars, or "none": nobody rated it


def _rating_ok(row: dict[str, Any], rating: str, on: str) -> bool:
    value = row[on]
    return value is None if rating == "none" else value is not None and value >= float(rating)


def listing(library: Library, sort: str = "added", desc: bool = False, q: str = "", genre: str = "", year: Optional[int] = None,
            limit: int = 100, offset: int = 0, kind: str = "", origin: str = "", rating: str = "", rating_on: str = "weighted") -> dict[str, Any]:
    """The wishlist as the page shows it: filtered (words of the title, series, authors or publisher, one genre, one year), sorted, and cut into a
    page. The sort and the filters are done here, on the whole list, so that a page loaded later (the list loads as you scroll) goes on from the same
    order. ``genres`` and ``years`` count what the whole wishlist holds, for the page's filters. ``kind``: ``series`` (an album of a series) or ``oneshot`` (an album
    with no series), empty for both. ``origin``: Franco-Belge, Manga or Comics (what a Top 5 page said when the album was wished for), ``none`` for the albums with none
    known, empty for all. ``rating``: ``3``, ``3.5``, ``4`` or ``4.5`` (at least that many stars) or ``none`` (nobody rated it), empty for all; ``rating_on`` is the number it
    reads, ``weighted`` or ``rating`` (the site's own). A sort on a rating puts the albums nobody rated last, whichever way. Raises ``ValueError`` for an unknown sort,
    kind, origin or rating."""
    if sort not in SORTS:
        raise ValueError(f"sort by {', '.join(SORTS)}")
    if kind not in ("", "series", "oneshot"):
        raise ValueError("kind is series or oneshot")
    if origin not in ("", "none", *ORIGINS):
        raise ValueError(f"origin is {', '.join(ORIGINS)} or none")
    if rating not in ("", *RATING_FILTERS):
        raise ValueError(f"rating is {', '.join(RATING_FILTERS)}")
    if rating_on not in RATED_SORTS:
        raise ValueError(f"rating_on is {' or '.join(RATED_SORTS)}")
    every = _all(library)
    words = [fold(w) for w in q.split()]
    shown = [r for r in every
             if all(w in fold(" ".join(filter(None, [r["label"], r["series"], r["authors"], r["publisher"]]))) for w in words)
             and (not genre or genre in r["genres"]) and (year is None or r["year"] == year)
             and (not kind or bool(r["series"]) == (kind == "series"))
             and (not origin or (r["origin"] is None if origin == "none" else r["origin"] == origin))
             and (not rating or _rating_ok(r, rating, rating_on))]
    if sort in RATED_SORTS:
        rated = sorted((r for r in shown if r[sort] is not None), key=SORTS[sort], reverse=desc)
        shown = rated + sorted((r for r in shown if r[sort] is None), key=lambda r: fold(r["label"]))
    else:
        shown.sort(key=SORTS[sort], reverse=desc)
    genres: dict[str, int] = {}
    years: dict[int, int] = {}
    origins: dict[str, int] = {}
    for r in every:
        origins[r["origin"] or "none"] = origins.get(r["origin"] or "none", 0) + 1
        for name in r["genres"]:
            genres[name] = genres.get(name, 0) + 1
        if r["year"]:
            years[r["year"]] = years.get(r["year"], 0) + 1
    return {"total": len(every), "count": len(shown), "unread": sum(1 for r in every if not r["read"]),
            "missing": sum(1 for r in every if r["to_fetch"]), "offset": offset, "limit": limit,
            "items": shown[offset:offset + limit], "genres": sorted(genres.items(), key=lambda kv: (-kv[1], fold(kv[0]))),
            "years": sorted(years.items(), reverse=True), "origins": [[o, origins[o]] for o in (*ORIGINS, "none") if o in origins]}


ROUNDS = 3  # how many times a page that failed is asked for again in one run (a fetcher fails now and then: busy, a challenge page, a timeout)


def _read_round(library: Library, source, todo: list[dict[str, Any]], say, offset: int, total: int) -> tuple[int, list[dict[str, Any]]]:
    """One pass over the albums whose page is not read: the album pages and the series pages they name are downloaded by the source's workers, as
    many at a time as it has endpoints (the same queue the import uses); the library is written here, by this thread alone. Returns how many were
    read and the rows that were not."""
    queue = source.page_queue() if hasattr(source, "page_queue") else None
    read, failed = 0, []
    by_url = {row["url"]: row for row in todo}

    def finish(url: str) -> None:
        nonlocal read
        row = by_url.pop(url)
        say(f"[{offset + read + len(failed) + 1}/{total}] reading {row['label']}")
        try:
            library.add_album(source.album_info(url))  # the pages are in the library now: no request, unless a series page failed
            read += 1
        except source.fetch_errors as err:
            say(f"    page unavailable: {err}")
            failed.append(row)

    if queue is None:  # a source without workers: one page after the other
        for url in list(by_url):
            finish(url)
        return read, failed
    try:
        ready: list[str] = []
        series_of: dict[str, list[str]] = {}  # series page -> the albums waiting for it

        def album_here(url: str) -> None:
            href = source.series_href_of(url) if hasattr(source, "series_href_of") else None
            if href and queue.submit(href, "series") in ("new", "queued"):
                series_of.setdefault(href, []).append(url)
            else:
                ready.append(url)

        for url in list(by_url):
            if queue.submit(url) == "cached":
                album_here(url)
        while by_url:
            for kind, address, err in queue.wait():
                if kind == "series":
                    ready.extend(series_of.pop(address, []))  # (a series page that failed: the album reads it again by itself, or stays unread)
                elif err is not None:
                    say(f"    page unavailable: {err}")
                    failed.append(by_url.pop(address))
                else:
                    album_here(address)
            while ready:
                finish(ready.pop(0))
            if not queue.outstanding() and not ready and by_url:  # nothing is coming any more
                failed.extend(by_url.values())
                break
    finally:
        queue.close()
    return read, failed


def fetch(library: Library, settings, source, say=print, covers: bool = True) -> dict[str, int]:
    """Read the page of the wanted albums that miss it and, with ``covers``, download the cover of those that miss it too. The pages come through the
    configured fetcher, so this is slow: it is a task on the page. They are fetched by every endpoint of the configuration at once (like an import), and a
    page that failed is asked for again (``ROUNDS`` passes, as long as a pass reads something); what still fails is left for the next time. The page's own
    task reads pages only (``covers=False``): the covers are another task, in a queue of its own, that goes on beside it (:func:`fetch_covers`)."""
    done = {"read": 0, "covers": 0, "failed": 0}
    todo = [row for row in rows(library) if not row["read"]]
    total = len(todo)
    for number in range(ROUNDS):
        if not todo:
            break
        if number:
            say(f"{len(todo)} page(s) failed: asking again")
        read, todo = _read_round(library, source, todo, say, done["read"], total)
        done["read"] += read
        if not read:
            break  # nothing came: the fetcher is down, asking again at once would not help
    done["failed"] = len(todo)
    if covers:
        done["covers"] += fetch_covers(library, settings, source, say)["covers"]
    return done


def _uncovered(library: Library, only: Optional[int] = None) -> list[dict[str, Any]]:
    """The wished albums whose page names a cover that was never downloaded."""
    sql = ("SELECT a.id, a.source, a.source_id, a.cover_url, a.title FROM albums a WHERE a.cover_url IS NOT NULL AND a.cover_url != '' AND a.cover_file IS NULL "
           "AND a.id IN (SELECT album_id FROM album_attrs WHERE key = ?)" + (" AND a.id = ?" if only is not None else "") + " ORDER BY a.id")
    return [dict(r) for r in library.conn.execute(sql, (MARK, only) if only is not None else (MARK,))]


def fetch_covers(library: Library, settings, source, say=print, only: Optional[int] = None, keep_going: Optional[Callable[[], bool]] = None,
                 wait: float = 3.0) -> dict[str, int]:
    """Download the cover of the wished albums whose page names one. A cover is a plain request (not the page fetcher): it is its own task, in its
    own queue, so it neither waits for the pages being read nor holds them up. ``keep_going()`` (a task that follows the reading of the pages): while it
    says the pages are still being read, the covers of the pages that came are downloaded and the task looks again every ``wait`` seconds; one last pass
    follows the end of the reading. An album whose cover failed is not asked again in the same run. Never raises for a cover."""
    import time

    from bdnex.importer import covers

    done = {"covers": 0, "failed": 0}
    if not settings.cover.download:
        return done
    tried: set[int] = set()
    while True:
        reading = bool(keep_going()) if keep_going else False  # asked BEFORE the pass: the last pass is after the reading ended
        for row in _uncovered(library, only):
            if row["id"] in tried:
                continue
            tried.add(row["id"])
            try:
                data = source.fetch_cover(row["cover_url"])
                covers.check_cover_image(data)
                saved = covers.save_cover(settings.cover_path, row["source"], row["source_id"], data)
                library.set_cover_file(row["id"], saved)
                thumbs.get(settings, settings.cover_path / saved, 200)  # the small picture of the wishlist's tile is ready before the page asks (never fails)
                done["covers"] += 1
                say(f"cover: {row['title']}")
            except (covers.CoverError, OSError, ValueError) as err:  # a cover is a help, never a reason to stop
                say(f"    cover not downloaded ({row['title']}): {err}")
                done["failed"] += 1
        if not reading:
            return done
        time.sleep(wait)
