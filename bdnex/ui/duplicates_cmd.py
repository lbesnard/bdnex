"""``bdnex duplicates``: the same book in several files."""

from __future__ import annotations

import argparse
import sys

from bdnex.formatting import human_size
from bdnex.library import Library, dupes
from bdnex.library.health import duplicates
from bdnex.ui import color, context, results
from bdnex.ui.output import add_pretend, add_workers, progress


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bdnex duplicates", description=__doc__,
        epilog="Groups files with the same content, several files for one album (not marked as spare versions), and "
               "files whose first page looks alike. It only reports: `bdnex import` asks what to do about a duplicate "
               "when it meets one, and `bdnex trash` holds what was replaced. The web page (`bdnex serve`, Duplicates) is where you decide them.")
    parser.add_argument("--covers", action="store_true",
                        help="also compare the first pages of every file (reads each file once; slow on a big library)")
    add_workers(parser, "files read with --covers")
    parser.add_argument("--editions", action="store_true",
                        help="also list files you chose different editions for (the original and a reprint of one album): they are two books, "
                             "so they are left out by default")
    parser.add_argument("--ai", action="store_true",
                        help="ask the language model of the `ai` section of the configuration (Claude or OpenAI) which groups are copies of one book, so that the best file can be "
                             "kept and the others trashed. Only for files of one album with the same cover, which bdnex compares itself; when the names or the tags disagree, the group is left for you. "
                             "It changes no file: the answers are kept, for you to look at. Only names, tags and sizes are sent to the provider")
    parser.add_argument("--apply", action="store_true", help="with --ai: do what the kept answers say (the best file stays, its copies go to the trash); the AI is not asked, nothing is paid")
    parser.add_argument("--again", action="store_true", help="with --ai: also the groups it was already asked about")
    add_pretend(parser, "be asked about and what it costs (with --ai), or go to the trash (with --ai --apply)")
    return parser


def run(argv: list[str], out=sys.stdout) -> int:
    return execute(build_parser().parse_args(argv), out=out)


def execute(args: argparse.Namespace, out=sys.stdout) -> int:
    """``duplicates`` with its options already read (the web page's tasks call this)."""
    if not args.ai and (args.apply or args.again or args.pretend):
        print("--apply, --again and -n go with --ai.", file=sys.stderr)
        return 2
    if args.apply and args.again:
        print("--apply does what the AI said: it does not go with --again.", file=sys.stderr)
        return 2
    settings = context.settings()
    if settings is None:
        return 1
    if args.ai:
        from bdnex.ui.duplicates_ai import run_ai

        return run_ai(args, settings, out)

    on = color.enabled(out)
    with Library.for_settings(settings, readonly=not args.covers) as library:
        from bdnex.parallel import workers_for

        configured = settings.import_.workers if args.workers is None else args.workers
        groups = duplicates(library, compute_covers=args.covers, progress=progress if args.covers else None,
                            workers=workers_for(configured), fit_memory=configured == 0)
        if not args.editions:
            groups = dupes.separate_editions(library, groups)
        for group in groups:
            lines = [f"{row['format']:<4} {row['page_count'] or '?':>4} pages  {human_size(row['size']):>9}  "
                     f"{row['path']}{'  (spare)' if row.get('spare') else ''}" for row in group["files"]]
            print(results.block("", group["why"], lines, on, "group"), file=out)
    wasted = sum(sum(f["size"] for f in g["files"]) - max(f["size"] for f in g["files"]) for g in groups if g["why"] == "identical content")
    print(f"\n{len(groups)} group(s) of files that look like the same book."
          + (f" Identical copies take {human_size(wasted)} too much." if wasted else "")
          + ("" if args.covers else " (`--covers` also compares first pages.)"), file=out)
    return 0
