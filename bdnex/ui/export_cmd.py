"""``bdnex export``: a .tar.gz to give to someone else, with the albums' information bdnex downloaded and nothing about your collection."""

from __future__ import annotations

import argparse
import os
import sys

from bdnex.formatting import human_size
from bdnex.library import export
from bdnex.library.database import SchemaTooNewError
from bdnex.ui import color, context, results
from bdnex.ui.output import add_pretend


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bdnex export", description=__doc__,
        epilog="In the file: the album list, the album and series pages and the covers that were downloaded from Bédéthèque, so that someone "
               "else can import their comics without fetching them. Not in it: your files and their paths, your albums, edits, marks, wishlist, "
               "history, settings, keys, or the pictures of your files' pages. Your library is only read. The pages you downloaded are mostly "
               "those of albums you own, so the file does hint at what you have.")
    parser.add_argument("file", metavar="FILE.tar.gz", help="the file to make (a file that exists is not written over)")
    parser.add_argument("--no-covers", action="store_true", help="leave the covers out: a smaller file, but whoever uses it downloads them as they import")
    add_pretend(parser, "be in it")
    return parser


def run(argv: list[str], out=sys.stdout) -> int:
    return execute(build_parser().parse_args(argv), out=out)


def execute(args: argparse.Namespace, out=sys.stdout) -> int:
    settings = context.settings(doing="nothing to export.")
    if settings is None or not context.has_library(settings, "nothing to export."):
        return 1
    on = color.enabled(out)
    dest = os.path.abspath(os.path.expanduser(args.file))
    if not dest.lower().endswith((".tar.gz", ".tgz")):
        print(f"{args.file}: give the file a name that ends in .tar.gz", file=sys.stderr)
        return 2
    if os.path.lexists(dest):
        print(results.head("failed", f"{dest} exists already: nothing was written. Give another name.", on), file=out)
        return 1
    covers = not args.no_covers
    try:
        found = export.look(settings, covers)
    except SchemaTooNewError as err:
        print(results.head("failed", str(err), on), file=out)
        return 1
    what = f"{found.albums} album pages, {found.series} series pages" + (f", {found.covers} covers ({human_size(found.cover_bytes)})" if covers else ", no covers")
    if args.pretend:
        print(f"Would be in {dest}: the album list, {what}.", file=out)
        return 0
    try:
        export.write(settings, dest, covers=covers, say=lambda text: print(text, file=out, flush=True))
    except OSError as err:
        print(results.head("failed", f"not exported: {err}", on), file=out)
        return 1
    print(results.head("done", f"{dest}  ({human_size(os.path.getsize(dest))}): the album list, {what}", on), file=out)
    return 0
