"""``bdnex wish``: the albums you want and do not have yet."""

from __future__ import annotations

import argparse
import re
import sys
from typing import Optional

from bdnex import wishlist
from bdnex.library import Library
from bdnex.ui import color, context

ACTIONS = ("ls", "add", "rm", "fetch", "covers", "top")
ORIGINS = ("all", "franco-belge", "manga", "comics")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bdnex wish", description=__doc__,
        epilog="A wanted album is a record with no file, marked `wanted` (`bdnex ls attr:wanted` lists them too). When a file is linked to "
               "it, by an import or by hand, the wish is granted and the mark goes by itself. `add` makes the record from the album list, "
               "offline; `fetch` then reads each album's page and downloads its cover (slow: the pages come through your page fetcher); `covers` only downloads the covers "
               "of the pages already read (a plain request: on the web page it is a task of its own, beside the one that reads the pages).")
    parser.add_argument("action", nargs="?", default="ls", choices=ACTIONS,
                        help="ls: the wanted albums (the default); add ALBUM...: wish for albums; rm ALBUM...: take a wish back; fetch: read their pages and download their covers; covers: only the covers; "
                             "top PERIOD: the albums of a bdgest.com Top 5 (--add wishes for them)")
    parser.add_argument("albums", nargs="*", metavar="ALBUM",
                        help="for add: an album's page address or its number on the site; for rm: its number in this library (`ls` shows it); "
                             "for top: a month (09/2026), a year (2026) or the address of a bdgest.com Top 5 page")
    parser.add_argument("--no-covers", action="store_true", help="fetch: read the pages only (the covers are the `covers` action)")
    parser.add_argument("--origin", choices=ORIGINS, default="all", help="top: the readers' list of this origin (the year page is asked for it too)")
    parser.add_argument("--only", choices=("readers", "editorial"), help="top: only the readers' favourites, or only the albums the editors reviewed (a month)")
    parser.add_argument("--add", action="store_true", help="top: wish for the albums that are neither in the library nor wished yet (without it, only list them)")
    parser.add_argument("--refresh", action="store_true", help="top: ask the site again, even if the library keeps the page")
    parser.add_argument("--limit", type=int, metavar="N", help="top: the first N albums of each list")
    return parser


def run(argv: list[str], out=sys.stdout, prompter=None, still_reading=None) -> int:
    """``still_reading``: for the web page's covers task, a function that says whether pages are still being read by another task (see ``wishlist.fetch_covers``)."""
    return execute(build_parser().parse_args(argv), out=out, prompter=prompter, still_reading=still_reading)


def execute(args: argparse.Namespace, out=sys.stdout, prompter=None, still_reading=None) -> int:
    """``wish`` with its options already read (the web page's tasks call this)."""
    parser = build_parser()
    settings = context.settings()
    if settings is None:
        return 1
    on = color.enabled(out)
    if args.action in ("add", "rm") and not args.albums:
        parser.error(f"{args.action} needs at least one album")
    if args.action in ("ls", "fetch", "covers") and args.albums:
        parser.error(f"{args.action} takes no album")
    if args.action == "top" and len(args.albums) != 1:
        parser.error("top needs one period: a month (09/2026), a year (2026) or the address of a bdgest.com Top 5 page")
    with Library.for_settings(settings, readonly=args.action == "ls") as library:
        if args.action == "ls":
            found = wishlist.rows(library)
            if not found:
                print("Nothing wanted yet: `bdnex wish add ADDRESS` (or the Wishlist page of `bdnex serve`).", file=out)
                return 0
            for row in found:
                note = "" if row["read"] else color.role("  (page not read yet)", "hint", on)
                print(f"{row['album_id']:>6}  {color.role(row['label'], 'name', on)}  {color.role(row['added'], 'hint', on)}{note}", file=out)
            return 0
        source = _source(settings, library, needs_list=args.action != "top")
        if source is None:
            return 1
        if args.action == "top":
            return _top(library, settings, source, args, out)
        if args.action == "add":
            return _add(library, source, args.albums, out)
        if args.action == "rm":
            return _rm(library, args.albums, out)
        if args.action == "covers":
            done = wishlist.fetch_covers(library, settings, source, say=lambda line: print(line, file=out), keep_going=still_reading)
            print(f"{done['covers']} cover(s) downloaded" + (f", {done['failed']} not available (run it again later)" if done["failed"] else ""), file=out)
            return 0
        done = wishlist.fetch(library, settings, source, say=lambda line: print(line, file=out), covers=not args.no_covers)
        print(f"{done['read']} page(s) read" + ("" if args.no_covers else f", {done['covers']} cover(s) downloaded") + (f", {done['failed']} page(s) not available (run it again later)" if done["failed"] else ""),
              file=out)
        return 0 if not done["failed"] else 1


def _source(settings, library, needs_list: bool = True):
    from bdnex.importer.registry import UnknownSource, create_source

    try:
        source = create_source(settings.source, library, settings)
    except UnknownSource as err:
        print(err, file=sys.stderr)
        return None
    if needs_list and not source.is_ready():
        print("The album list is not downloaded yet: `bdnex init` first.", file=sys.stderr)
        return None
    return source


def _add(library, source, texts: list[str], out) -> int:
    code = 0
    for text in texts:
        try:
            made = wishlist.add(library, source, text)
        except wishlist.Refused as err:
            print(f"{text}: {err}", file=sys.stderr)
            code = 1
            continue
        print(f"{'already wanted' if made['already'] else 'wanted'}: {made['label']}", file=out)
    return code


def _rm(library, texts: list[str], out) -> int:
    code = 0
    for text in texts:
        if not text.isdigit() or not wishlist.remove(library, int(text)):
            print(f"{text}: not a wanted album (`bdnex wish` lists them with their number)", file=sys.stderr)
            code = 1
            continue
        print(f"removed {text}", file=out)
    return code


def _period(text: str) -> Optional[dict]:
    """``09/2026`` a month, ``2026`` a year, or the address of a Top 5 page (any spelling)."""
    from bdnex.importer import bdgest

    found = re.fullmatch(r"(\d{1,2})/(\d{4})", text.strip())
    try:
        if found:
            return bdgest.recognise(bdgest.month_url(int(found[2]), int(found[1])))
        if re.fullmatch(r"\d{4}", text.strip()):
            return {"kind": "year", "year": int(text), "origin": 0, "url": ""}  # (the origin is a command option: the address is built below)
    except ValueError:
        return None
    return bdgest.recognise(text)


def _top(library, settings, source, args, out) -> int:
    """The albums of a bdgest.com Top 5, each marked new, wished or owned; ``--add`` wishes for the new ones."""
    from bdnex.importer import bdgest
    from bdnex.importer.bedetheque.bedetheque import BlockedError

    found = _period(args.albums[0])
    if found is None:
        print(f"{args.albums[0]!r} is not a month (09/2026), a year (2026) or the address of a bdgest.com Top 5 page", file=sys.stderr)
        return 2
    if found["kind"] == "year" and not found["url"]:
        found["origin"] = ORIGINS.index(args.origin)
        found["url"] = bdgest.year_url(found["year"], found["origin"])
    try:
        page, fetched, kept = bdgest.create(library, settings).page(found["url"], found["kind"], recache=args.refresh)
    except (bdgest.NotATopPage, BlockedError, OSError, ValueError) as err:
        print(f"{found['url']}: {err}", file=sys.stderr)
        return 1
    wanted = args.origin if found["kind"] == "month" else "all"
    lists = [one for one in page["lists"] if (one["id"] == "editorial" and args.only != "readers")
             or (one["id"] != "editorial" and args.only != "editorial" and one["id"] == ("readers" if wanted == "all" else f"readers-{wanted}"))
             or one["id"] == "year"]
    print(f"{page['title']} ({found['url']}): " + ("kept in the library" + (f" since {fetched[:10]}" if fetched else "") if kept else "read from the site, now kept in the library"), file=out)
    seen: set[str] = set()
    code = 0
    for one in lists:
        print(f"\n{one['label']}", file=out)
        for item in one["items"][:args.limit]:
            state = wishlist.state_of(library, item["album_id"])
            score = f"{item['votes']} votes" if item.get("votes") is not None else ""
            print(f"  {str(item.get('rank') or ''):>3}  {item['label']}  {score}  {'' if state == 'new' else '[' + state + ']'}".rstrip(), file=out)
            if args.add and state == "new" and item["album_id"] not in seen:
                seen.add(item["album_id"])
                try:
                    wishlist.add(library, source, item["url"], origin=item.get("origin") or one.get("origin"))
                except wishlist.Refused as err:
                    print(f"      not added: {err}", file=sys.stderr)
                    code = 1
    if args.add:
        print(f"\n{len(seen)} album(s) wished for; `bdnex wish fetch` reads their pages.", file=out)
    return code
