"""``bdnex import``: match files to Bédéthèque albums and record them in the library."""

from __future__ import annotations

import argparse
import os
import sys

from bdnex.config import ConfigError
from bdnex.fetchers import FetcherError
from bdnex.importer.registry import UnknownSource, address_source_for, create_source
from bdnex.importer.source import SourceError, link_file
from bdnex.importer.session import (ALREADY, DUPLICATE, FAILED, OUTCOME_LABELS, PARTIAL, PRETEND, SKIPPED, TAGGED,
                                    ImportSession, NeedsTerminal)
from bdnex.library import Library
from bdnex.library.recheck import store_saved_cover_score
from bdnex import describe
from bdnex.ui import color, context, results
from bdnex.ui.output import Bar, add_pretend, add_verbosity, add_workers, banner, progress, setup_logging
from bdnex.ui.prompts import can_ask, new_prompter


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bdnex import", description=__doc__,
        epilog="With neither --match nor --fetch, both steps run. A step that is already done for a file "
               "is skipped (the report says so); --force redoes it.")
    parser.add_argument("paths", nargs="*", help="comic files or folders (default: your library folder, `collection_path` in the "
                                                 "configuration; with --fetch alone: everything in the library)")
    steps = parser.add_argument_group("steps (default: both)")
    steps.add_argument("-m", "--match", action="store_true",
                       help="find the album of each file, from the album list (offline; run `bdnex init` first)")
    steps.add_argument("-f", "--fetch", action="store_true",
                       help="read the album pages: authors, publisher, summary, genres... (slow, politely)")
    parser.add_argument("--skipped", "--skipped-earlier", dest="skipped", action="store_true",
                        help="only the files you (or the matching) skipped at an earlier import, asked about again; "
                             "`bdnex ls --unmatched` lists them")
    parser.add_argument("--sources", action="store_true",
                        help="the folders of `import.sources` in the configuration: what is new in them is copied or "
                             "moved into the collection, each source in its own mode. Added to the paths, if any")
    parser.add_argument("-s", "--select", action="append", default=[], metavar="TERM",
                        help="work on the files already in the library that match this `bdnex ls --files` term "
                             "(repeatable, all must match): `--select tagged:false`, `--select 'author:uderzo'`. "
                             "Added to the paths, if any")
    parser.add_argument("--as-is", action="store_true",
                        help="only record the files: name, path, format, size, pages, checksum and what their own "
                             "ComicInfo.xml says. No matching, no network, nothing moved or written. "
                             "`bdnex import` (matching) can be run on them later")
    parser.add_argument("--unattended", action="store_true",
                        help="ask nothing: apply the confident matches (`--auto`), let the cover decide the unsure ones (match.cover_vote), leave the others "
                             "skipped for you (`--skipped` asks about them later), no question about duplicates, name clashes or conflicts "
                             "(the database wins, a clash gets a number, originals are kept). What `bdnex serve` uses to watch folders")
    parser.add_argument("--force", action="store_true",
                        help="redo the selected steps for files that are already done (rematch, read the pages again)")
    parser.add_argument("--auto", choices=["strong", "all"], default=None, metavar="[=all]",
                        help="do not ask about confident matches (score >= match.strong_threshold); "
                             "--auto=all never asks: only strong matches are applied (match.auto_all: medium applies the medium ones too), "
                             "the rest is skipped, and the covers of its best candidates decide some of it at the end (match.cover_vote)")
    parser.add_argument("--no-auto", dest="auto", action="store_const", const=False,
                        help="check every file, whatever import.auto says")
    parser.add_argument("--reparse", action="store_true",
                        help="rebuild albums from the pages already stored in the library, offline (no request, no file "
                             "read): after bdnex learned to read more of a page. `--select TERM` limits it to some albums "
                             "(same terms as `bdnex ls`); values already in the library are never erased")
    parser.add_argument("--summaries", action="store_true",
                        help="with --reparse: only fill in the series summaries and statuses an older bdnex could not read (`bdnex serve` does it by itself, once)")
    add_pretend(parser)
    parser.add_argument("-W", "--write", action="store_true",
                        help="afterwards, write ComicInfo.xml into the imported files (in place)")
    where = parser.add_mutually_exclusive_group()
    where.add_argument("--move", action="store_true",
                       help="afterwards, write tags and move the files into the library tree")
    where.add_argument("--copy", action="store_true",
                       help="afterwards, copy the files into the library tree (originals untouched)")
    where.add_argument("--no-move", action="store_true",
                       help="leave files from outside your library folder where they are (`import.outside`); "
                            "`bdnex move staged:true` places them later")
    parser.add_argument("--album", metavar="ADDRESS|NUMBER",
                        help="use this Bédéthèque album for the one file given (its page address, or its number), or the album of a "
                             "bdtheque.com series page or a Comic Vine issue (its address), instead of searching: nothing is asked, and a "
                             "file already imported is redone. `bdnex candidates` finds the numbers")
    parser.add_argument("--keep-both", action="store_true",
                        help="with --album: link the file even when the album already has another file; this one becomes "
                             "a spare version (`bdnex duplicates`). Only the library changes, no file is touched")
    parser.add_argument("--database-only", action="store_true",
                        help="only fill the library: no comic file is moved, copied, written, converted, replaced or "
                             "deleted, whatever the configuration says (a duplicate is skipped, not replaced)")
    parser.add_argument("--park", action="store_true",
                        help="put the given files (of an import source) in the holding folder `import.unsorted` and record them with no album: nothing is matched or "
                             "fetched. A `move` source moves them, a `copy` source copies them")
    parser.add_argument("--clear-sources", action="store_true",
                        help="move to the trash the originals, in the `copy` sources, that are unchanged since they were copied and whose copy is in the library "
                             "(`bdnex trash` restores them); -n only lists them. New, skipped and changed files are never touched")
    parser.add_argument("--settled", type=float, default=0, metavar="SECONDS",
                        help="leave the files written to in the last SECONDS for the next run (a copy that is not over would be read truncated); "
                             "0, the default, takes every file. The folder watch uses `watch.settle`")
    parser.add_argument("--cover-check", action=argparse.BooleanOptionalAction, default=None,
                        help="compare each file's cover with its album's (one request per album; needs "
                             "`pip install opencv-python-headless`); default: `cover.check`")
    series = parser.add_mutually_exclusive_group()
    series.add_argument("--series", dest="series", action="store_const", const="always", default=None,
                        help="assume the files of a folder are the volumes of one series, without asking "
                             "(default: asked when the names do not make it obvious; `import.series`)")
    series.add_argument("--no-series", dest="series", action="store_const", const="never",
                        help="match every file by itself, never as a folder")
    add_workers(parser, "processes matching file names in the background, and reading the files for --as-is")
    add_verbosity(parser)
    return parser


def resolve_steps(args) -> tuple[tuple[str, ...], list[str]]:
    """The steps to run (both when none is named) and notices about options that changed (none now)."""
    chosen = tuple(step for step in ("match", "fetch") if getattr(args, step))
    return chosen or ("match", "fetch"), []


def ensure_album_list(source, library, settings, out=sys.stdout) -> bool:
    """The album list is needed for matching: offer to download it. False when there is none."""
    if source.is_ready():
        return True
    from bdnex.ui import init_cmd

    print("There is no album list yet: file names are matched against it (`bdnex init` downloads it).",
          file=sys.stderr)
    if not can_ask() or library.readonly or library.path == ":memory:":  # (a preview changes nothing: it can not download the list)
        print("Run `bdnex init`, then import again.", file=sys.stderr)
        return False
    if not new_prompter().confirm("Download it now (about 70 MB, around a minute)?", default=True):
        print("Nothing done. `bdnex init` downloads it whenever you like.", file=sys.stderr)
        return False
    try:
        init_cmd.download(source, library, out)
    except source.fetch_errors as err:
        print(f"Could not download the album list: {err}", file=sys.stderr)
        return False
    return True


def _under_collection(path: str, settings) -> str:
    """The library shows (and `ls` prints) paths relative to the collection: a relative path that is not found from here is looked for there."""
    if os.path.isabs(path) or os.path.exists(path):
        return path
    try:
        candidate = os.path.join(str(settings.require_collection()), path)
    except ConfigError:
        return path
    return candidate if os.path.exists(candidate) else path


def _link_by_address(args, source, library, settings, out) -> int:
    """``--album`` with the address of a page of a source that is given addresses (bdtheque.com, Comic Vine, a plugin): the page is read, the
    file is linked to its album."""
    path = args.paths[0]
    if not os.path.isfile(path):
        print(f"{path}: no such file", file=sys.stderr)
        return 2
    if args.pretend:  # a preview reads no page and writes nothing
        print(f"Would read {source.canonical(args.album)} and link {path} to its album", file=out)
        return 0
    try:
        info = source.album(args.album, path)
    except (SourceError, ValueError, FetcherError, OSError, RuntimeError) as err:
        print(f"Could not read {args.album}: {err}", file=sys.stderr)
        return 1
    album_id = link_file(library, path, info)
    if hasattr(source, "cover"):
        kept = source.cover(info)
        if kept:
            library.set_cover_file(album_id, kept)
    store_saved_cover_score(library, settings, path, args.cover_check)
    print(f"{path} -> {info.title} ({info.url}); `bdnex write` puts the metadata in the file.", file=out)
    return 0


def _where(settings, path: str) -> str:
    """A file as the import lists it: its path below the import folder it is in (the folder is the same for all), else the whole path."""
    source = settings.source_for(path)
    return os.path.relpath(path, source.folder) if source is not None else path


def run(argv: list[str], out=sys.stdout, configure_logging: bool = True) -> int:
    """``configure_logging=False``: a caller that owns the logging (the tests, a thread of its own) keeps its handlers."""
    # a bare `--auto` must not take the next word (a path) as its value: only `--auto=all` has one
    argv = ["--auto=strong" if arg == "--auto" else arg for arg in argv]
    return execute(build_parser().parse_args(argv), out=out, configure_logging=configure_logging)


PAGE_WORDS = {TAGGED: "imported"}  # the outcomes as the Imports page words them (the others read the same: partial, skipped, duplicate, failed, already, pretend)


def execute(args: argparse.Namespace, out=sys.stdout, configure_logging: bool = True) -> int:
    """``import`` with its options already read (the web page's tasks call this)."""
    parser = build_parser()
    if args.database_only:
        if args.write or args.move or args.copy:
            parser.error("--database-only changes no file: it can not be combined with --write, --move or --copy")
        args.no_move = True  # nothing from outside the collection is moved or copied either
    if configure_logging:
        setup_logging(args.verbose)
    if args.summaries and not args.reparse:
        parser.error("--summaries goes with --reparse")
    if args.reparse:
        if args.paths or args.sources or args.skipped or args.album or args.fetch:
            parser.error("--reparse works on the library, offline: limit it with --select TERM, not with files or folders")
        from bdnex.ui import import_reparse

        return import_reparse.run([*(["-n"] if args.pretend else []), *(["--workers", str(args.workers)] if args.workers is not None else []),
                                *(["--summaries"] if args.summaries else []), *(["-v"] * args.verbose), *args.select], out)
    if args.album:
        if len(args.paths) != 1 or os.path.isdir(args.paths[0]) or args.sources or args.select or args.skipped:
            parser.error("--album names the album of ONE file: give exactly that file (not a folder, --select or --sources)")
        refetch = args.force  # --album matches again a file that has an album, but only --force asks the site again
        args.force = True
    elif args.keep_both:
        parser.error("--keep-both goes with --album (the album you name for one file)")
    steps, notes = resolve_steps(args)
    for note in notes:
        print(note, file=sys.stderr)
    settings = context.settings(library=False)
    if settings is None:
        return 1
    args.paths = [_under_collection(path, settings) for path in args.paths]
    if args.as_is:
        return _record_as_is(args, settings, out)
    if args.park or args.clear_sources:
        return _park_or_clear(args, settings, out)
    if args.skipped:
        code = _skipped_paths(args, settings)
        if code:
            return code
    if args.sources:
        if not settings.import_.sources:
            print("No source is configured: list folders under `import.sources` in your configuration "
                  "(`bdnex config --edit`).", file=sys.stderr)
            return 2
        args.paths = [*args.paths, *(source.folder for source in settings.import_.sources)]
    if args.select:
        code = _select_paths(args, settings)
        if code:
            return code
    if "match" in steps and not args.paths:  # no folder given: look at the library folder of the configuration
        try:
            args.paths = [str(settings.require_collection())]
        except ConfigError:
            print("Give the files or folders to match, e.g. `bdnex import ~/comics`\n"
                  "(without one, bdnex looks at `collection_path` from your configuration, which is not set:\n"
                  "`bdnex config --edit`).", file=sys.stderr)
            return 2
        print(f"No folder given: importing your library folder, {args.paths[0]}", file=sys.stderr)

    exists = settings.library_path.exists()
    # a preview creates, migrates and changes nothing: it reads the library read-only, or looks at an empty one in memory
    with Library.for_settings(settings, readonly=args.pretend and exists, ephemeral=args.pretend and not exists) as library:
        if args.album:
            by_address = address_source_for(settings, args.album)
            if by_address:
                return _link_by_address(args, by_address, library, settings, out)
        try:
            source = create_source(settings.source, library, settings)
        except (UnknownSource, FetcherError, TypeError) as err:
            print(f"{err}\nCheck `source` and `fetch` in your configuration (`bdnex config --edit`).", file=sys.stderr)
            return 1
        from bdnex.fetchers import uses_saved_pages

        if "fetch" in steps and uses_saved_pages(settings) and not args.pretend:
            print(f"note: `fetch.endpoint` is not set, so album pages are read from {settings.pages_dir}: save each page there as "
                  "<album id>.html. Pages that are not there are reported as not fetched. To fetch pages, set "
                  "`fetch.endpoint` (your FlareSolverr) or your own `fetch.fetcher`: `bdnex config --edit`.",
                  file=sys.stderr)
        if "match" in steps and not ensure_album_list(source, library, settings, out):
            return 1
        pinned = None
        if args.album:
            pinned = source.candidate_for(args.album)
            if pinned is None:
                print(f"{args.album!r} is not an album: give the address of its Bédéthèque page (BD-...-123456.html), or its "
                      "number if the album is in the album list (`bdnex init` refreshes the list).", file=sys.stderr)
                return 2
            print(f"Using the album {pinned.url} for {args.paths[0]}", file=sys.stderr)
        steps_order = [step for step in ("match", "vote", "fetch", "covers")
                       if step in steps or (step == "vote" and "match" in steps and settings.match.cover_vote and not args.pretend)
                       or (step == "covers" and "fetch" in steps and not args.pretend)]  # the last two may not be needed: a step that is not announced is not counted
        announced: dict = {}
        prompter = None if args.unattended else new_prompter(source=source, thumbnails=settings.import_.thumbnails)
        session = ImportSession(library, source, settings, prompter=prompter,
                                pretend=args.pretend, force=args.force, auto=args.auto, steps=steps, retry_skipped=getattr(args, "retry_skipped", False),
                                workers=args.workers, cover_check=args.cover_check, series=args.series, files_untouched=args.database_only, settled=max(0.0, args.settled), park=args.unattended, duplicates="keep_both" if args.keep_both else None, verbosity=args.verbose, pinned=pinned, refetch=(refetch if args.album else None), progress=progress, bar=lambda total, label: Bar(total, label),
                                phase=lambda step, title: banner(title, announced.setdefault(step, len(announced) + 1), len(steps_order)))
        try:
            report = session.run(args.paths)
        except NeedsTerminal:
            print("\nThis import has to ask you about a file, and there is no terminal to ask on.\n"
                  "Run it in a terminal, or add --auto (confident matches are applied, the others wait),\n"
                  "--auto=all (never ask), or -n (preview). What was decided so far is saved.", file=sys.stderr)
            return 2
        if not (args.pretend or report.aborted_at or report.stopped):
            _inherit(args, library, report, prompter if args.auto != "all" and can_ask() else None, out)
        try:
            if report.aborted_at:
                organize_results, placement_notes = [], _after_abort(library, report)
            elif report.stopped:  # Ctrl-C: the files stay linked as they are (`import --fetch` goes on); nothing is moved or written now
                organize_results, placement_notes = [], ["stopped by Ctrl-C: the files were not moved or written"]
            else:
                organize_results, placement_notes = (_place(args, settings, library, report) if not (args.pretend or args.database_only) else ([], []))
        except ConfigError as err:
            print(f"The import was recorded, but the files were not touched: {err}", file=sys.stderr)
            organize_results, placement_notes = [], []
            organize_failed = True
        else:
            organize_failed = False
        to_review = library.query(["review:true"], files=True)  # all of them, whichever run flagged them

    if report.results:
        banner("Result", stream=out)
    reader = None  # opened at the first album to show, once for all the lines (not one library per line)
    on = color.enabled(out)
    files: list[dict] = []  # the same files as data, for a page that runs this command (`out.record_files`): it must not have to read the lines below
    for outcome in (TAGGED, PARTIAL, SKIPPED, DUPLICATE, FAILED, PRETEND, ALREADY):  # one block per outcome: what happened to each kind of file, and why, said once
        group = [r for r in report.results if r.outcome == outcome and not (outcome == ALREADY and not args.verbose and "not fetched yet" not in r.note)]
        if not group:
            continue
        notes = {r.note for r in group}
        shared = next(iter(notes)) if len(notes) == 1 and notes != {""} else ""  # (the same reason for all: in the head, not on every line)
        lines = []
        for r in group:
            line = _where(settings, r.path) + (f" ({color.paint_score(f'{r.score:.0f}%', r.score, on)})" if r.score is not None and outcome in (TAGGED, PARTIAL, PRETEND) else "")  # (the score on its gradient)
            lines.append(line)
            shown = None
            if r.album_id is not None and outcome in ("tagged", "partial", "skipped", "duplicate"):
                if reader is None:
                    reader = Library.for_settings(settings)
                album = reader.get_album(r.album_id)
                if album:
                    shown = describe.short(album)
                    lines.append(f"-> {shown}")
            if r.note and not shared:
                lines.append(f"· {r.note}")
            files.append({"name": os.path.basename(r.path), "outcome": "rejected" if r.rejected else PAGE_WORDS.get(outcome, outcome), "album": shown, "why": r.note[:200],
                          "score": float(f"{r.score:.0f}") if r.score is not None and outcome in (TAGGED, PARTIAL, PRETEND) else None})
        print(results.block(OUTCOME_LABELS.get(outcome, outcome), f"{len(group)} file(s)" + (f" - {shared}" if shared else ""), lines, on, kind=outcome), file=out)
    if reader is not None:
        reader.close()
    record = getattr(out, "record_files", None)
    if record is not None:
        record(files)
    if report.results:
        print("\nSee everything that was recorded with `bdnex ls --long` (add `--files` for the files).", file=out)
    order = (TAGGED, PARTIAL, ALREADY, SKIPPED, DUPLICATE, FAILED, PRETEND)
    summary = ", ".join(f"{report.count(o)} {OUTCOME_LABELS.get(o, o)}" for o in order if report.count(o))
    print(f"\n{len(report.results)} file(s): {summary or 'nothing to do'}", file=out)
    again = sum(1 for r in report.results if r.note.startswith("skipped earlier"))
    if again:
        print(f"{again} file(s) were skipped at an earlier import and left alone: `bdnex import --skipped` asks about "
              "just those again (run `bdnex init` first if new albums were added).", file=out)
    if to_review:
        print(f"{len(to_review)} file(s) have a cover that does not look like their album's: "
              "`bdnex review --auto` settles them by rule (`bdnex review` shows them side by side).", file=out)
    if report.count(ALREADY) and not args.verbose:
        print("(`-v` lists the files that were already imported; `--force` redoes them.)", file=out)
    if report.count(PARTIAL) and "fetch" in steps:
        print("Some albums could not be completed (the page was not available): `bdnex import --fetch` tries again.", file=out)
    elif report.count(PARTIAL):
        print("The albums are matched but their details are not read yet: `bdnex import --fetch` does it.", file=out)
    if organize_results:
        from bdnex.ui.write_cmd import report as organizer_report
        banner("Files", stream=out)
        organizer_report(organize_results, out)
    for note in placement_notes:
        print(note, file=out)
    if not args.pretend:
        from bdnex.ui.hooks import run_hooks

        run_hooks(settings, "after_import", report.count(TAGGED) + report.count(PARTIAL), "import")
    if report.aborted_at:
        print(f"\nAborted at {os.path.basename(report.aborted_at)} ({len(report.results)} of {report.total} files looked at). "
              "Everything decided so far is saved and no album page was fetched: run the same command again to continue "
              "from there.", file=out)
        return 1
    return 1 if organize_failed or report.count(FAILED) or any(r.outcome == "failed" for r in organize_results) else 0


def _skipped_paths(args, settings) -> int:
    """``--skipped``: the files skipped at an earlier import (and still there) become the files to work on."""
    if not context.has_library(settings, "nothing was skipped."):
        return 1
    with Library.for_settings(settings, readonly=True) as library:
        rows = [row for row in library.unmatched() if row["outcome"] == "skipped"]
    found = [row["path"] for row in rows if os.path.exists(row["path"])]
    if not found:
        print("No file was skipped at an earlier import" + (" (and is still there)." if rows else "."), file=sys.stderr)
        return 1
    print(f"--skipped: {len(found)} file(s) skipped earlier" + (f" ({len(rows) - len(found)} no longer on disk)" if len(rows) > len(found) else ""),
          file=sys.stderr)
    args.paths = [*args.paths, *found]
    args.retry_skipped = True
    return 0


def _select_paths(args, settings) -> int:
    """``--select``: the library files that match the terms become the files to work on."""
    from bdnex.library.query import QueryError

    if not context.has_library(settings, "nothing to select from."):
        return 1
    try:
        with Library.for_settings(settings, readonly=True) as library:
            rows = library.query(args.select, files=True)
    except QueryError as err:
        print(f"bad --select query: {err}", file=sys.stderr)
        return 2
    if not rows:
        print("No file in the library matches --select " + " ".join(args.select), file=sys.stderr)
        return 1
    print(f"--select: {len(rows)} file(s) of the library", file=sys.stderr)
    args.paths = [*args.paths, *(row["path"] for row in rows)]
    return 0


def _park_or_clear(args, settings, out) -> int:
    """``--park FILES`` and ``--clear-sources``: the holding folder and the clean-up of the import folders (bdnex/importer/unsorted.py)."""
    from bdnex.importer import unsorted
    from bdnex.library.scan import iter_comic_files

    if args.park and args.clear_sources:
        print("--park and --clear-sources are two things: run them one at a time", file=sys.stderr)
        return 2
    if args.clear_sources:
        if not settings.import_.sources:
            print("No source is configured: list folders under `import.sources` in your configuration.", file=sys.stderr)
            return 2
        with Library.for_settings(settings, readonly=args.pretend) as library:
            done = unsorted.clear_sources(library, settings, say=lambda line: print(line, file=out), pretend=args.pretend)
        print(f"{done['cleared']} original(s) {'would go' if args.pretend else 'moved'} to the trash, {done['kept']} left where they are, {done['failed']} failed.", file=out)
        return 1 if done["failed"] else 0
    if not args.paths:
        print("Give the files to put in the holding folder: `bdnex import --park FILE...`", file=sys.stderr)
        return 2
    if unsorted.folder(settings) is None:
        print("`import.unsorted` is empty: there is no holding folder (`bdnex config --edit`).", file=sys.stderr)
        return 2
    files = []
    for path in args.paths:
        files.extend(iter_comic_files(path) if os.path.isdir(path) else [os.path.abspath(path)])
    failed = 0
    with Library.for_settings(settings, readonly=args.pretend) as library:
        for path in files:
            if args.pretend:
                print(f"would put {path} in {unsorted.folder(settings)}", file=out)
                continue
            try:
                put = unsorted.park(library, settings, path)
                print(f"{put['how']}: {path} -> {put['path']}", file=out)
            except (unsorted.Refused, OSError) as err:
                print(f"left: {path}: {err}", file=out)
                failed += 1
    print(f"{len(files) - failed} file(s) {'would be ' if args.pretend else ''}put in the holding folder, {failed} left where they are. They have no album: edit them, or match them with a different album.", file=out)
    return 1 if failed else 0


def _record_as_is(args, settings, out) -> int:
    """``--as-is``: put the files in the library without matching them to an album."""
    from bdnex.library.scan import COMIC_EXTENSIONS, iter_comic_files

    paths = args.paths
    if not paths:
        try:
            paths = [str(settings.require_collection())]
        except ConfigError as err:
            print(f"Give the files or folders to record, e.g. `bdnex import --as-is ~/comics`: {err}", file=sys.stderr)
            return 2
        print(f"No folder given: recording your library folder, {paths[0]}", file=sys.stderr)
    files = []
    for path in paths:
        if not os.path.exists(path):
            print(f"{path!r} is not an existing file or folder", file=sys.stderr)
        elif os.path.isdir(path):
            files.extend(iter_comic_files(path))
        elif path.lower().endswith(COMIC_EXTENSIONS):
            files.append(os.path.abspath(path))
    counts = {"recorded": 0, "known": 0, "failed": 0, "with ComicInfo.xml": 0, "damaged": 0}
    with Library.for_settings(settings, readonly=args.pretend) as library:
        todo = []
        for path in files:
            if library.get_file(path) and not args.force:
                counts["known"] += 1
            else:
                todo.append(path)
        if args.pretend:
            counts["recorded"] = len(todo)
        else:
            from bdnex.library.database import analyse_many
            from bdnex.parallel import workers_for

            workers = workers_for(settings.import_.workers if args.workers is None else args.workers)
            for number, (path, analysed) in enumerate(analyse_many(todo, workers), start=1):
                progress(f"[{number}/{len(todo)}] {os.path.basename(path)}")
                if isinstance(analysed, Exception):  # one bad file must not stop the batch
                    counts["failed"] += 1
                    print(f"{path}: {analysed}", file=sys.stderr)
                    continue
                info, md5 = analysed
                library.add_analysed(info, md5)
                library.log_import(path, "registered")
                counts["recorded"] += 1
                counts["with ComicInfo.xml"] += bool(info.embedded)
                counts["damaged"] += bool(info.corrupted)
    verb = "would be recorded" if args.pretend else "recorded"
    print(f"\n{len(files)} file(s): {counts['recorded']} {verb}, {counts['known']} already in the library, "
          f"{counts['failed']} failed", file=out)
    if not args.pretend and counts["recorded"]:
        print(f"{counts['with ComicInfo.xml']} have a ComicInfo.xml of their own, {counts['damaged']} look damaged. "
              "They are not matched yet: `bdnex ls --files tagged:false` lists them, and `bdnex import` (without "
              "--as-is) matches and fetches them whenever you like.", file=out)
    return 1 if counts["failed"] else 0


def _outside(rows, root) -> tuple[list, list]:
    """Split file rows into (outside the library folder, inside it)."""
    if not root:
        return [], list(rows)
    inside_prefix = root + os.sep
    outside = [r for r in rows if not r["path"].startswith(inside_prefix)]
    return outside, [r for r in rows if r["path"].startswith(inside_prefix)]


def _ask_outside(count: int, directory: str, prompter) -> str:
    """One question for the whole run: what to do with the files that came from elsewhere."""
    if not sys.stdin.isatty():
        return "leave"
    return prompter.choose_placement(count, directory)


def _after_abort(library, report) -> list[str]:
    """Nothing is moved after an abort. Files imported from elsewhere are noted as staged, so that
    `bdnex move staged:true` can still place them."""
    rows = [row for row in (library.get_file(r.path) for r in report.results if r.outcome in ("tagged", "partial")) if row]
    outside, _ = _outside(rows, library.root)
    for row in outside:
        library.stage_file(row["path"])
    if not outside:
        return []
    return [f"{len(outside)} file(s) imported from outside {library.root} were left where they are. "
            "`bdnex move staged:true` moves them into the library whenever you like."]


def _inherit(args, library, report, prompter, out) -> None:
    """New albums of a series: take what you set by hand on the others (asks per series; with nobody to ask it only says so)."""
    from bdnex.ui import inheriting

    ids = sorted({r.album_id for r in report.results if r.album_id is not None and r.outcome in (TAGGED, PARTIAL)})
    if ids:
        inheriting.offer(library, ids, prompter, out, color.enabled(out))


def _stage(settings, library, report):
    """What an unattended run imported goes to the holding folder (``import.unsorted``) instead of the collection: the user checks the matches there and accepts them
    (the Imports page: ``bdnex move``). Returns ``([], notes)`` like ``_place``."""
    from bdnex.formatting import human_size
    from bdnex.importer import unsorted
    from bdnex.importer.session_types import ImportResult

    staged, left = 0, []
    todo = [r for r in report.results if r.outcome in ("tagged", "partial") and settings.source_for(r.path) is not None]
    seen = {r.path for r in todo}
    todo += [ImportResult(path, "tagged", note="was left in the import folder by an earlier import") for path in unsorted.leftovers(library, settings) if path not in seen]  # (registered where they were: put with the others)
    for number, result in enumerate(todo, 1):
        try:
            size = human_size(os.path.getsize(result.path))
        except OSError:
            size = "?"
        progress(f"[{number}/{len(todo)}] moving to the holding folder: {os.path.basename(result.path)} ({size})")  # (a big file over a network mount takes minutes: the run says where it is)
        try:
            put = unsorted.stage(library, settings, result.path)
        except (unsorted.Refused, OSError) as err:
            left.append(f"{os.path.basename(result.path)}: {err}")
            continue
        staged += 1
        result.note = (result.note + "; " if result.note else "") + f"{put['how']} to the holding folder, to check"
    notes = []
    if staged:
        notes.append(f"{staged} file(s) are in the holding folder ({settings.import_.unsorted}), linked to their albums: check them, then accept them (the Imports page, or `bdnex move staged:true`).")
    notes += [f"left where it was: {line}" for line in left[:10]]
    return [], notes


def _place(args, settings, library, report, prompter=None):
    """File operations after the import. Returns (results, notes).

    Flags win over the configuration: ``--move`` / ``--copy`` apply to every imported file, ``--no-move``
    leaves the ones from outside the library folder where they are, ``-W`` writes tags in place. Without a
    flag, ``import.mode: copy|move`` applies to everything, and otherwise the files imported from outside
    the library folder follow ``import.outside`` (asked once per run).
    """
    from bdnex.organizer.organizer import COPY, MOVE, WRITE, Organizer

    if args.unattended and settings.watch.stage and not (args.move or args.copy or args.no_move):
        from bdnex.importer import unsorted

        if unsorted.folder(settings) is not None:
            return _stage(settings, library, report)  # (the watch: what it imported waits in the holding folder, for you to check and accept)
    rows = [row for row in (library.get_file(r.path) for r in report.results if r.outcome in ("tagged", "partial")) if row]
    flagged = [row for row in rows if row.get("review")]  # the match check says it looks wrong: its album's tags must not be written into it
    rows = [row for row in rows if not row.get("review")]  # and it must not be filed under that album's series
    plan, leave, notes = [], [], []
    if flagged:
        notes.append(f"{len(flagged)} file(s) whose match looks wrong were not written or moved: `bdnex review` decides them, then "
                     "`bdnex write` / `bdnex move` place them.")
    from_sources = []  # rows under a configured source: that source's mode decides, unless a flag does
    if not (args.move or args.copy):
        from_sources = [row for row in rows if settings.source_for(row["path"])]
        rows = [row for row in rows if not settings.source_for(row["path"])]
    if args.no_move:
        leave += from_sources
    else:
        for mode_name, chosen_mode in (("copy", COPY), ("move", MOVE)):
            group = [row for row in from_sources if settings.source_for(row["path"]).mode == mode_name]
            if group:
                plan.append((group, chosen_mode))
    outside, inside = _outside(rows, library.root)
    configured = {"copy": COPY, "move": MOVE}.get(settings.import_.mode)
    if args.move or args.copy or (configured and not args.no_move):
        plan.append((rows, MOVE if args.move else COPY if args.copy else configured))
    else:
        if args.write:
            plan.append((inside, WRITE))
        if outside:
            choice = "leave" if args.no_move else settings.import_.outside
            if choice == "ask":
                prompter = prompter or new_prompter()
                choice = _ask_outside(len(outside), str(library.root), prompter)
                if choice == "leave" and not sys.stdin.isatty():
                    notes.append("(No terminal to ask on: the files from outside your library folder were left "
                                 "where they are. `import.outside` or `--move` / `--copy` decides in advance.)")
            if choice in ("move", "copy"):
                plan.append((outside, MOVE if choice == "move" else COPY))
            else:
                leave = outside
                if args.write:
                    plan.append((outside, WRITE))
    if any(mode != WRITE for _, mode in plan):
        settings.require_collection()
    never_ask = args.auto == "all" or args.unattended
    organizer = Organizer(library, settings, prompter=None if never_ask else new_prompter(), force=never_ask)
    results = []
    for chosen, mode in plan:
        results += organizer.run(chosen, mode, progress=progress)
        if organizer.aborted_at:
            from bdnex.ui.write_cmd import aborted_message
            notes.append(aborted_message(organizer.aborted_at, "move"))
            break
    for row in leave:
        library.stage_file(row["path"])
    if leave:
        notes.append(f"{len(leave)} file(s) from outside {library.root} were left where they are. "
                     "`bdnex move staged:true` moves them into the library whenever you like.")
    return results, notes
