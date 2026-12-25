"""``bdnex missing``: the albums of your series that you do not have yet, as a list to take to the shop."""

from __future__ import annotations

import argparse
import csv
import datetime
import io
import json
import sys

from bdnex.library import Library
from bdnex.ui import color, context
from bdnex.ui.series_cmd import label

FORMATS = ("text", "list", "markdown", "csv", "json")


def gaps(library: Library, words: list[str], specials: bool = False, new_days: int | None = None) -> tuple[list[dict], int]:
    """``(rows, series without an album list)``: one row per missing album, ``series`` first, by series name then volume.

    Only the numbered volumes, unless ``specials``. ``new_days``: only the albums that appeared in a series page read again in the
    last days (`Library.add_series` dates them): the albums a series page listed the first time are not new, they are what was there.
    """
    rows, unknown = [], 0
    since = (datetime.date.today() - datetime.timedelta(days=new_days)).isoformat() if new_days is not None else None
    for series in library.series_overview(words):
        if series["missing"] is None:
            unknown += 1
            continue
        for album in series["missing"]:
            if album.get("volume") is None and not specials:
                continue
            if since is not None and (album.get("seen") or "") < since:
                continue
            rows.append({"series": series["name"], "volume": album.get("volume"), "title": album["title"],
                         "url": album["url"], "seen": album.get("seen"), "series_id": series["id"], "source_id": str(album["source_id"])})
    rows.sort(key=lambda r: (r["series"].lower(), r["volume"] is None, r["volume"] or 0, r["title"]))
    return rows, unknown


def one_line(row: dict) -> str:
    return f"{row['series']} {label(row)}".rstrip()


def render(rows: list[dict], how: str, on: bool = False) -> str:
    """The rows as text: grouped by series (``text``), one line each (``list``), a checklist (``markdown``), ``csv`` or ``json``."""
    if how == "json":
        return json.dumps([{k: row[k] for k in ("series", "volume", "title", "url", "seen")} for row in rows], ensure_ascii=False, indent=2)
    if how == "csv":
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\n")
        writer.writerow(["series", "volume", "title", "url"])
        for row in rows:
            writer.writerow([row["series"], row["volume"] if row["volume"] is not None else "", row["title"], row["url"]])
        return buffer.getvalue().rstrip("\n")
    if how == "list":
        return "\n".join(one_line(row) for row in rows)
    if how == "markdown":
        return "\n".join(f"- [ ] {one_line(row)} ([page]({row['url']}))" for row in rows)
    lines, current = [], None
    for row in rows:
        if row["series"] != current:
            current = row["series"]
            count = sum(1 for other in rows if other["series"] == current)
            lines.append(f"{color.role(current, 'name', on)}  {color.role(f'missing {count}', 'warn', on)}")
        lines.append(f"    {color.role(label(row), 'warn', on)}  {color.role(row['url'], 'path', on)}")
    return "\n".join(lines)


def run(argv: list[str], out=sys.stdout) -> int:
    parser = argparse.ArgumentParser(
        prog="bdnex missing", description=__doc__,
        epilog="The albums of a series come from its page, read when one of its albums is fetched (`bdnex import --fetch`); a series whose "
               "page was never read is only counted at the end. `--new` needs that page to be read again later: a new album is noticed "
               "when its series page is fetched again (`bdnex import --fetch --force`).")
    parser.add_argument("name", nargs="*", help="words of the series name (case and accents ignored); none: every series")
    parser.add_argument("--as", dest="how", choices=FORMATS, default="text",
                        help="the shape of the list: `text` (grouped, with the addresses), `list` (one line each, to paste or print), "
                             "`markdown` (a checklist), `csv`, `json`")
    parser.add_argument("--new", nargs="?", const=60, type=int, metavar="DAYS",
                        help="only the albums that appeared in the last DAYS days (default 60): what a series got since you last looked")
    parser.add_argument("--specials", action="store_true", help="also the albums that have no volume number (hors-séries, specials)")
    args = parser.parse_args(argv)
    settings = context.settings()
    if settings is None:
        return 1
    if not context.has_library(settings, "no series yet."):
        return 1
    with Library.for_settings(settings, readonly=True) as library:
        rows, unknown = gaps(library, args.name, args.specials, args.new)
    if rows:
        print(render(rows, args.how, color.enabled(out) and args.how == "text"), file=out)
    elif args.how in ("text", "list"):
        print("Nothing new." if args.new is not None else "Nothing missing." if args.name or not unknown else "Nothing known to be missing.", file=out)
    if unknown and args.how == "text":
        print(f"\n{unknown} series have no album list yet (`bdnex import --fetch` reads their pages).", file=out)
    return 0
