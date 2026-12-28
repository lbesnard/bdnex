"""``bdnex duplicates --ai``: ask a language model which groups of copies are one book (``library/dupes_ai.py``). It changes no file; ``--apply`` does what it said."""

from __future__ import annotations

import os
import sys

from bdnex.importer import ai
from bdnex.library import Library, dupes, dupes_ai, journal
from bdnex.ui import color, context


def _show(group, entry, on: bool, out) -> None:
    print(f"    {color.role('keep', 'good', on)}   {os.path.basename(group.best['path'])} ({group.reason})", file=out)
    for row in group.others:
        print(f"    {color.role('trash', 'bad', on)}  {os.path.basename(row['path'])}", file=out)
    print(f"    {entry['why']}", file=out, flush=True)


def run_ai(args, settings, out=sys.stdout, model=None) -> int:
    if not context.has_library(settings, "nothing to compare."):
        return 1
    on = color.enabled(out)
    if args.apply:
        return _apply(args, settings, on, out)
    try:
        model = model or ai.model_for(settings, need_key=not args.pretend)
    except ai.AiError as err:
        print(f"The AI cannot be asked: {err}", file=sys.stderr)
        return 1
    count, stopped = {dupes_ai.SAME: 0, dupes_ai.LEFT: 0}, ""
    with Library.for_settings(settings, readonly=args.pretend) as library:
        kept, found = dupes_ai.Kept(settings), dupes_ai.groups(library, settings)
        waiting = dupes_ai.to_ask(found, kept, model, args.again)
        print(f"{color.role(str(len(waiting)), 'count', on)} group(s) of copies for {model.name}: about ${dupes_ai.estimate(model, waiting):.2f}, and it stops at "
              f"${settings.ai.max_cost:.2f} (`ai.max_cost`). {sum(1 for g in found if g.mine)} other(s) are left for you by the rules.", file=out)
        if args.pretend or not waiting:
            return 0
        print(f"The names of the files (with their folder), their tags and sizes are sent to {model.provider}. No picture is: bdnex compares the covers. No file is changed.", file=out)
        try:
            for number, group in enumerate(waiting, start=1):
                if model.spent >= settings.ai.max_cost:
                    stopped = f"Stopped at ${settings.ai.max_cost:.2f} (`ai.max_cost`), {len(waiting) - number + 1} group(s) left: the next run goes on."
                    break
                entry = dupes_ai.ask(library, settings, model, group)
                kept.add(entry)
                count[entry["answer"]] += 1
                print(f"[{number}/{len(waiting)}] {color.role(group.title, 'path', on)}", file=out)
                if entry["answer"] == dupes_ai.SAME:
                    _show(group, entry, on, out)
                else:
                    print(f"    {color.role('left for you', 'warn', on)}: {entry['why']}", file=out, flush=True)
        except ai.AiError as err:
            stopped = f"Stopped: {err}"
        except KeyboardInterrupt:
            stopped = "Interrupted: the answers are kept, the next run goes on."
    print(f"\n{count[dupes_ai.SAME]} group(s) can be settled, {count[dupes_ai.LEFT]} left for you. ${model.spent:.2f} spent. No file was changed: look at the list on the Duplicates page, or "
          "`bdnex duplicates --ai --apply` does it.", file=out)
    if stopped:
        print(stopped, file=out)
    return 1 if stopped.startswith("Stopped:") else 0


def _apply(args, settings, on: bool, out) -> int:
    failed = trashed = 0
    with Library.for_settings(settings, readonly=args.pretend) as library:
        ready = dupes_ai.ready(dupes_ai.groups(library, settings), dupes_ai.Kept(settings))
        if not ready:
            print("No answer of the AI waits: run `bdnex duplicates --ai` first (an answer is dropped when one of its files changed).", file=out)
            return 0
        if args.pretend:
            for group, entry in ready:
                print(color.role(group.title, "path", on), file=out)
                _show(group, entry, on, out)
            return 0
        with journal.record(library, f"Trash the copies of {len(ready)} group(s) (AI)"):
            for group, entry in ready:
                print(color.role(group.title, "path", on), file=out)
                try:
                    trashed += dupes_ai.apply(library, settings, group)["trashed"]
                    _show(group, entry, on, out)
                except (dupes.Refused, OSError, ValueError) as err:  # (one group that cannot: said, the others go on)
                    failed += 1
                    print(f"    {color.role('not done', 'bad', on)}: {err}", file=out)
    print(f"\n{trashed} file(s) moved to the trash (`bdnex trash` restores them)" + (f"; {failed} group(s) could not be done" if failed else "") + ".", file=out)
    return 1 if failed else 0
