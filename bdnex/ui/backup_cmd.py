"""``bdnex backup``: a copy of the library file, kept in ``backups/`` beside it (gzipped, checked before it is kept), and the way back to one."""

from __future__ import annotations

import argparse
import sys

from bdnex.formatting import human_size
from bdnex.library import backup
from bdnex.ui import color, context, results
from bdnex.ui.prompts import NeedsTerminal, new_prompter


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bdnex backup", description=__doc__,
        epilog="`bdnex serve` makes a copy by itself every `backup.every_hours` when the library changed, and a command makes the first one "
               "when there is none; this makes one now (also when nothing changed). `--restore` goes back to one (stop imports and other commands first). The settings are `backup.*`.")
    parser.add_argument("--list", action="store_true", help="list the copies and say when the next one is due; make none")
    parser.add_argument("--restore", metavar="NAME", help="put the library back as this copy has it (a name from --list). The library as it is now is "
                        "copied first, so it can be taken back")
    parser.add_argument("--force", action="store_true", help="with --restore: do not ask first")
    return parser


def run(argv: list[str], out=sys.stdout) -> int:
    return execute(build_parser().parse_args(argv), out=out)


def execute(args: argparse.Namespace, out=sys.stdout) -> int:
    """``backup`` with its options already read (the web page's tasks call this)."""
    settings = context.settings()
    if settings is None:
        return 1
    if not context.has_library(settings, "nothing to back up."):
        return 1
    on = color.enabled(out)
    folder = backup.folder_of(settings)
    if args.list:
        kept = backup.copies(folder)
        for path in kept:
            print(results.head("", f"{path.name}  {human_size(path.stat().st_size)}", on, "note"), file=out)
        state = backup.read_state(folder)
        print(f"\n{len(kept)} copy(ies) in {folder}; every {settings.backup.every_hours} h when the library changed, the last {settings.backup.keep_days} days kept"
              + ("" if settings.backup.enabled else " (backup.enabled is false: `bdnex serve` makes none)"), file=out)
        if state.get("error"):
            print(color.paint("The last try failed: " + state["error"], "red", on), file=out)
        return 0
    if args.restore:
        if not args.force:
            question = f"Put the library back as {args.restore} has it? What changed since that copy is no longer in the library."
            try:
                sure = new_prompter().confirm(question)
            except NeedsTerminal as err:
                print(f"{err}\nAdd --force to restore without being asked.", file=out)
                return 1
            if not sure:
                print("Nothing was changed.", file=out)
                return 0
        result = backup.restore(settings, args.restore)
        print(results.head("done" if result.ok else "failed", result.message, on), file=out)
        return 0 if result.ok else 1
    result = backup.make(settings, "asked")
    if result.skipped:
        print(result.message, file=out)
        return 0
    print(results.head("done" if result.ok else "failed", result.message, on), file=out)
    return 0 if result.ok else 1
