"""``bdnex wish``: the albums you want and do not have yet."""

from __future__ import annotations

import argparse
import sys

from bdnex import wishlist
from bdnex.library import Library
from bdnex.ui import color, context

ACTIONS = ("ls", "add", "rm", "fetch")


def run(argv: list[str], out=sys.stdout, prompter=None) -> int:
    parser = argparse.ArgumentParser(
        prog="bdnex wish", description=__doc__,
        epilog="A wanted album is a record with no file, marked `wanted` (`bdnex ls attr:wanted` lists them too). When a file is linked to "
               "it, by an import or by hand, the wish is granted and the mark goes by itself. `add` makes the record from the album list, "
               "offline; `fetch` then reads each album's page and downloads its cover (slow: the pages come through your page fetcher).")
    parser.add_argument("action", nargs="?", default="ls", choices=ACTIONS,
                        help="ls: the wanted albums (the default); add ALBUM...: wish for albums; rm ALBUM...: take a wish back; fetch: read their pages")
    parser.add_argument("albums", nargs="*", metavar="ALBUM",
                        help="for add: an album's page address or its number on the site; for rm: its number in this library (`ls` shows it)")
    args = parser.parse_args(argv)
    settings = context.settings()
    if settings is None:
        return 1
    on = color.enabled(out)
    if args.action in ("add", "rm") and not args.albums:
        parser.error(f"{args.action} needs at least one album")
    if args.action in ("ls", "fetch") and args.albums:
        parser.error(f"{args.action} takes no album")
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
        source = _source(settings, library)
        if source is None:
            return 1
        if args.action == "add":
            return _add(library, source, args.albums, out)
        if args.action == "rm":
            return _rm(library, args.albums, out)
        done = wishlist.fetch(library, settings, source, say=lambda line: print(line, file=out))
        print(f"{done['read']} page(s) read, {done['covers']} cover(s) downloaded" + (f", {done['failed']} page(s) not available (run it again later)" if done["failed"] else ""),
              file=out)
        return 0 if not done["failed"] else 1


def _source(settings, library):
    from bdnex.importer.registry import UnknownSource, create_source

    try:
        source = create_source(settings.source, library, settings)
    except UnknownSource as err:
        print(err, file=sys.stderr)
        return None
    if not source.is_ready():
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
