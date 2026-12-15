"""``bdnex author``: what you have and what you lack of one author (their page on the site lists their series)."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Optional

from bdnex.library import Library, authors
from bdnex.ui import color, context

STATE_WORDS = {"complete": "complete", "missing": "missing {missing}", "unread": "volumes not read yet", "absent": "not in your library"}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bdnex author", description=__doc__,
        epilog="The author's page on the site lists their series; for each one you have something of, what is missing comes from the series' own page "
               "(the same numbers as `bdnex series`). `--read` fetches the author's page once and keeps it in the library (slow: it reaches the site "
               "through your page fetcher); without it only a page already read is used. The library must know the author's id on the site: it comes "
               "from the credits of an album page, so a name that only came from a file's tags has none.")
    parser.add_argument("name", nargs="*", help="words of the name (case and accents do not matter), as `Lepage` or `emmanuel lepage`")
    parser.add_argument("--id", type=int, metavar="N", help="the person's number in this library (the People page and `--json` show it), when a name fits several")
    parser.add_argument("--read", action="store_true", help="fetch the author's page if it was not read yet")
    parser.add_argument("--refresh", action="store_true", help="fetch the author's page again, even if it was read (implies --read)")
    parser.add_argument("--series", type=int, metavar="N", help="with --read: read the page of this series of the author's bibliography (its number on the site) instead, to see its volumes")
    parser.add_argument("--all", action="store_true", help="also list the series you have nothing of, the other languages and the documents (by default: the main French series)")
    parser.add_argument("--json", action="store_true", help="print everything as JSON")
    return parser


def run(argv: list[str], out=None) -> int:
    return execute(build_parser().parse_args(argv), out=out)


def execute(args: argparse.Namespace, out=None) -> int:
    """``author`` with its options already read (the web page's tasks call this)."""
    out = out or sys.stdout
    parser = build_parser()
    settings = context.settings()
    if settings is None:
        return 1
    if not args.name and args.id is None:
        parser.error("give a name, or --id")
    on = color.enabled(out)
    if not context.has_library(settings, "nothing to look up"):
        return 1
    with Library.for_settings(settings, readonly=not (args.read or args.refresh)) as library:
        person = _person(library, args, out)
        if person is None:
            return 2
        if args.read or args.refresh:
            code = read_page(library, settings, person, refresh=args.refresh, say=lambda line: print(line, file=sys.stderr), series=args.series)
            if code:
                return code
        found = authors.overview(library, person)
    if args.json:
        print(json.dumps(found, ensure_ascii=False, indent=2, default=str), file=out)
        return 0
    _show(found, args.all, out, on)
    return 0


def read_page(library: Library, settings, person_id: int, refresh: bool = False, say=print, series: Optional[int] = None) -> int:
    """Fetch and keep the author's page, or with ``series`` the page of one series of it (``0``: done or already there; ``1``: no id on the site, or the
    page did not come)."""
    from bdnex.importer.registry import UnknownSource, create_source

    url = authors.address(library, person_id)
    if url is None:
        say("The library does not know this author's id on the site (their name did not come from an album page): nothing to read.")
        return 1
    if series is not None:
        return _read_series(library, settings, person_id, series, say)
    if not refresh and authors.stored_page(library, person_id) is not None:
        return 0
    try:
        source = create_source(settings.source, library, settings)
    except UnknownSource as err:
        say(str(err))
        return 1
    if not hasattr(source, "author_page"):
        say(f"The source {settings.source!r} has no author pages.")
        return 1
    say(f"Reading {url}")
    try:
        page = source.author_page(url, refresh=refresh)
    except source.fetch_errors as err:
        say(f"The page is not available: {err}")
        return 1
    say(f"{page['name']}: {len(page['series'])} series")
    return 0


def _read_series(library: Library, settings, person_id: int, series: int, say) -> int:
    """Fetch and keep the page of one series listed on the author's page (never another address: the address comes from the stored author page)."""
    from bdnex.importer.registry import UnknownSource, create_source

    page = authors.stored_page(library, person_id)
    listed = {s["id"]: s for s in (page or {}).get("series", [])}
    if series not in listed:
        say(f"Series {series} is not on this author's page (read their page first).")
        return 1
    try:
        source = create_source(settings.source, library, settings)
    except UnknownSource as err:
        say(str(err))
        return 1
    if not hasattr(source, "series_albums"):
        say(f"The source {settings.source!r} has no series pages to read.")
        return 1
    say(f"Reading {listed[series]['url']}")
    try:
        albums = source.series_albums(listed[series]["url"])
    except source.fetch_errors as err:
        say(f"The page is not available: {err}")
        return 1
    say(f"{listed[series]['name']}: {len(albums)} album(s)")
    return 0


def _person(library: Library, args, out) -> Optional[int]:
    if args.id is not None:
        return args.id if library.conn.execute("SELECT 1 FROM people WHERE id = ?", (args.id,)).fetchone() else _none(f"no person {args.id}")
    found = library.people_summary(" ".join(args.name), limit=20)["items"]
    if not found:
        return _none(f"no author fits {' '.join(args.name)!r}")
    exact = [p for p in found if " ".join(args.name).lower() in (p["name"].lower(), *(a.lower() for a in p["also"]))]
    if len(exact) == 1 or len(found) == 1:
        return (exact or found)[0]["id"]
    print("Several authors fit, pick one with --id:", file=sys.stderr)
    for p in found:
        print(f"  {p['id']:>6}  {p['name']}  ({p['albums']} album(s)" + (f", site id {p['bedetheque_id']}" if p["bedetheque_id"] else ", no site id") + ")", file=out)
    return None


def _none(text: str) -> None:
    print(text, file=sys.stderr)
    return None


def _show(found: dict[str, Any], everything: bool, out, on: bool) -> None:
    print(color.role(found["name"], "name", on) + (f"   (site id {found['bedetheque_id']})" if found["bedetheque_id"] else "   (no id on the site)"), file=out)
    if found["owned"]:
        print("You have: " + ", ".join(f"{n} as {role.lower()}" for role, n in found["owned"].items()), file=out)
    if found["page"] is None:
        print(color.role("Their page on the site was not read yet: `bdnex author --read ...`." if found["can_read"]
                         else "The library has no id for this author on the site: nothing to read.", "note", on), file=out)
        return
    page = found["page"]
    print(color.role(f"Page read {page['fetched'] or '?'}" + (f" · {page['activity']}" if page["activity"] else ""), "note", on), file=out)
    rows = [s for s in found["series"] if everything or (s["group"] == "main" and s["child_of"] is None and s["language"] == "fr")]
    for s in sorted(rows, key=lambda r: (r["state"] == "complete", r["state"] == "absent", -(r["missing"] or 0), r["name"].lower())):
        word = STATE_WORDS[s["state"]].format(missing=s["missing"])
        role = {"complete": "good", "missing": "warn", "unread": "note", "absent": "note"}[s["state"]]
        years = f"{s['from'] or '?'}–{s['to'] or ''}"
        print(f"  {color.role(word, role, on):<30}  {s['name']}  ({years}; {', '.join(r.lower() for r in s['roles']) or '-'})", file=out)
    sm = found["summary"]
    print(f"{sm['series']} main series: {sm['complete']} complete, {sm['missing']} missing volumes ({sm['volumes_missing']} in all), "
          f"{sm['unread']} to read, {sm['absent']} not in your library", file=out)
