"""``bdnex stats``, and the list of fields of ``bdnex ls --fields``: what the library holds, and what a query can say."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter

from bdnex.formatting import human_size
from bdnex.library import Library
from bdnex.library import query as q
from bdnex.library.query import QueryError
from bdnex.ui import context

# One line per query field (a test fails when a field has none: the list of fields can not outgrow its help).
FIELD_HELP = {
    "any": "the text in any text field at once", "attr": "your own marks: attr:name or attr:name=value (`bdnex mark`)", "author": "any credit (any role)", "colorist": "a credit with that role",
    "collection": "a hand-set override (`bdnex edit`) of the site's own Collection; searches the override only, not the site's value",
    "category": "a hand-set kind of publication (`bdnex edit`): BD, Manga, Comics...",
    "coverartist": "a credit with that role",
    "colour": "the review screen's colour of a file: green, cyan, orange or red", "color": "the same as colour",
    "cycle": "a hand-set override (`bdnex edit`) of the site's own Cycle; searches the override only, not the site's value",
    "inker": "a credit with that role", "letterer": "a credit with that role",
    "penciller": "a credit with that role", "writer": "a credit with that role",
    "complete": "the album's page was read", "partial": "only the sitemap address is known (the page was not read)",
    "corrupted": "the file is damaged", "cover": "similarity of the file's cover with the album's (0-100)",
    "dpi": "how sharp the file is, in dots per inch (a PDF's own; a CBZ / CBR's estimate)",
    "edition": "the number of the edition of its album the file is (the original or a reprint), when chosen",
    "embedded": "text of the ComicInfo.xml the file already had", "fileid": "the file's number in the library",
    "filename": "the file's name", "filepages": "number of pages of the file", "files": "number of files of the album",
    "format": "cbz, cbr or pdf", "genre": "a genre of the album", "id": "the album's number in the library",
    "isbn": "ISBN", "kind": "series or oneshot", "language": "language code", "md5": "the file's checksum",
    "metadata": "the file already had a ComicInfo.xml", "pages": "pages of the album (the source's count)",
    "path": "the file's path", "relation": "version or child: this album is another version of (or a child of) another album", "publisher": "publisher", "rating": "the source's rating", "weighted": "the source's rating pulled toward the library's mean when few voted", "review": "flagged for `bdnex review`",
    "series": "series name", "size": "the file's size in bytes", "source": "where the album comes from",
    "spare": "a spare version of an album that has another main file", "staged": "waiting to be moved into the collection",
    "subseries": "a hand-set subfolder inside the series (`bdnex edit`), for an album the site does not list",
    "summary": "the summary", "tagged": "(files) linked to an album", "title": "the album's title", "url": "the album's page address",
    "volume": "the volume number", "year": "year of publication",
}


def kind_of(name: str) -> str:
    if name in {**q.NUMERIC_FIELDS, **q.FILE_NUMERIC_FIELDS} or name == "files":
        return "number"
    if name in {**q.BOOL_FIELDS, **q.FILE_BOOL_FIELDS}:
        return "yes/no"
    return "text"


def summary(library: Library, query: list[str]) -> dict:
    """What the library holds (``bdnex stats --json``, and ``GET /api/stats``). Raises ``QueryError``."""
    wished = library.wished_ids()  # (an album you only want is not in the library yet)
    albums = [a for a in library.query(query) if a["id"] not in wished]
    files = library.query(query, files=True, light=True)  # (only counted: the authors and genres of every file are not needed, and cost three times as much)
    cache = library.cache_summary()
    flagged = sum(1 for f in files if f.get("review"))
    complete = sum(1 for a in albums if not a["partial"])
    kinds = Counter(a["kind"] for a in albums)
    by_format = Counter(f["format"] or "unknown" for f in files)  # (a file with no format next to others used to fail the sort)
    size_by_format = Counter()
    for f in files:
        size_by_format[f["format"] or "unknown"] += f["size"] or 0
    linked = sum(1 for f in files if f.get("album_id") is not None or f.get("id") is not None)
    return {
        "albums": {"total": len(albums), "complete": complete, "partial": len(albums) - complete,
                   "series": kinds.get("series", 0), "oneshots": kinds.get("oneshot", 0)},
        "files": {"total": len(files), "linked": linked, "unlinked": len(files) - linked,
                  "corrupted": sum(1 for f in files if f.get("corrupted")), "flagged_for_review": flagged,
                  "spare": sum(1 for f in files if f.get("spare")), "bytes": sum(f["size"] or 0 for f in files),
                  "by_format": {fmt: {"files": n, "bytes": size_by_format[fmt]} for fmt, n in sorted(by_format.items())}},
        "stored_pages": {kind: {"entries": n, "bytes": size} for kind, (n, size) in sorted(cache.items())},
    }


BREAKDOWNS = ("publisher", "decade", "year", "author", "genre", "series", "language", "rating")
BLOCKS = " ▏▎▍▌▋▊▉█"  # eighths of a cell: a bar is exact to 1/8 of a character


def _values(album: dict, by: str) -> list[str]:
    """The groups an album falls in for ``by`` (an author or a genre can be several; none: ``unknown``)."""
    value = album.get(by if by not in ("author", "decade") else {"author": "authors", "decade": "year"}[by])
    if by == "genre":
        value = album.get("genres")
    if by == "decade":
        value = f"{int(value) // 10 * 10}s" if value else None
    elif by == "rating":
        value = f"{int(float(value))} / 5" if value not in (None, "") else None
    elif by == "year":
        value = str(value) if value else None
    if isinstance(value, str) and by in ("author", "genre"):
        value = [v.strip() for v in value.split(";" if by == "author" else ",") if v.strip()]  # rows give "Bob; Zep" and "Aventure, Humour"
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value if v] or ["unknown"]
    return [str(value)] if value else ["unknown"]


def breakdown(albums: list[dict], by: str, owned_only: bool = True) -> list[tuple[str, int]]:
    """``(group, albums)`` by decreasing number: the albums you own (``owned_only``: with a file), counted once per group."""
    counts: Counter = Counter()
    for album in albums:
        if owned_only and not album.get("files"):
            continue
        for value in set(_values(album, by)):
            counts[value] += 1
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    if by in ("decade", "year", "rating"):  # a timeline or a scale reads in its own order
        ordered.sort(key=lambda item: (item[0] == "unknown", item[0]))
    return ordered


def bar(value: int, biggest: int, width: int = 30) -> str:
    """``████▌`` as long as ``value / biggest`` of ``width`` cells (at least a sliver for a value above 0)."""
    if biggest <= 0 or value <= 0:
        return ""
    eighths = max(1, round(value / biggest * width * 8))
    return BLOCKS[8] * (eighths // 8) + (BLOCKS[eighths % 8] if eighths % 8 else "")


def print_breakdown(rows: list[tuple[str, int]], by: str, top: int, out, on: bool = False) -> None:
    from bdnex.ui import color

    if not rows:
        print("No album to count.", file=out)
        return
    total = sum(n for _, n in rows)
    shown = rows if by in ("decade", "year", "rating") else rows[:top]
    biggest = max(n for _, n in shown)
    width = max(len(name) for name, _ in shown)
    print(f"{color.role('Albums by ' + by, 'title', on)}  ({total} counted)", file=out)
    for name, n in shown:
        print(f"  {name:<{width}}  {color.role(f'{n:>5}', 'count', on)}  {color.role(bar(n, biggest), 'good', on)}", file=out)
    if len(shown) < len(rows):
        print(f"  … {len(rows) - len(shown)} more (`--top N` shows more)", file=out)


def field_list() -> list[dict]:
    """The fields a query can use, with their kind and help (``bdnex ls --fields``, and ``GET /api/fields``)."""
    return [{"name": name, "kind": kind_of(name), "help": FIELD_HELP.get(name, "")} for name in q.ALL_FIELDS]


def print_fields(out=sys.stdout) -> int:
    """``bdnex ls --fields``: the fields a query can use. Use them as `field:value` in `ls`, `review`, `write`, `komga`...; `year-` or `title+` sorts."""
    width = max(len(name) for name in q.ALL_FIELDS)
    from bdnex.ui import color

    on = color.enabled(out)
    for name in q.ALL_FIELDS:
        print(f"{color.role(f'{name:<{width}}', 'name', on)}  {color.role(f'{kind_of(name):<7}', 'hint', on)} "
              f"{color.role(FIELD_HELP.get(name, ''), 'note', on)}", file=out)
    return 0


def run(argv: list[str], out=sys.stdout) -> int:
    parser = argparse.ArgumentParser(
        prog="bdnex stats", description="How much the library holds: albums (read or only matched), files, formats, sizes.",
        epilog="Without a query the whole library; with one (the terms of `bdnex ls`) only the albums and files it matches. "
               "Read-only, no file is touched.")
    parser.add_argument("query", nargs="*", help="only these albums and files, same terms as `bdnex ls`")
    parser.add_argument("--json", action="store_true", help="the numbers as JSON")
    parser.add_argument("--by", choices=BREAKDOWNS, help="count the albums you own by publisher, decade, year, author, genre, series, language or "
                                                       "rating, with a bar for each: the biggest groups first (a timeline in its own order)")
    parser.add_argument("--top", type=int, default=15, metavar="N", help="with --by: how many groups to show (default 15)")
    parser.add_argument("--all", action="store_true", help="with --by: count the albums the library lists too, not only the ones with a file")
    args = parser.parse_args(argv)
    settings = context.settings()
    if settings is None:
        return 1
    if not context.has_library(settings, "nothing to count."):
        return 1
    with Library.for_settings(settings, readonly=True) as library:
        try:
            if args.by:
                rows = breakdown(library.query(args.query), args.by, owned_only=not args.all)
            else:
                data = summary(library, args.query)
        except QueryError as err:
            return context.bad_query(err)
    if args.by:
        if args.json:
            print(json.dumps([{args.by: name, "albums": n} for name, n in rows], ensure_ascii=False, indent=2), file=out)
        else:
            from bdnex.ui import color

            print_breakdown(rows, args.by, args.top, out, color.enabled(out))
        return 0
    if args.json:
        print(json.dumps(data, indent=2), file=out)
        return 0
    from bdnex.ui import color

    on = color.enabled(out)
    big = lambda n: color.role(str(n), "count", on)  # noqa: E731  (the numbers are what the eye looks for)
    a, f = data["albums"], data["files"]
    share = f" ({a['complete'] / a['total']:.0%})" if a["total"] else ""
    print(f"{color.role('Albums', 'title', on)}: {big(a['total'])} ({a['series']} in a series, {a['oneshots']} one-shots)", file=out)
    print(f"  page read (complete): {color.role(str(a['complete']), 'good', on)}{share}; only matched (partial): "
          + (color.role(str(a["partial"]), "warn", on) if a["partial"] else str(a["partial"]))
          + (color.hints("  -> `bdnex import --fetch` or `bdnex import --reparse`", on) if a["partial"] else ""), file=out)
    print(f"{color.role('Files', 'title', on)}: {big(f['total'])} ({human_size(f['bytes'])}); linked to an album: "
          f"{color.role(str(f['linked']), 'good', on)}, without: "
          + (color.role(str(f["unlinked"]), "warn", on) if f["unlinked"] else str(f["unlinked"])), file=out)
    for fmt, numbers in f["by_format"].items():
        print(f"  {fmt:<4} {numbers['files']:>6} file(s)  {color.role(human_size(numbers['bytes']), 'note', on)}", file=out)
    extra = [text for text, n in ((color.role(f"{f['corrupted']} damaged", "bad", on), f["corrupted"]),
                                  (f"{f['spare']} spare versions", f["spare"]),
                                  (color.hints(f"{f['flagged_for_review']} waiting for `bdnex review`", on), f["flagged_for_review"])) if n]
    if extra:
        print("  " + ", ".join(extra), file=out)
    if data["stored_pages"]:
        pages = ", ".join(f"{numbers['entries']} {kind} ({human_size(numbers['bytes'])})" for kind, numbers in data["stored_pages"].items())
        print(f"Stored pages and covers: {pages}", file=out)
    return 0
