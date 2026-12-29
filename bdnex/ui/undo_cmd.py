"""``bdnex undo``: take back a `write` / `move` run: files go back where they were, tags back as they were, a converted file comes out of the trash."""

from __future__ import annotations

import argparse
import contextlib
import os
import sys

from bdnex import fileops, trash
from bdnex.library import Library
from bdnex.library.database import analyse_file
from bdnex.organizer import archive
from bdnex.organizer.organizer import Organizer
from bdnex.ui import color, context, results
from bdnex.ui.output import add_pretend


KIND_WORDS = {"move": "moved", "write": "tagged", "convert": "converted"}


def _summary(batch: dict) -> str:
    """``3 moved, 3 tagged`` for the operations of a run not taken back yet (else what it did)."""
    kinds = batch.get("kinds") or {}
    return ", ".join(f"{n} {KIND_WORDS.get(kind, kind)}" for kind, n in kinds.items()) or f"{batch['moves']} change(s)"


def _problem_move(library, old: str, new: str) -> str | None:
    return (f"{new} is gone" if not os.path.exists(new) else
            f"{old} is taken by another file" if os.path.exists(old) else
            f"the library no longer has {new} (it was removed or moved again since)" if library.get_file(new) is None else
            f"the library already has a file at {old}" if library.get_file(old) is not None else None)


def _problem_write(library, path: str, after) -> str | None:
    if not os.path.exists(path):
        return f"{path} is gone"
    if library.get_file(path) is None:
        return "the library no longer has this file"
    try:
        current, _ = archive.peek(path, "cbz")
    except Exception as err:
        return f"could not read it ({err})"
    return None if current == after else "its tags were changed again since: they are left as they are"


def _put_tags_back(path: str, before, settings) -> None:
    """Rebuild the CBZ with the old ComicInfo.xml (none: without one), through a verified temporary file."""
    entries, _ = archive.read_entries(path, "cbz")

    def write(tmp: str) -> None:
        archive.write_cbz(tmp, entries, before)
        archive.verify_cbz(tmp, entries, before)

    fileops.build(path, write, settings=settings, replace=True)


def _problem_convert(library, settings, old: str, new: str, trash_id) -> str | None:
    entry = library.get_trash(trash_id) if trash_id is not None else None
    if entry is None or not os.path.exists(entry["trash_path"]):
        return "the original is no longer in the trash"
    if os.path.exists(old):
        return f"{old} is taken by another file"
    if not os.path.exists(new):
        return f"{new} is gone"
    return None


def _take_back(op: dict, library, settings, organizer, pretend: bool) -> tuple[str, list[str], str | None]:
    """``(what it is, detail lines, problem)`` of one operation; it is carried out unless ``pretend`` or there is a problem."""
    old, new, kind = op["old_path"], op["new_path"], op.get("kind", "move")
    if kind == "write":
        problem = _problem_write(library, new, op["after"])
        lines = ["the tags it wrote are replaced by the ones the file had" if op["before"] is not None else "the ComicInfo.xml it added is removed"]
        if not problem and not pretend:
            try:
                _put_tags_back(new, op["before"], settings)
                analysed = analyse_file(new)
                with library.change():
                    library.add_analysed(*analysed)
                    library.mark_undone(op["id"])
            except Exception as err:
                return "tags", lines, f"could not put the tags back: {err}"
        return "tags back", lines, problem
    if kind == "convert":
        problem = _problem_convert(library, settings, old, new, op["trash_id"])
        lines = [f"the original comes out of the trash: {old}", f"the CBZ it made is removed: {new}"]
        if not problem and not pretend:
            try:
                restored = trash.restore(library, op["trash_id"], settings)
                if restored is None:
                    return "convert", lines, "the original is no longer in the trash"
                fileops.delete(new, settings=settings)
                with library.change():
                    library.give_import(library.newest_import_of(new), restored)  # (the original is that file again, with its score)
                    library.remove_file(new)
                    library.mark_undone(op["id"])
            except Exception as err:
                return "convert", lines, f"could not restore the original: {err}"
        return "restored", lines, problem
    problem = _problem_move(library, old, new)
    lines = [f"from  {new}", f"to    {old}"]
    if not problem and not pretend:
        try:
            fileops.move(new, old, settings=settings)
        except OSError as err:  # nothing moved: the library is as it was
            return "move", lines, f"could not move it back: {err}"
        try:
            analysed = analyse_file(old)
            with library.change():
                library.move_file(new, old, analysed)
                library.mark_undone(op["id"])
        except Exception as err:  # the disk moved and the library did not: put the file back, so that the two agree again
            with contextlib.suppress(OSError):
                fileops.move(old, new, settings=settings)
            return "move", lines, f"the library could not follow ({err}): the file stays where it was"
        organizer._prune_empty_dirs(new)
    return "back", lines, problem


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bdnex undo", description=__doc__,
        epilog="Every `bdnex write` / `move` run (and `import --move`) remembers what it changed. `bdnex undo` lists "
               "the runs; `bdnex undo last` or `bdnex undo <run>` takes one back: renamed files go back to where they were "
               "(in the library too), the tags a run wrote in a CBZ are replaced by the ones the file had, and a CBR or PDF "
               "it converted comes back from the trash. What cannot be taken back: tags written into a PDF, copies, a "
               "converted original that was deleted for good (or emptied from the trash), and files changed or moved "
               "again since (they are listed and left alone).")
    parser.add_argument("batch", nargs="?", help="the run to take back: its name from the list, or `last`")
    add_pretend(parser, "be taken back")
    return parser


def run(argv: list[str], out=sys.stdout) -> int:
    return execute(build_parser().parse_args(argv), out=out)


def execute(args: argparse.Namespace, out=sys.stdout) -> int:
    """``undo`` with its options already read (the web page's tasks call this)."""
    settings = context.settings()
    if settings is None:
        return 1

    on = color.enabled(out)
    with Library.for_settings(settings, readonly=args.batch is None or args.pretend) as library:
        batches = library.batches()
        if args.batch is None:
            if not batches:
                print("No run has changed files yet.", file=out)
                return 0
            for batch in batches:
                left = batch["moves"] - batch["undone"]
                print(f"{color.paint(batch['batch'], 'bold', on)}  {_summary(batch) if left else str(batch['moves']) + ' change(s)'}"
                      + (f", {batch['undone']} taken back" if batch["undone"] else "")
                      + ("" if left else color.paint("  (nothing left to undo)", "dim", on)), file=out)
            print("\n`bdnex undo last` (or `bdnex undo <run>`) takes a run back; add -n to preview.", file=out)
            return 0
        name = batches[0]["batch"] if args.batch == "last" and batches else args.batch
        if name not in {b["batch"] for b in batches}:
            print(f"No such run: {args.batch} (`bdnex undo` lists them).", file=sys.stderr)
            return 1
        organizer = Organizer(library, settings)
        counts = {"back": 0, "skipped": 0}
        for op in library.moves_of(name):
            label, lines, problem = _take_back(op, library, settings, organizer, args.pretend)
            shown = os.path.basename(op["new_path"])
            if problem:
                counts["skipped"] += 1
                print(results.block("skipped", shown, [problem], on), file=out)
                continue
            counts["back"] += 1
            print(results.block("would take back" if args.pretend else label, shown, lines, on), file=out)
        verb = "would be taken back" if args.pretend else "taken back"
        print(f"\n{counts['back']} change(s) {verb}, {counts['skipped']} skipped.", file=out)
        return 0 if not counts["skipped"] else 1
