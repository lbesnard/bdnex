"""``bdnex backup``: a copy of the library file, kept in ``backups/`` beside it (gzipped, checked before it is kept)."""

from __future__ import annotations

import argparse
import sys

from bdnex.formatting import human_size
from bdnex.library import backup
from bdnex.ui import color, context, results


def run(argv: list[str], out=sys.stdout) -> int:
    parser = argparse.ArgumentParser(
        prog="bdnex backup", description=__doc__,
        epilog="`bdnex serve` makes a copy by itself every `backup.every_hours` when the library changed, and a command makes the first one "
               "when there is none; this makes one now (also when nothing changed). To go back to one: stop everything that uses the library, "
               "`gunzip -k` the copy, and put it in place of `bdnex.sqlite` (the guide, Backups, has the steps). The settings are `backup.*`.")
    parser.add_argument("--list", action="store_true", help="list the copies and say when the next one is due; make none")
    args = parser.parse_args(argv)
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
    result = backup.make(settings, "asked")
    if result.skipped:
        print(result.message, file=out)
        return 0
    print(results.head("done" if result.ok else "failed", result.message, on), file=out)
    return 0 if result.ok else 1
