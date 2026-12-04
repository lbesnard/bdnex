"""``bdnex series``: what you have of each series, and what is missing."""

from __future__ import annotations

import argparse
import json
import sys

from bdnex.library import Library
from bdnex.ui import context


def label(album: dict) -> str:
    number = f"T{album['volume']:02d}" if album.get("volume") is not None else "special"
    return f"{number}  {album['title']}".rstrip()


def details(extra: dict) -> list[str]:
    """What the series page said, one line each: the normalised values it has."""
    lines = []
    for key, name in (("genres", "genres"), ("status", "status"), ("origin", "origin"), ("language", "language")):
        value = extra.get(key)
        if value:
            lines.append(f"{name}: {', '.join(value) if isinstance(value, list) else value}")
    if extra.get("rating"):
        votes = f" ({extra['rating_count']} votes)" if extra.get("rating_count") else ""
        lines.append(f"rating: {extra['rating']}{votes}")
    return lines


def _set_complete(args, out) -> int:
    """``--complete`` / ``--not-complete``: only when the words name exactly one series (a loose word must never mark several)."""
    if args.complete and args.not_complete:
        print("--complete and --not-complete together: choose one", file=sys.stderr)
        return 2
    if not args.name:
        print("Give the words of the series name: `bdnex series nains --complete`", file=sys.stderr)
        return 2
    settings = context.settings()
    if settings is None:
        return 1
    with Library.for_settings(settings) as library:
        rows = library.series_overview(args.name)
        if len(rows) != 1:
            print(("No series with that name." if not rows else f"{len(rows)} series match, give more of the name: " + ", ".join(r["name"] for r in rows[:8])), file=sys.stderr)
            return 1
        library.set_series_complete(rows[0]["id"], args.complete)
    print(f"{rows[0]['name']}: " + ("complete (by you)" if args.complete else "not marked complete any more"), file=out)
    return 0


def run(argv: list[str], out=sys.stdout) -> int:
    parser = argparse.ArgumentParser(
        prog="bdnex series", description=__doc__,
        epilog="The albums a series has come from its page, read when one of its albums is fetched "
               "(`bdnex import --fetch`). Until then only what you own is known.")
    parser.add_argument("name", nargs="*", help="words of the series name (case and accents ignored)")
    parser.add_argument("--missing", action="store_true", help="only the series that lack albums")
    parser.add_argument("-l", "--long", action="store_true", help="list the missing albums, with their address")
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    parser.add_argument("--complete", action="store_true", help="say that the ONE series the words name is complete: nothing is missing from it, whatever the site lists")
    parser.add_argument("--not-complete", action="store_true", help="take that back")
    args = parser.parse_args(argv)
    if args.complete or args.not_complete:
        return _set_complete(args, out)
    settings = context.settings()
    if settings is None:
        return 1

    if not context.has_library(settings, "no series yet."):
        return 1
    with Library.for_settings(settings, readonly=True) as library:
        rows = library.series_overview(args.name)
    if args.missing:
        rows = [r for r in rows if r["missing"]]
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2), file=out)
        return 0
    from bdnex.ui import color

    on = color.enabled(out)
    for row in rows:
        if row["known"] is None:
            print(f"{color.role(row['name'], 'name', on)}  {row['owned']} album(s)  "
                  + color.role("(the series' own album list is not known yet)", "note", on), file=out)
            if args.long:
                for line in details(row["extra"]):
                    print(f"    {color.role(line, 'note', on)}", file=out)
            continue
        missing = row["missing"]
        state = color.role(f"missing {len(missing)}", "warn", on) if missing else color.role("complete", "good", on)
        print(f"{color.role(row['name'], 'name', on)}  {row['owned']} of {row['known']} albums  ·  {state}", file=out)
        if args.long:
            for line in details(row["extra"]):
                print(f"    {color.role(line, 'note', on)}", file=out)
            for album in missing:
                print(f"    {color.role(label(album), 'warn', on)}  {color.role(album['url'], 'path', on)}", file=out)
    if not rows:
        print("No series." if not args.name else "No series with that name.", file=out)
    return 0
