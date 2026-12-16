"""``bdnex write`` and ``bdnex move``: push library metadata into files."""

from __future__ import annotations

import argparse
import re
import os
import sys
from typing import Optional

from bdnex.config import ConfigError
from bdnex.formatting import human_size, short_path
from bdnex.library import Library
from bdnex.library.query import QueryError
from bdnex.organizer.organizer import (auto_workers, COPIED, COPY, FAILED, MOVE, MOVED, WRITE, WRITTEN, Organizer,
                                      WriteAborted)
from bdnex.organizer import space
from bdnex.ui import color, context, results
from bdnex.ui.output import Bar, add_pretend, add_verbosity, add_workers, banner, setup_logging
from bdnex.ui.prompts import new_prompter

OUTCOMES = ("repaired", "written", "moved", "copied", "unchanged", "skipped", "failed", "pretend")


def build_parser(command: str) -> argparse.ArgumentParser:
    if command == "convert":
        doc = ("Convert PDF (or CBR) files that are in the library to CBZ, next to the original, with the ComicInfo.xml. "
               "What happens to the original follows write.delete_original. Only files matched to an album are converted.")
    elif command == "repair":
        doc = ("Rebuild damaged archives (a page whose checksum is wrong but whose data is intact) as a clean "
               "CBZ. Only files marked corrupted are touched; ComicInfo.xml and pages are kept as they are.")
    elif command == "write":
        doc = ("Write ComicInfo.xml into the files where they are. CBR and PDF files are "
               "converted to CBZ next to the original (see write.cbr / write.pdf).")
    else:
        doc = ("Write ComicInfo.xml and rename the files into the library tree "
               "(`collection_path`, `paths` in the config). A CBR or PDF is converted to CBZ on the way; a CBZ whose tags are already right is "
               "only moved, not rebuilt; `--as-is` moves every file without touching its content.")
    parser = argparse.ArgumentParser(prog=f"bdnex {command}", description=doc)
    parser.add_argument("query", nargs="*", help="files to process, same terms as `bdnex ls --files`")
    add_pretend(parser)
    add_workers(parser, "files written", "write.workers", ", at most 4")
    parser.add_argument("--force", action="store_true",
                        help="never ask: the database wins, name clashes get a number, originals are kept")
    parser.add_argument("--delete-originals", action="store_true",
                        help="with --force: the original of a converted file goes to the trash (write.delete_original: yes) "
                             "instead of staying; for a run nobody watches")
    parser.add_argument("--erase-originals", action="store_true",
                        help="delete the original of a converted file (and the copy kept of a damaged file repaired in place) as soon as the new file has "
                             "been written and checked, one file at a time, instead of sending it to the trash: the disk never holds both for more than "
                             "one file. Nothing is asked, and there is no taking it back (`bdnex undo` cannot restore it)")
    if command == "convert":
        parser.add_argument("--from", dest="formats", action="append", choices=["pdf", "cbr"], metavar="FORMAT",
                            help="the format to convert: pdf (the default) or cbr; repeat it for both")
    if command == "move":
        parser.add_argument("--copy", action="store_true",
                            help="leave the source files untouched; the copy is what the database tracks")
        parser.add_argument("--as-is", dest="as_is", action="store_true",
                            help="only put the files where the template says, byte for byte: no tags written, no CBR or PDF converted, "
                                 "nothing rebuilt (fast; for a change of folders)")
    add_verbosity(parser)
    return parser


def _changed_parts(old: str, new: str) -> tuple[str, str, str]:
    """(shared start, rest of old, rest of new), cut at a folder boundary so the difference is easy to see."""
    a, b = old.split("/"), new.split("/")
    n = 0
    while n < min(len(a), len(b)) - 1 and a[n] == b[n]:
        n += 1
    return "/".join(a[:n]) + ("/" if n else ""), "/".join(a[n:]), "/".join(b[n:])


def _steps(note: str, dest: Optional[str]) -> list[str]:
    """The 'would: ...' steps, without the 'move to <path>' part: the path has its own line."""
    steps = note.removeprefix("would: ").split("; ")
    return [step for step in steps if not (dest and step in (f"move to {dest}", f"copy to {dest}"))
            and step != "stays where it is"]


def format_result(r, root: Optional[str], on: bool, number: int = 0, total: int = 0) -> str:
    """One file's block: what happened, where it went, the steps, how long it took."""
    label = "would do" if r.outcome == "pretend" else r.outcome
    lines = [results.head(label, os.path.basename(r.path), on, r.outcome, f"[{number}/{total}]" if number else "")]
    if r.dest and r.dest != r.path:
        same, old, new = _changed_parts(short_path(r.path, root), short_path(r.dest, root))
        lines.append(f"    from  {color.paint(same, 'dim', on)}{color.paint(old, 'red', on)}")
        lines.append(f"    to    {color.paint(same, 'dim', on)}{color.paint(new, 'green', on)}")
    elif r.outcome == "pretend" and r.dest:
        lines.append(f"    {color.paint('stays where it is', 'dim', on)}  {color.paint(short_path(r.path, root), 'dim', on)}")
    steps = _steps(r.note, r.dest) if r.outcome == "pretend" else [one] if (one := "; ".join(_steps(r.note, r.dest))) else []  # (a real run says it on one line)
    for step in steps:
        lines.append(f"    {color.paint('•', 'dim', on)} {step}")
    if r.seconds >= 0.05 and r.outcome != "pretend":
        lines.append(f"    {color.paint(f'{r.seconds:.1f} s', 'dim', on)}")
    return "\n".join(lines)


def summary(results, out) -> int:
    on = color.enabled(out)
    counts = ", ".join(f"{sum(1 for r in results if r.outcome == o)} {o}" for o in OUTCOMES
                       if any(r.outcome == o for r in results))
    print(f"\n{color.rule()}\n{len(results)} file(s): {counts or 'nothing to do'}", file=out)
    if any(r.outcome == "pretend" for r in results):
        print("Preview only: nothing was changed. Run the same command without -n to do it.", file=out)
    failed = [r for r in results if r.outcome == FAILED]
    if failed:
        print(color.paint(f"{len(failed)} file(s) failed (listed above); the others were not affected.", "red", on), file=out)
    return 1 if failed else 0


def space_lines(disks, erasing: bool, on: bool) -> list[str]:
    """The disk room a previewed run would take, next to what each disk has: and when it will not fit, what could be done.
    A disk that is short is a ``problem`` block, so the web page lists it above the output like the files that failed."""
    lines = ["", color.role("Disk space", "title", on) + color.paint("  (an estimate from the sizes: nothing was read)", "dim", on)]
    for d in disks:
        need = f"about {human_size(d.stays + d.peak)} needed" + (f", and {human_size(d.keep)} kept free (write.min_free_space)" if d.keep else "")
        later = ""
        if d.stays:
            what = ("the files it writes" if erasing else
                    "the new files, and the originals of the converted ones, which wait in the trash (or stay where they are) until you delete them")
            later = color.paint(f"after the run, {human_size(d.stays)} stay taken: {what}", "dim", on)
        if not d.short:
            lines.append(f"  {d.where}: {need}; {human_size(d.free)} free: " + color.role("enough room", "good", on))
            if later:
                lines.append(f"    {later}")
            continue
        advice = [f"{need}; only {human_size(d.free)} free"]
        if later:
            advice.append(later)
        if d.trash:
            advice.append(f"the trash holds {human_size(d.trash)} on this disk: " + (
                "emptying it first (`bdnex trash --empty`) is enough" if d.trash >= d.short else
                "emptying it first (`bdnex trash --empty`) helps, but is not enough"))
        if d.erasable and not erasing:
            advice.append("`--erase-originals` deletes each original as soon as its new file is checked, so only one file is doubled at a time: it needs "
                          f"{human_size(d.stays - d.erasable + d.peak + d.keep)} and would " + ("fit" if not d.short_if_erased else f"still be {human_size(d.short_if_erased)} short")
                          + " (nothing can bring an original back)")
        advice.append("or run it on fewer files at a time (add a query: `bdnex write series:nains`)")
        lines.append(results.block("problem", f"{d.where}: not enough room, {human_size(d.short)} short", advice, on, "problem"))
    if any(d.short for d in disks):
        lines.append(color.role("\nA run that starts anyway fails file by file where the room is not there (nothing is left half written).", "note", on))
    return lines


def report(results, out, root: Optional[str] = None) -> int:
    """Every result, then the summary (for callers that did not stream the results as they came)."""
    on = color.enabled(out)
    for r in results:
        print(format_result(r, root, on), file=out)
    return summary(results, out)


class QuietPrompter:
    """Wraps the prompter so that a question starts on a clean line: the progress bar is cleared first."""

    def __init__(self, prompter, bar):
        self._prompter, self._bar = prompter, bar

    def __getattr__(self, name):
        target = getattr(self._prompter, name)
        if not callable(target):
            return target

        def ask(*args, **kwargs):
            self._bar.say("")
            return target(*args, **kwargs)
        return ask


LEGEND = ("Each file: its archive is read, a new CBZ is written with the ComicInfo.xml and the pages as they are (a PDF "
          "page that has to be drawn is a new picture, and the result says so), the new file is checked against those "
          "pages, then put in place (the original goes only after that).")


def _run_files(organizer, rows, mode, out, root, command: str, workers: int = 1, repair: bool = False) -> list:
    """Process the files showing what happens: a bar with the file and the step on a terminal, and each result as soon
    as it is known (not all of them at the end)."""
    on = color.enabled(out)
    bar = Bar(len(rows), "Files") if rows and sys.stderr.isatty() and not organizer.pretend else None
    if rows and not organizer.pretend:
        banner(f"{'Repairing' if repair else 'Converting' if command == 'convert' else 'Writing tags into' if mode == WRITE else 'Copying' if mode == COPY else 'Moving'} {len(rows)} file(s)")
        print(LEGEND, file=sys.stderr, flush=True)
    if bar:
        organizer.on_stage = lambda path, text: bar.refresh(f"{os.path.basename(path)} · {text}")
        if organizer.prompter is not None:
            organizer.prompter = QuietPrompter(organizer.prompter, bar)

    said = [-1]

    def counted(finished: int, total: int) -> None:
        """How far a run is, said as a line when it changes: for a run nobody watches on a terminal (the web page, a pipe), whose
        results come in file order, so a slow first file would hide the others that are done. A terminal has its bar."""
        if bar or organizer.pretend or finished <= said[0]:
            return
        said[0] = finished
        print(f"\u2026 {finished} of {total} file(s) done", file=out, flush=True)

    def starting(text: str) -> None:  # "[n/N] name"
        if bar:
            bar.refresh(text.split("] ", 1)[-1])
        found = re.match(r"\[(\d+)/(\d+)\]", text)
        if found:
            counted(int(found.group(1)) - 1, int(found.group(2)))

    def done(number: int, total: int, result) -> None:
        counted(number, total)
        block = format_result(result, root, on, number, total)
        if bar:
            bar.say(block, stream=out)
            bar.update(os.path.basename(rows[number - 1]["path"]))
        else:
            print(block, file=out, flush=True)

    def busy(names: list[str]) -> None:  # several files at once: which ones
        if bar and names:
            bar.refresh(" · ".join(names) + f"  ({len(names)} at once)")

    if workers > 1 and rows and not organizer.pretend:
        print(f"Working on up to {workers} files at a time (`--workers`, `write.workers`). A file that needs your answer "
              "waits for its turn.", file=sys.stderr, flush=True)
    elif rows and not organizer.pretend and auto_workers() > workers == 1 and len(rows) > 1:
        print("Working on one file at a time: a file is held whole in memory, and what is free would not hold more of this size "
              "(`--workers N` or `write.workers` to choose).", file=sys.stderr, flush=True)
    try:
        return organizer.run(rows, mode, progress=starting, on_result=done, workers=workers, on_busy=busy, repair=repair, on_count=counted)
    finally:
        if bar:
            bar.finish()


def aborted_message(path: str, command: str = "write") -> str:
    return (f"Aborted at {path}. What was done is kept and the other files were not touched: "
            f"run `bdnex {command}` again to continue (finished files are reported as unchanged).")


def run(command: str, argv: list[str], out=sys.stdout) -> int:
    return execute(command, build_parser(command).parse_args(argv), out=out)


def execute(command: str, args: argparse.Namespace, out=sys.stdout) -> int:
    """``write`` with its options already read (the web page's tasks call this)."""
    setup_logging(args.verbose)
    mode = WRITE if command in ("write", "repair", "convert") else (COPY if args.copy else MOVE)
    settings = context.settings(collection=mode != WRITE)
    if settings is None:
        return 1
    formats = list(dict.fromkeys(args.formats or ["pdf"])) if command == "convert" else []
    if command == "convert":
        if settings.write.format_preferred == "none":
            print("write.format_preferred is `none`: nothing is converted. Set it to `cbz` to use `bdnex convert`.",
                  file=sys.stderr)
            return 1
        for fmt in formats:  # this command is the request: the per-format switches (tag, skip) do not apply
            setattr(settings.write, fmt, "convert")

    if args.pretend:
        print("Preview: nothing is written, moved, converted or deleted, and the library is opened read-only.",
              file=sys.stderr)
    with Library.for_settings(settings, readonly=args.pretend) as library:
        try:
            if command == "convert":
                rows = [row for fmt in formats for row in library.query([*args.query, f"format:{fmt}", "tagged:true"], files=True)]
            else:
                rows = library.query([*args.query, "corrupted:true"] if command == "repair"
                                     else [*args.query, "tagged:true"], files=True)
        except QueryError as err:
            return context.bad_query(err)
        if args.force and args.delete_originals:
            settings.write.delete_original = "yes"
        organizer = Organizer(library, settings, prompter=None if args.force else new_prompter(),
                              pretend=args.pretend, force=args.force, as_is=command == "move" and args.as_is,
                              erase_originals=args.erase_originals)
        workers = args.workers if args.workers is not None else settings.write.workers
        results = _run_files(organizer, rows, mode, out, settings.collection_path, command,
                             workers or auto_workers(rows), repair=command == "repair")
        disks = space.report([r.cost for r in results if r.cost], settings, library) if args.pretend else []
    code = summary(results, out)
    if disks:
        print("\n".join(space_lines(disks, args.erase_originals, color.enabled(out))), file=out)
    if organizer.aborted_at:
        print(aborted_message(organizer.aborted_at, command), file=out)
    if not args.pretend and command in ("write", "move"):
        from bdnex.ui.hooks import run_hooks

        done = sum(1 for r in results if r.outcome in (WRITTEN, MOVED, COPIED))
        run_hooks(settings, "after_write" if command == "write" else "after_move", done, command)
        from bdnex import komga

        komga.scan_after(settings, done, command)  # once for the whole task, after the hooks
    return code


def place(settings, path: str, out=sys.stdout) -> int:
    """Move one registered file to where its album belongs (`bdnex move`, for a single file)."""
    try:
        settings.require_collection()
    except ConfigError as err:
        print(err, file=sys.stderr)
        return 1
    with Library.for_settings(settings) as library:
        row = library.get_file(path)
        if row is None:
            print(f"{path} is not in the library.", file=sys.stderr)
            return 1
        organizer = Organizer(library, settings, prompter=new_prompter())
        try:
            results = [organizer.process(row, MOVE)]
        except WriteAborted:
            print(aborted_message(path, "move"), file=out)
            return 1
    return report(results, out, settings.collection_path)
