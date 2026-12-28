"""``bdnex check``: is the library consistent with itself and with the disk?"""

from __future__ import annotations

import argparse
import contextlib
import os
import shutil
import sys
import time

from bdnex import formatting
from bdnex.library import Library
from bdnex.library.query import QueryError
from bdnex.library.health import GROUPS, check, fix
from bdnex.ui import color, context, results
from bdnex.ui.output import add_workers


class _Ticker:
    """How far the measuring is: on a terminal a bar with the time left and, under it, the files being read now (redrawn in place);
    in a pipe or a log a plain line every few seconds."""

    EVERY = 3.0
    WIDTH = 30

    def __init__(self, out, total: int, clock=time.monotonic):
        self.out, self.total, self.clock = out, total, clock
        self.start = self.last = clock()
        self.live = hasattr(out, "isatty") and out.isatty()
        self.drawn = 0  # lines of the block on the screen

    def summary(self, number: int, total: int) -> str:
        elapsed = self.clock() - self.start
        left = (total - number) * elapsed / number if number and elapsed else None
        rate = f"{number / elapsed:.1f} files/s" if number and elapsed else "starting"
        eta = f", about {formatting.human_duration(left)} left" if left is not None else ""
        return f"{number}/{total} ({number * 100 // total}%), {rate}{eta}"

    def __call__(self, number: int, total: int, current: list) -> None:
        now = self.clock()
        if self.live:
            if number != total and number and now - self.last < 0.2:
                return
        elif number == 0 or (number != total and now - self.last < self.EVERY):
            return
        self.last = now
        if not self.live:
            print("  " + self.summary(number, total), file=self.out, flush=True)
            return
        width = shutil.get_terminal_size((100, 20)).columns - 4
        filled = self.WIDTH * number // total
        lines = [f"  [{'#' * filled}{'.' * (self.WIDTH - filled)}] {self.summary(number, total)}"]
        lines += [f"    {os.path.basename(str(row['path']))}"[:width] for row in current] if number != total else []
        if self.drawn:
            print(f"\x1b[{self.drawn}A", end="", file=self.out)
        for line in lines:
            print("\r\x1b[K" + line, file=self.out)
        for _ in range(self.drawn - len(lines)):  # the block shrank at the end: clear what is left of it
            print("\r\x1b[K", file=self.out)
        if self.drawn > len(lines):
            print(f"\x1b[{self.drawn - len(lines)}A", end="", file=self.out)
        self.drawn = len(lines)
        self.out.flush()


def _quality(args, settings, out) -> int:
    """``--quality``: the dpi of the files that have none yet (or all of them, with ``--again``), several files at once."""
    from bdnex import quality
    from bdnex.library import quality_scan
    from bdnex.library.query import QueryError
    from bdnex.organizer.organizer import auto_workers

    on = color.enabled(out)
    with Library.for_settings(settings) as library:
        try:
            rows = quality_scan.pending(library, args.query, args.again)
        except QueryError as err:
            return context.bad_query(err)
        if not rows:
            print(color.paint("Every file has its resolution already" + ("" if args.again else " (`--again` measures them again)") + ".", "green", on), file=out)
            return 0
        workers = (args.workers if args.workers is not None else settings.write.workers) or auto_workers(rows)
        print(f"Measuring {len(rows)} file(s), {workers} at a time (page height {settings.quality.page_height_in} in for a CBZ / CBR)...", file=out, flush=True)
        counts = quality_scan.measure_rows(
            library, rows, workers, settings.quality.page_height_in, progress=_Ticker(out, len(rows)))
    for name, _, text in quality.TIERS:
        print(f"{counts.get(name, 0):>7}  {name}  ({text})", file=out)
    if counts.get(quality.NOT_MEASURED):
        print(f"{counts[quality.NOT_MEASURED]:>7}  {quality.NOT_MEASURED}  (no pictures to measure: drawn with vectors, or unreadable)", file=out)
    print(color.hints("`bdnex ls --files dpi:..120` lists the soft ones.", on), file=out)
    return 0


def _inherit(args, settings, out) -> int:
    """``--inherit``: what a new volume could take from its series (and where the series disagree); ``--fix`` asks per series."""
    from bdnex.library import inherit
    from bdnex.ui import inheriting
    from bdnex.ui.prompts import can_ask, new_prompter

    on = color.enabled(out)
    with Library.for_settings(settings, readonly=not args.fix) as library:
        proposals, conflicts = inherit.find(library)
        if not proposals and not conflicts:
            print(color.paint("Every album has what the rest of its series has.", "green", on), file=out)
            return 0
        if not args.fix:
            inheriting.show(library, proposals, conflicts, out, on)
            print("\n`bdnex check --inherit --fix` asks, series by series.", file=out)
            return 1
        if not can_ask():
            print("--fix asks a question for each series: run it in a terminal.", file=sys.stderr)
            return 2
        for c in conflicts:
            print(results.head("check", inheriting.conflict_line(c), on, "problem"), file=out)
        prompter = new_prompter()
        for p in proposals:
            if prompter.confirm(inheriting.question(p), default=True):
                inherit.apply(library, p)
                print(results.head("inherited", f"{p.series}: {p.field} \"{p.value}\" for {len(p.album_ids)} album(s)", on, "fixed"), file=out)
            else:
                inherit.decline(library, p)
    return 1 if conflicts else 0


def _editions(args, settings, out) -> int:
    """``--editions``: for the files whose album has several editions, the one the file's cover looks like (the covers on disk: nothing is
    downloaded unless ``--fetch``); ``--fix`` records the clear ones."""
    from bdnex.library import editions, journal

    on = color.enabled(out)
    with Library.for_settings(settings, readonly=not (args.fix or args.fetch)) as library:
        if args.fetch:  # the covers of the editions that are not on disk, a plain request each (this reaches the site)
            from bdnex.importer.registry import create_source

            source = create_source(settings.source, library, settings)
            albums = {}
            for found in editions.scan(library, settings, args.query):
                albums[found.album["id"]] = found
            print(f"Downloading the covers of {len(albums)} album(s) with several editions...", file=out, flush=True)
            for number, found in enumerate(albums.values(), start=1):
                saved = editions.download_covers(settings, source, found.album, found.options)
                if saved:
                    print(f"  [{number}/{len(albums)}] {found.album['title']}: {saved} cover(s)", file=out, flush=True)
        chosen = unclear = wrong = nocover = already = total = freed = switched = yours = 0
        with journal.record(library, "Editions by cover") if args.fix else contextlib.nullcontext():
            for found in editions.scan(library, settings, args.query):
                total += 1
                name = os.path.basename(found.row["path"])
                if found.row.get("edition"):
                    already += 1
                    if editions.is_another_book(library, found.row):  # chosen earlier, and still a "spare version" of an edition it is not
                        freed += 1
                        if args.fix:
                            library.set_file_fields(found.row["path"], spare=0)
                        print(results.head("fixed" if args.fix else "to inherit", f"{name}: edition {editions.name(editions.find(found.options, found.row['edition']) or {})} "
                                           f"is another book, {'no longer' if args.fix else 'would stop being'} a spare version", on), file=out)
                    better = editions.closer(found) if args.recheck else None
                    if better is None:
                        continue
                    if editions.BY_HAND in library.attrs_of("file", found.row["id"]):
                        yours += 1
                        continue
                    switched += 1
                    had = next(r for r in found.ranked if str(r.edition["id"]) == str(found.row["edition"]))
                    what = f"{name}: edition {editions.name(had.edition)} (cover {had.score:.0f}%) -> {editions.name(better.edition)} (cover {better.score:.0f}%)"
                    if args.fix:
                        editions.choose(library, found.row["path"], str(better.edition["id"]))
                    print(results.head("fixed" if args.fix else "to inherit", what, on), file=out)
                    continue
                if not any(r.score is not None for r in found.ranked):
                    nocover += 1
                    continue
                if found.best is None:
                    unclear += 1
                    top = ", ".join(f"{editions.name(r.edition)} {r.score:.0f}%" for r in found.ranked[:3] if r.score is not None)
                    first = editions.closest(found.ranked, found.options[0])
                    wrong += first is not None
                    says = "not the original, and no reprint stands out" if first else "no edition stands out"
                    print(results.head("check", f"{name}: {says} ({top})", on, "problem"), file=out)
                    continue
                chosen += 1
                what = f"{editions.name(found.best.edition)} (cover {found.best.score:.0f}%)"
                if args.fix:
                    editions.choose(library, found.row["path"], str(found.best.edition["id"]))
                    print(results.head("fixed", f"{name}: edition {what}", on), file=out)
                else:
                    print(results.head("to inherit", f"{name}: edition {what}", on), file=out)
    if not total:
        print(color.paint("No file belongs to an album with several editions.", "green", on), file=out)
        return 0
    parts = [(f"{total} file(s) on albums with several editions", "note"), (f"{already} already chosen", "already"),
             (f"{chosen} {'chosen' if args.fix else 'could be chosen by cover'}", "fixed" if args.fix else "to inherit"),
             (f"{unclear} where the cover does not tell them apart", "problem"), (f"{nocover} with no edition cover downloaded", "note")]
    if args.recheck:
        parts.insert(2, (f"{switched} {'changed' if args.fix else 'to change'} to an edition whose cover is clearly closer", "fixed" if args.fix else "to inherit"))
        if yours:
            parts.insert(3, (f"{yours} you chose yourself, left as they are", "note"))
    if wrong:
        parts.insert(4 if not args.recheck else 5, (f"{wrong} of these are surely not the original: choose the edition on the file's card", "problem"))
    if freed:
        parts.insert(2, (f"{freed} spare version(s) that are another edition {'freed' if args.fix else 'to free'}", "fixed" if args.fix else "to inherit"))
    print(results.footer(parts, on), file=out)
    if nocover and not args.fetch:
        print(color.hints("`bdnex check --editions --fetch` downloads the covers (it reaches the site); the web page does it for one album.", on), file=out)
    if (chosen or freed or switched) and not args.fix:
        print(color.hints("`bdnex check --editions --fix` records them (one step for `bdnex review`'s `z` and the page's Undo).", on), file=out)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bdnex check", description=__doc__,
        epilog="Looks at the database (integrity, links between tables), at the files it points to (missing, changed), "
               "at covers, the trash and leftovers of interrupted writes. Nothing is changed unless you add --fix, "
               "which only settles what is safe: empty series, dead trash records, covers that are gone, temporary files "
               "(and, with --matches, flags the doubtful matches for `bdnex review`).")
    parser.add_argument("--matches", action="store_true",
                        help="also weigh every match against its album's page (the file's own tags, volume, year, authors, "
                             "its folder) and list the ones that look wrong; with --fix they are flagged for `bdnex review`")
    parser.add_argument("--fix", action="store_true",
                        help="apply the fixes listed as [fixable]: remove empty series and dead trash records, forget cover "
                             "records whose file is gone, move covers into the per-album layout; with --matches, also flag "
                             "doubtful matches for `bdnex review`")
    parser.add_argument("--only", action="append", choices=list(GROUPS), metavar="GROUP",
                        help="look at one group of checks only (repeat it for more): " + "; ".join(f"{name}: {title.lower()}" for name, (title, _) in GROUPS.items())
                             + ". The web page's Health page runs them one at a time too; without it everything is checked")
    parser.add_argument("--quality", action="store_true",
                        help="measure how sharp the files are (dpi: a PDF's own, a CBZ / CBR's estimated from its page height, `quality.page_height_in`) "
                             "and store it; new files are measured when they are imported, this fills in the ones that are already in the library "
                             "(only the ones with no number yet unless --again); a query limits the files")
    parser.add_argument("--inherit", action="store_true",
                        help="list the albums that lack a collection, cycle or category the other albums of their series have (you set it by hand on "
                             "those: a new volume does not get it by itself), and the series whose albums hold several values (nothing is chosen "
                             "for those: check them by hand); with --fix, ask for each series whether to use it")
    parser.add_argument("--editions", action="store_true",
                        help="for the files whose album has several editions (the original and its reprints, each with its own cover, ISBN and page count), "
                             "the edition the file's cover looks like, from the covers on disk; with --fix, record the clear ones (a file is never "
                             "changed otherwise: the cover has to stand out from the other editions'); a query limits the files")
    parser.add_argument("--fetch", action="store_true",
                        help="with --editions: first download the covers of those editions that are not on disk (a plain request each; this reaches the site)")
    parser.add_argument("--recheck", action="store_true",
                        help="with --editions: also look again at the files that already have an edition, and change it when another edition's cover is clearly "
                             "closer; an edition you picked yourself is left alone")
    parser.add_argument("--again", action="store_true", help="with --quality: measure the files that already have a number too (after changing `quality.page_height_in`)")
    add_workers(parser, "files measured", "write.workers", ", at most 4")
    parser.add_argument("query", nargs="*", help="with --quality, --editions or --matches: only these files, same terms as `bdnex ls --files` (e.g. series:nains)")
    return parser


def run(argv: list[str], out=sys.stdout) -> int:
    return execute(build_parser().parse_args(argv), out=out)


def execute(args: argparse.Namespace, out=sys.stdout) -> int:
    """``check`` with its options already read (the web page's tasks call this)."""
    settings = context.settings()
    if settings is None:
        return 1
    if args.quality:
        return _quality(args, settings, out)
    if args.inherit:
        return _inherit(args, settings, out)
    if args.editions:
        return _editions(args, settings, out)
    if args.fetch or args.recheck:
        print(f"--{'fetch' if args.fetch else 'recheck'} is for --editions.", file=sys.stderr)
        return 2
    if args.again or (args.query and not args.matches):
        print("--again is for --quality, and a query narrows --quality or --matches.", file=sys.stderr)
        return 2

    on = color.enabled(out)
    with Library.for_settings(settings, readonly=not args.fix) as library:
        try:
            findings = check(library, settings, matches=args.matches, terms=args.query, only=None if not args.only else sorted({*args.only, *({'matches'} if args.matches else ())}))
        except QueryError as err:
            return context.bad_query(err)
        if not findings:
            print(color.paint("The library is consistent.", "green", on), file=out)
            return 0
        for finding in findings:
            tag = " [fixable]" if finding.fixable else ""
            lines = [*finding.items, *([color.paint(finding.advice, "dim", on)] if finding.advice else [])]
            print(results.block("", f"{finding.problem}{tag}", lines, on, "problem"), file=out)
        if args.fix:
            done = fix(library, settings, findings)
            for line in done or ["nothing could be settled automatically"]:
                print(results.head("fixed" if done else "", line, on, "fixed" if done else "problem"), file=out)
            return 0
    fixable = sum(1 for f in findings if f.fixable)
    print(f"\n{len(findings)} thing(s) to look at." + (f" `bdnex check --fix` settles the {fixable} marked [fixable]." if fixable else ""),
          file=out)
    return 1
