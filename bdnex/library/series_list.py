"""The Series page's list: what is an intégrale or a hors-série in a series, and the filters and the sort over the series."""

from __future__ import annotations

import re
from typing import Any, Iterable, Optional

from bdnex import ratings
from bdnex.library.query import fold

SPECIALS = ("integrale", "hs", "other")
# the site's codes for the other editions and extras: luxury and limited printings (TT, TL), boxed sets, book clubs (FL), portfolios, give-aways and
# advertising, press kits, best-ofs, magazines, art books, compilations, pirates. A list, not "any capitals": a title can start with an acronym.
OTHER_CODES = frozenset("TT TL COF Cof COFTL FL PF HC BO BOBD MBD MAG MR ART AB PIR REC CC PUB BP DP ES GSK QB ABS OMNI SB SP TS PRE FCBD".split())


def special_kinds(volume: Optional[int], label: Optional[str]) -> set[str]:
    """Which specials an album is: ``integrale``, ``hs``, ``other`` (see ``OTHER_CODES``), several or none.

    ``label`` is the title a series page's list gives (``INT01``, ``INTTL2 L ange noir``, ``HS02 Les inedits``: the site's code comes first) or an
    album's own ``alternate_number`` (``INT``, ``HS 1``). A numbered tome is never a special, whatever its title says.
    """
    words = (label or "").split()
    if volume is not None or not words:
        return set()
    code = words[0]  # capitals matter: "Interdit" is a title, "INT" is the site's code
    kinds = set()
    if code.startswith("INT") or re.fullmatch(r"int[ée]grales?", code, re.I):
        kinds.add("integrale")
    if code.startswith(("HS", "INTHS")) or re.match(r"hors[- ]s[ée]ries?\b", label.strip(), re.I):
        kinds.add("hs")
    other = re.match(r"([A-Za-z]+)(?=\d|$)", code)  # "REC2018" is REC; "INTTL" and "HS04TL" are an intégrale and a hors-série, no more
    if other and other[1] in OTHER_CODES:
        kinds.add("other")
    return kinds


def _share(row: dict[str, Any]) -> float:
    if row["complete"] or (row["known"] is not None and not row["missing"]):
        return 1.0
    return row["owned"] / row["known"] if row["known"] else 0.0


SORTS = {"name": lambda r: (fold(r["name"]),),
         "missing": lambda r: (len(r["missing"] or []), fold(r["name"])),
         "owned": lambda r: (r["owned"], fold(r["name"])),
         "complete": lambda r: (_share(r), fold(r["name"])),
         "year": lambda r: (r["year"] or 0, fold(r["name"])),
         "rating": lambda r: (r["rating"] or 0, r["votes"], fold(r["name"])),
         "weighted": lambda r: (r["weighted"] or 0, r["votes"], fold(r["name"]))}  # (a series nobody rated is last when it is the best that is asked for)


def listing(library, words: Iterable[str] = (), missing: bool = False, genre: str = "", year: Optional[int] = None,
            sort: str = "name", desc: bool = False, without: Iterable[str] = ()) -> dict[str, Any]:
    """The series as the page shows them. A series has no genre or year of its own: they are those of the albums you have of it (``year``, the
    sort, is the latest one). ``without`` (``integrale``, ``hs``, ``other``) leaves those out of the counts and of what is missing. ``genres`` and ``years``
    count the series of the whole library, for the page's filters. Raises ``ValueError`` for an unknown sort or special.
    """
    without = set(without)
    if sort not in SORTS:
        raise ValueError(f"sort by {', '.join(SORTS)}")
    if without - set(SPECIALS):
        raise ValueError(f"without is one or more of {', '.join(SPECIALS)}")
    held = "FROM albums a JOIN files f ON f.album_id = a.id"
    genres: dict[int, set[str]] = {}
    for series_id, name in library.conn.execute(
            f"SELECT DISTINCT a.series_id, g.name {held} JOIN album_genres ag ON ag.album_id = a.id JOIN genres g ON g.id = ag.genre_id "
            "WHERE a.series_id IS NOT NULL"):
        genres.setdefault(series_id, set()).add(name)
    years: dict[int, set[int]] = {}
    for series_id, y in library.conn.execute(f"SELECT DISTINCT a.series_id, a.year {held} WHERE a.series_id IS NOT NULL AND a.year IS NOT NULL"):
        years.setdefault(series_id, set()).add(y)

    every = library.series_overview(without=without)
    marks: dict[int, list[tuple[float, Optional[int]]]] = {}
    for series_id, mark, votes in library.conn.execute(
            "SELECT series_id, rating, json_extract(extra, '$.rating_votes') FROM albums WHERE series_id IS NOT NULL AND rating > 0"):
        marks.setdefault(series_id, []).append((mark, votes if isinstance(votes, int) else None))
    mean = ratings.library_mean(library.conn)
    genre_count: dict[str, int] = {}
    year_count: dict[int, int] = {}
    for row in every:
        row["rating"], row["rated"], row["votes"] = ratings.average(marks.get(row["id"], ()))  # (the albums the library knows: not the ones of the site's list)
        row["weighted"] = ratings.weighted_average(marks.get(row["id"], ()), mean)
        row["genres"] = sorted(genres.get(row["id"], ()), key=fold)
        mine = years.get(row["id"], set())
        row["year"] = max(mine, default=None)
        row["years"] = sorted(mine)
        for name in row["genres"]:
            genre_count[name] = genre_count.get(name, 0) + 1
        for y in mine:
            year_count[y] = year_count.get(y, 0) + 1
    wanted = [fold(w) for w in words]
    shown = [r for r in every
             if all(w in fold(r["name"]) for w in wanted) and (not missing or r["missing"])
             and (not genre or genre in r["genres"]) and (year is None or year in r["years"])]
    shown.sort(key=SORTS[sort], reverse=desc)
    for row in shown:
        row.pop("extra", None)  # all the series page said: megabytes over a big library, and the list shows none of it
    return {"count": len(shown), "total": len(every), "items": shown,
            "genres": sorted(genre_count.items(), key=lambda kv: (-kv[1], fold(kv[0]))), "years": sorted(year_count.items(), reverse=True)}
