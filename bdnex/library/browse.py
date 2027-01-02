"""Find files fast, by folder, by where `bdnex move` would put them, or by a facet (state, kind, category, genre, author, series...).

Everything the Library's left panel shows comes from here, in one query each (the indexes of schema v17 make a facet a lookup):

* :func:`rows_for`: the rows of a selection, built by one join, no file read and no page parsed: a few thousand rows in well under a second.
* :func:`plan`: the destination of every file (a template render is ~0.1 ms, so 17 000 files take ~2 s: run it in the background).
* :func:`facets`: the groups of the Filters tree and their counts.

A selection is ``(kind, value)``: ``("folder", "Series/Tintin")`` (everything below it), ``("planned", "Series/Tintin")`` (everything a move would
put below it), ``("facet", (group, value))``.
"""

from __future__ import annotations

import bisect
import json
import os
import re
from typing import Optional

from bdnex import ratings
from bdnex import quality as _quality
from bdnex.library import inherit, reading
from bdnex.library.review_batch import CHECKED, Batch, Row, folder_of

LIMIT = 50  # rows to a page by default (a caller says how many it wants)
NONE = "(none)"

# -- the two ideas a file has: how it was linked (bdnex's) and whether you confirmed it (yours), and the colour they make
CONFIRMED_SQL = "EXISTS (SELECT 1 FROM file_attrs x WHERE x.file_id = f.id AND x.key = 'checked' AND x.value != 'unlink')"  # (an unlink is not a confirmation)
AI_SQL = "EXISTS (SELECT 1 FROM file_attrs x WHERE x.file_id = f.id AND x.key = 'ai_matched')"  # (the mark goes when the file gets another album: `set_file_album`)
# The score the import gave the file: its newest line in the log, which follows the file wherever it moves (`import_log.file_id`). A line about another album than the one
# it has scored nothing that still holds: you chose this one.
SCORE_SQL = ("(SELECT CASE WHEN il.album_id IS NULL OR f.album_id IS NULL OR il.album_id = f.album_id THEN il.score END "
             "FROM import_log il WHERE il.file_id = f.id ORDER BY il.id DESC LIMIT 1)")
LINKS = (("auto matched", "a strong match with nothing against it"), ("medium match", "applied, but the score is not strong"),
         ("doubtful", "the match is flagged: something is against it"), ("no album", "linked to no album"),
         ("manual", "you chose it: an album written by hand, or given by its address or number (no score)"),
         ("AI matched", "a language model chose it (`review --ai`): to confirm"))
COLOURS = (("green", "confirmed: you decided (kept, linked, or no album online)"), ("cyan", "auto matched, not confirmed yet"),
           ("orange", "medium match, not confirmed yet"), ("red", "doubtful, or no album, not confirmed: look here first"))
REVIEWS = (("confirmed", "you decided"), ("not confirmed", "not yet"), ("no album online", "confirmed with no album: nothing exists online for it"))
SERIES_STATUS = (("ongoing", "on the site: Série en cours"), ("finished", "on the site: Série finie"), ("suspended", "on the site: Série suspendue"), ("abandoned", "on the site: Série abandonnée"),
                 ("not known", "the site does not say, or its page was not read"))
STATUS_SQL = "COALESCE(series_status(json_extract(extra, '$.status')), 'not known')"  # (asked of each series once: its `extra` is long, and a series has many files)
OTHERS = (("duplicates", "several files for one album"), ("versions", "a version or child of another album"), ("damaged", "the file is damaged"), ("download again", "damaged, and a repair would lose pages (a repair never drops one): get a new copy"),
          ("AI suggestion", "the AI linked no album, and has one to suggest: accept or dismiss it on the file's card"),
          ("to inherit", "an album of a series whose other albums share a collection, cycle or category you set by hand, and it has none"),
          ("values differ", "a series whose albums hold several hand-set collections, cycles or categories: check them by hand"),
          ("tags to write", "the album changed since the file's tags were written (`write`, `move`, an import): write them again"),
          ("Komga to update", "the album changed since the book was sent to Komga (`komga push`): send it again"))
FAVORITE = (("yes", "the files you marked with the heart (the mark `favorite`)"), ("no", "the others"))
FAVORITE_SQL = {"yes": "f.id IN (SELECT file_id FROM file_attrs WHERE key = 'favorite')", "no": "f.id NOT IN (SELECT file_id FROM file_attrs WHERE key = 'favorite')"}
READ = (("read", "Komga says you read it to the end"), ("reading", "Komga says you started it"), ("unread", "Komga has it and you did not open it"))
RATING = (("4.5 and up", "the site's rating of the album, out of 5"), ("4 to 4.5", "at least 4, under 4.5"), ("3 to 4", "at least 3, under 4"),
          ("below 3", "rated, under 3"), ("not rated", "no album, or nobody rated it"))
RATING_SQL = {"4.5 and up": "a.rating >= 4.5", "4 to 4.5": "(a.rating >= 4 AND a.rating < 4.5)", "3 to 4": "(a.rating >= 3 AND a.rating < 4)",
              "below 3": "(a.rating > 0 AND a.rating < 3)", "not rated": "COALESCE(a.rating, 0) = 0"}
ADDED = (("last day", "put in the library in the last 24 hours"), ("last 7 days", "put in the library in the last week"),
         ("last 30 days", "put in the library in the last month"))
ADDED_SQL = {"last day": "f.added >= datetime('now', '-1 day')", "last 7 days": "f.added >= datetime('now', '-7 days')",
             "last 30 days": "f.added >= datetime('now', '-30 days')"}  # (`added` is when the file was first registered, in UTC)
QUALITY = tuple((name, text) for name, _, text in _quality.TIERS) + ((_quality.NOT_MEASURED, "`bdnex check --quality` measures the files that were not"),)
SIZES = tuple((name, "") for name in ("under 25 MB", "25 to 50 MB", "50 to 100 MB", "100 to 200 MB", "200 to 500 MB", "500 MB and more"))  # (each name is read by `size_bounds`, as a range typed by hand)
_NUMBER = r"([0-9]{1,6}(?:\.[0-9]{1,3})?)"
_SIZE_FORMS = tuple(re.compile(form.replace("N", _NUMBER)) for form in ("N to N MB", "under N MB", "N MB and more"))
DAYS = {"last day": 1, "last 7 days": 7, "last 30 days": 30}


def size_bounds(value: str) -> tuple[Optional[int], Optional[int]]:
    """``(from, to)`` in bytes of a value of the filter Size: ``under 25 MB``, ``25 to 50 MB`` or ``500 MB and more``, with any numbers (the ranges of :data:`SIZES`, or
    one typed on the page). ``from`` is inclusive, ``to`` exclusive, ``None`` is no limit. A MB is a million bytes, as in the Size column."""
    between, under, over = (form.fullmatch(value) for form in _SIZE_FORMS)
    size = lambda number: round(float(number) * 1_000_000)  # noqa: E731
    if under:
        return None, size(under[1])
    if over:
        return size(over[1]), None
    if between and size(between[1]) < size(between[2]):
        return size(between[1]), size(between[2])
    raise ValueError(f"no size {value!r}: write `under 25 MB`, `25 to 50 MB` or `500 MB and more`")


def imported_where(scoped: str) -> tuple[str, list]:
    """``(sql, params)``: the files an import took from an import folder in a window (``"last 7 days"``, or ``"last 7 days|_unsorted"`` with the name of the holding folder): the albums the
    import log says were tagged from a path under a source (stored `@alias/...`), the copies made from one, and the files put in the holding folder (they have no album).
    Not the files that merely came into the library (a collection import, a rematch): the Imports page is about the inbox. Names and times are parameters, never text of the SQL."""
    def under(home: str) -> tuple[str, str]:  # the files whose path starts with the folder
        return f"substr(f.path, 1, {len(home) + 1}) = ?", home + "/"

    if scoped.startswith("to check"):  # what the watch put in the holding folder and nobody accepted yet (any age)
        home = scoped.partition("|")[2].strip("/")
        if not home:
            return "0", []
        test, value = under(home)
        return f"({test})", [value]
    if scoped.startswith("run:"):  # one run of the watch: `run:<start>:<end>` (seconds), a little wider each side; what its imports linked to an album, and what it put in the holding folder
        window, _, home = scoped.partition("|")
        _, start, end = window.split(":")
        since, until = float(start) - 2, float(end) + 2
        parts = ["f.album_id IN (SELECT album_id FROM import_log WHERE outcome IN ('tagged', 'partial') AND album_id IS NOT NULL "
                 "AND at >= datetime(?, 'unixepoch') AND at <= datetime(?, 'unixepoch'))"]
        params: list = [since, until]
        if home.strip("/"):
            test, value = under(home.strip("/"))
            parts.append(f"({test} AND f.added >= datetime(?, 'unixepoch') AND f.added <= datetime(?, 'unixepoch'))")
            params += [value, since, until]
        return "(" + " OR ".join(parts) + ")", params
    scope, _, home = scoped.partition("|")
    since = f"datetime('now', '-{int(DAYS[scope])} days')"  # (a number of days from the table of windows)
    parts = [f"f.album_id IN (SELECT album_id FROM import_log WHERE outcome IN ('tagged', 'partial') AND album_id IS NOT NULL AND path LIKE '@%' AND at >= {since})",
             f"f.id IN (SELECT file_id FROM origins WHERE copied >= {since})"]
    params = []
    home = home.strip("/")
    if home:
        test, value = under(home)
        parts.append(f"({test} AND f.added >= {since})")
        params.append(value)
    return "(" + " OR ".join(parts) + ")", params


DESCRIBED = {name: text for group in (LINKS, COLOURS, REVIEWS, OTHERS, SERIES_STATUS, FAVORITE, READ, ADDED, RATING, QUALITY) for name, text in group}
NO_LETTERS = ("Colour", "Link", "Review", "Favorite", "Read", "Other", "Added", "Rating", "Quality", "Size", "Status")  # short groups: always a plain list, with what each value means
LATEST_CHANGE = ("(CASE WHEN a.changed_at IS NULL THEN f.changed_at WHEN f.changed_at IS NULL THEN a.changed_at "
                 "WHEN a.changed_at > f.changed_at THEN a.changed_at ELSE f.changed_at END)")  # when the album or the file last changed (NULL: not since schema v23)
OTHER_SQL = {"duplicates": "(f.spare = 1 OR f.album_id IN (SELECT album_id FROM files WHERE album_id IS NOT NULL GROUP BY album_id HAVING COUNT(*) > 1))",
             "versions": "a.relation IS NOT NULL", "damaged": "f.corrupted = 1",
             "download again": "EXISTS (SELECT 1 FROM file_attrs x WHERE x.file_id = f.id AND x.key = 'download_again')",
             "AI suggestion": "EXISTS (SELECT 1 FROM file_attrs x WHERE x.file_id = f.id AND x.key = 'ai_suggests')",
             "to inherit": inherit.TO_INHERIT_SQL, "values differ": inherit.DIFFER_SQL,
             "tags to write": f"(f.album_id IS NOT NULL AND {LATEST_CHANGE} IS NOT NULL AND (f.written_at IS NULL OR {LATEST_CHANGE} > f.written_at))",
             "Komga to update": f"(f.album_id IS NOT NULL AND {LATEST_CHANGE} IS NOT NULL AND (f.komga_at IS NULL OR {LATEST_CHANGE} > f.komga_at))"}
JOINS = "FROM files f LEFT JOIN albums a ON a.id = f.album_id LEFT JOIN series s ON s.id = a.series_id"
GROUPS = ("Colour", "Link", "Review", "Favorite", "Read", "Other", "Added", "Rating", "Quality", "Size", "Kind", "Status", "Category", "Collection", "Genre", "Author", "Series", "Publisher", "Format", "Language")
COLOUR_OF = {"auto matched": "cyan", "manual": "cyan", "AI matched": "cyan", "medium match": "orange", "doubtful": "red", "no album": "red"}  # for a file not confirmed


def favorite_ids(library, file_ids: list[int]) -> set[int]:
    """Which of these files carry the heart (the mark ``favorite``): one query for the page being drawn."""
    found: set[int] = set()
    for start in range(0, len(file_ids), 500):
        chunk = file_ids[start:start + 500]
        found.update(r[0] for r in library.conn.execute(
            f"SELECT file_id FROM file_attrs WHERE key = 'favorite' AND file_id IN ({','.join('?' * len(chunk))})", chunk))
    return found


def strong_of(settings) -> float:
    return float(getattr(getattr(settings, "match", None), "strong_threshold", 90))


def link_sql(strong: float) -> str:
    """How the file was linked: ``no album``, ``doubtful`` (flagged), ``manual`` (an album you wrote by hand, or one you chose by its address or number: the
    import recorded no score; it is most of a library that was matched with ``--album``), ``AI matched`` (a language model chose or kept it), ``auto matched`` (the import's score is strong) or ``medium match``."""
    return (f"(CASE WHEN f.album_id IS NULL THEN 'no album' WHEN a.source = 'manual' THEN 'manual' WHEN f.review IS NOT NULL THEN 'doubtful' "
            f"WHEN {AI_SQL} THEN 'AI matched' WHEN {SCORE_SQL} IS NULL THEN 'manual' WHEN {SCORE_SQL} >= {float(strong)} THEN 'auto matched' ELSE 'medium match' END)")


def links(library, strong: float) -> dict[str, str]:
    """``{path: how it is linked}`` for every file of the library (one query)."""
    return {library._resolve(r[0]): r[1] for r in library.conn.execute(f"SELECT f.path, {link_sql(strong)} {JOINS}")}


def settled_by_you(library, file_ids: list[int], strong: float) -> set[int]:
    """Which of these files carry a decision of yours, that matching them again must not touch: confirmed, or given an album you chose (``manual``)."""
    found: set[int] = set()
    for start in range(0, len(file_ids), 500):
        part = file_ids[start:start + 500]
        found.update(r[0] for r in library.conn.execute(
            f"SELECT f.id {JOINS} WHERE f.id IN ({','.join('?' * len(part))}) AND ({CONFIRMED_SQL} OR {link_sql(strong)} = 'manual')", part))
    return found


def level_sql(strong: float) -> str:
    """The colour of a file: green when you confirmed it, else by how it was linked (cyan auto matched or manual, orange medium, red doubtful or no album)."""
    return (f"(CASE WHEN {CONFIRMED_SQL} THEN 'green' WHEN {link_sql(strong)} IN ('auto matched', 'manual', 'AI matched') THEN 'cyan' "
            f"WHEN {link_sql(strong)} = 'medium match' THEN 'orange' ELSE 'red' END)")


def level_of(link: str, previous: str) -> str:
    """The colour of a row of :func:`rows_for_many`, the same rule as :func:`level_sql`: green when you confirmed it (any earlier decision but an unlink), else by its link."""
    if previous and previous != "unlink":
        return "green"
    return COLOUR_OF.get(link, "cyan")


def file_levels(library, strong: float) -> list[tuple[int, str, str]]:
    """``[(file id, stored path, colour)]`` for every file: one query."""
    return [(r[0], r[1], r[2]) for r in library.conn.execute(f"SELECT f.id, f.path, {level_sql(strong)} {JOINS}")]


def _text_condition(group: str, value: str, strong: float = 90.0) -> tuple[str, list]:
    none = value == NONE
    simple = {"Kind": "a.kind", "Category": "a.category", "Collection": "a.collection", "Language": "a.language", "Series": "s.name"}
    if group == "Colour":
        if value not in dict(COLOURS):
            raise ValueError(f"no colour {value!r}")
        return f"{level_sql(strong)} = '{value}'", []
    if group == "Link":
        return f"{link_sql(strong)} = ?", [value]
    if group == "Review":
        return {"confirmed": CONFIRMED_SQL, "not confirmed": f"NOT {CONFIRMED_SQL}",
                "no album online": f"({CONFIRMED_SQL} AND f.album_id IS NULL)"}[value], []
    if group == "Status":
        return f"a.series_id IN (SELECT id FROM series WHERE {STATUS_SQL} = ?)", [value]
    if group == "Other":
        return OTHER_SQL[value], []
    if group == "Favorite":
        return FAVORITE_SQL[value], []
    if group == "Read":
        if value not in dict(READ):
            raise ValueError(f"no read state {value!r}")
        return f"read_state(f.id) = '{value}'", []
    if group == "Added":
        return ADDED_SQL[value], []
    if group == "Rating":
        return RATING_SQL[value], []
    if group == "Imported":  # (only ever built by the Imports page's scope, never typed)
        return imported_where(value)
    if group == "Quality":
        if value == _quality.NOT_MEASURED:
            return "f.dpi IS NULL", []
        low, high = _quality.tier_bounds(value)
        return ("f.dpi >= ?", [low]) if high is None else ("(f.dpi >= ? AND f.dpi < ?)", [low, high])
    if group == "Size":
        low, high = size_bounds(value)
        tests = [(sql, limit) for sql, limit in (("f.size >= ?", low), ("f.size < ?", high)) if limit is not None]
        return "(" + " AND ".join(sql for sql, _ in tests) + ")", [limit for _, limit in tests]
    if group in simple:
        return (f"({simple[group]} IS NULL AND a.id IS NOT NULL)", []) if none else (f"{simple[group]} = ?", [value])
    if group == "Format":
        return "f.format = ?", [value]
    if group == "Publisher":
        return "a.publisher_id IN (SELECT id FROM publishers WHERE name = ?)", [value]
    if group == "Genre":
        return "f.album_id IN (SELECT ag.album_id FROM album_genres ag JOIN genres g ON g.id = ag.genre_id WHERE g.name = ?)", [value]
    if group == "Author":
        return "f.album_id IN (SELECT c.album_id FROM album_credits c JOIN people p ON p.id = c.person_id WHERE p.name = ?)", [value]
    raise ValueError(f"no filter {group!r}")


def facets(library, strong: float = 90.0, scope: Optional[str] = None) -> dict[str, list[tuple[str, int]]]:
    """``{group: [(value, files)]}``: what the Filters tree lists, most files first inside a group (names in order for the long ones).
    ``scope``: a window of ``ADDED_SQL`` ('last 7 days'): only the files added in it are counted (the Imports page counts what is new, not the library).
    There is no group Added then: the window is the Added filter."""
    conn = library.conn
    where, wp = imported_where(scope) if scope else ("1", [])
    execute = lambda sql, *more: conn.execute(sql, [*wp, *more])  # noqa: E731  (the window's parameters come first: `where` is the first condition of each query)
    found: dict[str, list[tuple[str, int]]] = {}
    counts: dict[tuple, int] = {}
    for link, confirmed, album, n in execute(f"SELECT {link_sql(strong)}, {CONFIRMED_SQL}, f.album_id IS NULL, COUNT(*) {JOINS} WHERE {where} GROUP BY 1, 2, 3"):
        counts[(link, bool(confirmed), bool(album))] = n
    total = lambda pick: sum(n for key, n in counts.items() if pick(*key))  # noqa: E731
    found["Colour"] = [(name, total(lambda link, ok, none, name=name: (ok and name == "green") or (not ok and COLOUR_OF[link] == name)))
                       for name, _ in COLOURS]
    found["Link"] = [(name, total(lambda link, ok, none, name=name: link == name)) for name, _ in LINKS]
    found["Review"] = [("confirmed", total(lambda link, ok, none: ok)), ("not confirmed", total(lambda link, ok, none: not ok)),
                       ("no album online", total(lambda link, ok, none: ok and none))]
    found["Other"] = [(name, execute(f"SELECT COUNT(*) {JOINS} WHERE {where} AND {OTHER_SQL[name]}").fetchone()[0]) for name, _ in OTHERS]
    found["Favorite"] = [(name, execute(f"SELECT COUNT(*) {JOINS} WHERE {where} AND {FAVORITE_SQL[name]}").fetchone()[0]) for name, _ in FAVORITE]
    if reading.of(library.path):  # (only with Komga: without it there is no such group)
        states = dict(execute(f"SELECT read_state(f.id), COUNT(*) {JOINS} WHERE {where} GROUP BY 1").fetchall())
        found["Read"] = [(name, states.get(name, 0)) for name, _ in READ]
    found["Added"] = [(name, execute(f"SELECT COUNT(*) {JOINS} WHERE {where} AND {ADDED_SQL[name]}").fetchone()[0]) for name, _ in ADDED]
    found["Rating"] = [(name, execute(f"SELECT COUNT(*) {JOINS} WHERE {where} AND {RATING_SQL[name]}").fetchone()[0]) for name, _ in RATING]
    found["Quality"] = [(name, execute(f"SELECT COUNT(*) {JOINS} WHERE {where} AND {_text_condition('Quality', name)[0]}", *_text_condition("Quality", name)[1]).fetchone()[0])
                        for name, _ in QUALITY]
    found["Size"] = []
    for name, _ in SIZES:
        condition, limits = _text_condition("Size", name)
        found["Size"].append((name, execute(f"SELECT COUNT(*) {JOINS} WHERE {where} AND {condition}", *limits).fetchone()[0]))
    rows = lambda sql: [(r[0], r[1]) for r in execute(sql) if r[0] is not None]  # noqa: E731
    found["Kind"] = rows(f"SELECT a.kind, COUNT(*) {JOINS} WHERE a.id IS NOT NULL AND {where} GROUP BY a.kind ORDER BY 2 DESC")
    status = dict(execute(f"SELECT {STATUS_SQL}, SUM(n) FROM (SELECT a.series_id, COUNT(*) AS n {JOINS} WHERE {where} GROUP BY 1) JOIN series ON id = series_id GROUP BY 1").fetchall())
    found["Status"] = [(name, status.get(name, 0)) for name, _ in SERIES_STATUS]
    found["Category"] = rows(f"SELECT COALESCE(a.category, '{NONE}'), COUNT(*) {JOINS} WHERE a.id IS NOT NULL AND {where} GROUP BY 1 ORDER BY 2 DESC")
    found["Collection"] = rows(f"SELECT a.collection, COUNT(*) {JOINS} WHERE a.collection IS NOT NULL AND a.collection != '' AND {where} GROUP BY 1 ORDER BY 1 COLLATE NOCASE")
    found["Genre"] = rows("SELECT g.name, COUNT(DISTINCT f.id) FROM files f JOIN album_genres ag ON ag.album_id = f.album_id "
                          f"JOIN genres g ON g.id = ag.genre_id WHERE {where} GROUP BY g.name ORDER BY 2 DESC")
    found["Author"] = rows("SELECT p.name, COUNT(DISTINCT f.id) FROM files f JOIN album_credits c ON c.album_id = f.album_id "
                           f"JOIN people p ON p.id = c.person_id WHERE {where} GROUP BY p.name ORDER BY p.name COLLATE NOCASE")
    found["Series"] = rows(f"SELECT s.name, COUNT(*) {JOINS} WHERE s.id IS NOT NULL AND {where} GROUP BY s.name ORDER BY s.name COLLATE NOCASE")
    found["Publisher"] = rows("SELECT p.name, COUNT(*) FROM files f JOIN albums a ON a.id = f.album_id JOIN publishers p ON p.id = a.publisher_id "
                              f"WHERE {where} GROUP BY p.name ORDER BY 2 DESC")
    found["Format"] = rows(f"SELECT f.format, COUNT(*) FROM files f WHERE {where} GROUP BY f.format ORDER BY 2 DESC")
    found["Language"] = rows(f"SELECT a.language, COUNT(*) {JOINS} WHERE a.language IS NOT NULL AND {where} GROUP BY 1 ORDER BY 2 DESC")
    if scope:
        found.pop("Added")
    return found


class Stopped(Exception):
    """The caller asked a long calculation to stop (nobody waits for it any more): nothing more is worked out."""


def plan(library, settings, only: Optional[set[int]] = None, files: Optional[list[int]] = None, stop=None, refused: Optional[dict[int, str]] = None) -> dict[int, str]:
    """``{file id: where `bdnex move` would put it}``, relative to the collection and with the extension it would have. Offline and read-only;
    a file the template refuses or that needs a question (a missing field) is left out. ``only``: the album ids to work out (after an edit);
    ``files``: just these file ids (the rows of a page: a few milliseconds, so a page never waits for the plan of the whole library).
    ``stop``: called now and then; when it says yes, :class:`Stopped` is raised (stopping must not wait for the whole plan).
    ``refused``: filled with ``{file id: why}`` for each file left out, so that an empty *Would go to* can say why."""
    from bdnex.organizer.organizer import Deferred, FileResult, Organizer, _Deferring

    organizer = Organizer(library, settings, prompter=_Deferring(), pretend=True)
    root = str(settings.require_collection())
    found: dict[int, str] = {}
    if files is not None:
        chosen = []
        for start in range(0, len(files), 500):
            chunk = files[start:start + 500]
            chosen += library.conn.execute(
                f"SELECT id, path, format, album_id, spare FROM files WHERE album_id IS NOT NULL AND id IN ({','.join('?' * len(chunk))})", chunk).fetchall()
    else:
        chosen = library.conn.execute("SELECT id, path, format, album_id, spare FROM files WHERE album_id IS NOT NULL").fetchall()
    for number, row in enumerate(chosen):
        if stop is not None and number % 100 == 0 and stop():
            raise Stopped()
        if only is not None and row["album_id"] not in only:
            continue
        try:
            dest = organizer._destination(library._resolve(row["path"]), row["format"] or "cbz", row["album_id"], "move", bool(row["spare"]))
        except Deferred:
            if refused is not None:
                refused[row["id"]] = "bdnex would have to ask you something to place it (a value its path needs is missing)"
            continue
        except Exception:
            continue
        if isinstance(dest, FileResult) or not isinstance(dest, str):
            if refused is not None and isinstance(dest, FileResult) and dest.note:
                refused[row["id"]] = dest.note
            continue
        found[row["id"]] = os.path.relpath(dest, root) if dest.startswith(root) else dest
    return found


def checked_ids(library) -> set[int]:
    return {r[0] for r in library.conn.execute("SELECT file_id FROM file_attrs WHERE key = ? AND value != 'unlink'", (CHECKED,))}


def _label(row) -> Optional[str]:
    from bdnex.describe import label

    if row["album_id"] is None:
        return None
    return label({"series": row["series"], "volume": row["volume"], "alternate_number": row["alternate_number"], "title": row["title"]})


def _rows(library, rows, planned: Optional[dict[int, str]]) -> Batch:
    from bdnex.library.folders import folder_of_stored

    out = Batch()
    mean = ratings.library_mean(library.conn) if rows else 0.0
    for r in rows:
        path = library._resolve(r["path"])
        kind = "unmatched" if r["album_id"] is None else ("unconfirmed" if (r["review"] or r["link"] == "medium match") else "ok")
        why = [f"flagged: {r['review']}"] if r["review"] else ([] if r["album_id"] is not None else ["no album"])
        row = Row(path, folder_of(path), _label(r), r["album_id"], r["url"], r["score"], r["cover_score"], kind, why, r["id"],
                  previous=r["checked"] or "", dest=(planned or {}).get(r["id"], ""), album_kind=r["kind"] or "", volume=r["volume"],
                  category=r["category"] or "", spare=bool(r["spare"]), corrupted=bool(r["corrupted"]), link=r["link"], edition=r["edition"], format=r["format"] or "",
                  rating=r["rating"] or None, votes=r["votes"],
                  weighted=ratings.weighted(r["rating"], r["votes"], mean), stored_folder=folder_of_stored(r["path"]))
        from bdnex.formatting import human_size

        row.fields = {key: r[key] for key in COLUMN_FIELDS if r[key] not in (None, "")}
        row.facts = (f"file: {(r['format'] or '').upper()} · {r['page_count'] or '?'} pages" + (f" · {human_size(r['size'])}" if r["size"] else "")
                     + (" · spare version" if r["spare"] else ""))
        out.append(row)
    return out


# What a column of the Library table can show beside the usual ones: the name the page knows it by, and where it is read from.
COLUMN_FIELDS = {
    "series": "s.name", "title": "a.title", "year": "a.year",
    "publisher": "(SELECT name FROM publishers WHERE id = a.publisher_id)",
    "collection": "a.collection", "language": "a.language", "pages": "f.page_count", "size": "f.size",
    "added": "f.added",  # (when the file was first registered, in UTC: a move or a rewrite keeps it)
    "authors": "(SELECT group_concat(name, ', ') FROM (SELECT DISTINCT p.name FROM album_credits c JOIN people p ON p.id = c.person_id WHERE c.album_id = a.id ORDER BY p.name))",
    "genres": "(SELECT group_concat(name, ', ') FROM (SELECT g.name FROM album_genres ag JOIN genres g ON g.id = ag.genre_id WHERE ag.album_id = a.id ORDER BY g.name))",
}


def select_sql(strong: float) -> str:
    valid_votes = ratings.VALID_VOTES_SQL.format(album="a")
    votes = ratings.VOTES_SQL.format(album="a")
    return (f"SELECT f.id, f.path, f.album_id, f.review, f.cover_score, f.spare, f.corrupted, f.format, f.page_count, f.size, f.edition, "
            "a.kind, a.volume, a.title, a.alternate_number, a.category, a.url, s.name AS series, a.rating, "
            f"CASE WHEN {valid_votes} THEN {votes} END AS votes, "
            f"(SELECT value FROM file_attrs x WHERE x.file_id = f.id AND x.key = 'checked') AS checked, {SCORE_SQL} AS score, "
            f"{link_sql(strong)} AS link, " + ", ".join(f"{sql} AS {key}" for key, sql in COLUMN_FIELDS.items() if key not in ("series", "title", "pages", "size"))
            + f", f.page_count AS pages {JOINS}")


def import_score(library, file_id: int) -> Optional[float]:
    """The score of the import that linked the file (:data:`SCORE_SQL`); ``None``: no import scored it, you chose the album."""
    row = library.conn.execute(f"SELECT {SCORE_SQL} FROM files f WHERE f.id = ?", (file_id,)).fetchone()
    return row[0] if row else None


def rows_of(library, settings, file_ids: list[int]) -> Batch:
    """The rows of these files, as the Library lists them (the files of one album: a handful)."""
    rows = library.conn.execute(f"{select_sql(strong_of(settings))} WHERE f.id IN ({','.join('?' * len(file_ids))}) ORDER BY f.path", file_ids).fetchall() if file_ids else []
    return _rows(library, rows, None)


def prefix_range(folder: str) -> tuple[str, str]:
    """The stored paths below a folder are exactly those from ``folder/`` up to (not including) ``folder0``: an index range, not a scan."""
    low = folder.rstrip("/") + "/"
    return low, low[:-1] + chr(ord("/") + 1)


def fill_destinations(library, settings, rows) -> None:
    """The rows of a page whose *Would go to* is not known yet (the plan of the whole library is still being worked out) get it now, from their
    own albums: a page of 50 files takes a few milliseconds, and the plan is not waited for."""
    missing = [row for row in rows if row.album_id is not None and not row.dest and row.file_id is not None]
    if not missing:
        return
    why: dict[int, str] = {}
    try:
        found = plan(library, settings, files=[row.file_id for row in missing], refused=why)
    except Exception:  # (a help: no collection_path, a template that asks something)
        return
    for row in missing:
        row.dest = found.get(row.file_id, "")
        row.dest_why = "" if row.dest else why.get(row.file_id, "")


def _planned_rows(library, ids: list[int], planned: dict[int, str], limit: int, offset: int = 0, strong: float = 90.0) -> Batch:
    """The files at ``ids``, in the order of where a move would put them (``limit`` of them from ``offset``)."""
    ids = sorted(ids, key=lambda i: planned[i].casefold())
    return _page_of(library, ids, planned, limit, offset, strong)


def virtual_rows(library, ids: list[int], planned: dict[int, str], paths: dict[int, str], limit: int, offset: int = 0, desc: bool = False, strong: float = 90.0) -> Batch:
    """The files at ``ids`` as the virtual library lists them: by where a move would put them, then those it can not place, by where they are."""
    placed = sorted((i for i in ids if i in planned), key=lambda i: (planned[i].casefold(), i), reverse=desc)
    rest = sorted((i for i in ids if i not in planned), key=lambda i: (paths.get(i, "").casefold(), i))
    return _page_of(library, placed + rest, planned, limit, offset, strong)


def _page_of(library, ids: list[int], planned: dict[int, str], limit: int, offset: int, strong: float) -> Batch:
    page = ids[offset:offset + limit]
    rows = []
    for start in range(0, len(page), 500):
        chunk = page[start:start + 500]
        rows += library.conn.execute(f"{select_sql(strong)} WHERE f.id IN ({','.join('?' * len(chunk))})", chunk).fetchall()
    order = {i: n for n, i in enumerate(page)}
    rows.sort(key=lambda r: order[r["id"]])
    batch = _rows(library, rows, planned)
    batch.total = len(ids)
    return batch


def expand_planned_groups(planned: dict[int, str], folders: list[str]) -> list[str]:
    """:func:`expand_groups` for the folders of the virtual library, which are those of the planned paths and not stored anywhere."""
    from bdnex.library.folders import GROUP_SEP, group_letter

    out: list[str] = []
    for value in folders:
        if GROUP_SEP not in value:
            out.append(value)
            continue
        parent, _, letter = value.partition(GROUP_SEP)
        low = parent + "/" if parent else ""
        names = {dest[len(low):].split("/", 1)[0] for dest in planned.values() if dest.startswith(low) and "/" in dest[len(low):]}
        out.extend(low + name for name in sorted(names) if group_letter(name) == letter)
    return out


def expand_groups(conn, folders: list[str]) -> list[str]:
    """Each ``PARENT<GROUP_SEP>A`` (a letter group of the tree) becomes the folders of PARENT whose name falls in that group; other values stay."""
    from bdnex.library.folders import GROUP_SEP, group_letter

    out: list[str] = []
    for value in folders:
        if GROUP_SEP not in value:
            out.append(value)
            continue
        parent, _, letter = value.partition(GROUP_SEP)
        low, high = prefix_range(parent) if parent else ("", "\U0010ffff")
        names = set()
        for (path,) in conn.execute("SELECT path FROM files WHERE path >= ? AND path < ?", (low, high)):
            rest = path[len(low):]
            if "/" in rest:
                names.add(rest.split("/", 1)[0])
        out.extend((parent + "/" if parent else "") + name for name in sorted(names) if group_letter(name) == letter)
    return out


ALTERNATIVES = 50  # past this many folders a condition of one OR per folder gets too deep for SQLite ("Expression tree is too large": a letter of the tree holds a thousand)


def _in_folders(conn, folders: list[str], params: list) -> str:
    """The condition that a path is below one of ``folders`` (``params`` gets its values). A few folders: one range test each; many (the letter
    ``L`` of the one-shots is a thousand folders, all the ``L'``, ``La`` and ``Le``): the files below them are found once and given as a list of ids."""
    ranges: list[tuple[str, str]] = []
    for low, high in sorted(prefix_range(folder) for folder in set(folders)):
        if not ranges or low >= ranges[-1][1]:  # (a folder inside another one chosen too is already covered: the table looks for one range only)
            ranges.append((low, high))
    if len(ranges) <= ALTERNATIVES:
        params += [value for pair in ranges for value in pair]
        return "(" + " OR ".join("(f.path >= ? AND f.path < ?)" for _ in ranges) + ")"
    lows = [low for low, _ in ranges]
    ids = []
    for file_id, path in conn.execute("SELECT id, path FROM files WHERE path >= ? AND path < ?", (lows[0], ranges[-1][1])):
        at = bisect.bisect_right(lows, path) - 1  # the last range that starts at or before this path: the only one that can hold it
        if at >= 0 and path < ranges[at][1]:
            ids.append(file_id)
    params.append(json.dumps(ids))  # one value, whatever the number (a read-only library cannot make a table)
    return "f.id IN (SELECT value FROM json_each(?))"


def search_file_ids(conn, terms: list[str]) -> list[int]:
    """The ids of the files of the albums that a search in the language of ``bdnex ls`` finds (``ValueError`` for a search that cannot be read).
    The same words as the Albums page used: the Library lists them, so it has its list, its sheets and its forms."""
    from bdnex.library import query

    try:
        return [row["file_id"] for row in query.run_query(conn, terms, files_mode=True, light=True)]
    except query.QueryError as err:
        raise ValueError(f"bad query: {err}") from err


def sort_sql(sort: str, strong: float, mean: float = 0.0) -> dict[str, str]:
    """What each sortable column of the Library table orders by (*Would go to* is not here: it is worked out per page, not stored)."""
    return {"file": "LOWER(REPLACE(f.path, RTRIM(f.path, REPLACE(f.path, '/', '')), ''))", "album": "LOWER(a.title)", "link": link_sql(strong),
            "score": SCORE_SQL, "review": "f.review", "colour": level_sql(strong), "rating": "NULLIF(a.rating, 0)", "weighted": ratings.weighted_sql(mean), "volume": "a.volume",
            "kind": "a.kind", "category": "LOWER(NULLIF(a.category, ''))", "format": "f.format", "edition": "LOWER(NULLIF(f.edition, ''))",
            **{key: sql if key in ("year", "pages", "size", "added") else f"LOWER(NULLIF({sql}, ''))" for key, sql in COLUMN_FIELDS.items()}}


SORTABLE = ("file", "album", "link", "score", "review", "colour", "rating", "weighted", "volume", "kind", "category", "format", "edition", *COLUMN_FIELDS)


def rows_for_many(library, settings, selections: list, planned: Optional[dict[int, str]] = None, limit: int = LIMIT, offset: int = 0,
                  sort: str = "", desc: bool = False, ids_only: bool = False):
    """The files of several selections: folders (and organised folders) are alternatives, the values of one filter group are alternatives, and
    different kinds go together (these folders AND this genre AND not reviewed yet). ``sort`` is a column of :data:`SORTABLE` (else the path order)."""
    if sort and sort not in SORTABLE:
        raise ValueError(f"cannot sort by {sort!r} (one of {', '.join(SORTABLE)})")
    conn = library.conn
    strong = strong_of(settings)
    asked = [value for kind, value in selections if kind == "folder"]
    folders = expand_groups(conn, asked)
    moves = [value for kind, value in selections if kind == "planned"]
    groups: dict[str, list] = {}
    for kind, value in selections:
        if kind == "facet":
            groups.setdefault(value[0], []).append(value[1])
        elif kind not in ("folder", "planned", "search"):
            raise ValueError(f"no selection {kind!r}")
    parts: list[str] = []
    params: list = []
    if asked and not folders:
        parts.append("0")  # a letter group with no folder: no file (an empty list would mean "no folder chosen", the whole library)
    if folders and "" not in folders:
        parts.append(_in_folders(conn, folders, params))
    if moves:
        prefixes = [move.rstrip("/") + "/" if move else "" for move in expand_planned_groups(planned or {}, moves)]
        ids = [i for i, dest in (planned or {}).items() if any(not prefix or dest.startswith(prefix) for prefix in prefixes)]
        if not parts and not groups and not sort and not ids_only:
            return _planned_rows(library, ids, planned or {}, limit, offset, strong)  # only organised folders: in the order a move would give
        parts.append("f.id IN (SELECT value FROM json_each(?))")  # (not a temporary table: the web page reads with a library opened read-only)
        params.append(json.dumps(ids))
    for terms in [value for kind, value in selections if kind == "search"]:  # (a search of the albums page: the files of the albums it finds)
        parts.append("f.id IN (SELECT value FROM json_each(?))")
        params.append(json.dumps(search_file_ids(conn, terms)))
    for group, values in groups.items():
        conditions = []
        for value in values:
            condition, extra = _text_condition(group, value, strong)
            conditions.append(condition)
            params += extra
        parts.append("(" + " OR ".join(conditions) + ")")
    where = " AND ".join(parts) or "1"
    if ids_only:  # every file of the selection, as ids: nothing is weighed or placed
        return [row[0] for row in conn.execute(f"SELECT f.id {JOINS} WHERE {where}", params)]
    total = conn.execute(f"SELECT COUNT(*) {JOINS} WHERE {where}", params).fetchone()[0]
    order = "f.path"
    if sort:  # (what has no value goes last whichever way; the path breaks ties so pages never overlap)
        expr = sort_sql(sort, strong, ratings.library_mean(conn) if sort == "weighted" else 0.0)[sort]
        order = f"({expr}) IS NULL, {expr} {'DESC' if desc else 'ASC'}, f.path"
    rows = conn.execute(f"{select_sql(strong)} WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?", [*params, limit, offset]).fetchall()
    batch = _rows(library, rows, planned)
    batch.total = total
    fill_destinations(library, settings, batch)
    return batch
