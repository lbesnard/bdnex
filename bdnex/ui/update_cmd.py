"""``bdnex update``: read the files again, for what was changed outside bdnex."""

from __future__ import annotations

import argparse
import datetime
import os
import re
import sys
import time

from bdnex.formatting import human_duration, human_size
from bdnex.library import Library
from bdnex.library.database import analyse_many
from bdnex.library.query import QueryError
from bdnex.ui import color, context, results
from bdnex.ui.output import Bar, add_pretend, add_workers


def changed_on_disk(row: dict) -> str:
    """Why the file needs reading again (``""``: it is as recorded; ``"missing"``: it is not there)."""
    try:
        stat = os.stat(row["path"])
    except OSError:
        return "missing"
    if stat.st_size != row["size"]:
        return f"size {human_size(row['size'])} -> {human_size(stat.st_size)}"
    if row.get("mtime") is not None and abs(stat.st_mtime - row["mtime"]) > 1:
        return "modified"
    return ""


class Age(float):
    """An age in seconds that still says how it was written (`2d`), for the messages."""

    def __new__(cls, seconds: float, text: str):
        age = super().__new__(cls, seconds)
        age.text = text
        return age


def _age(text: str) -> Age:
    """``30m``, ``10h``, ``2d`` as seconds."""
    match = re.fullmatch(r"(\d+(?:\.\d+)?)([mhd])", text.strip().lower())
    if not match:
        raise argparse.ArgumentTypeError(f"{text!r} is not an age: use minutes, hours or days, like 30m, 10h, 2d")
    return Age(float(match.group(1)) * {"m": 60, "h": 3600, "d": 86400}[match.group(2)], text)


def _started(results):
    """The same results, with the workers already started: the first one is waited for (a pool forks its processes when it is first
    used), so whatever is closed before this call is closed when they are born."""
    import itertools

    first = list(itertools.islice(results, 1))
    return itertools.chain(first, results)


def _read_before(stamp, seconds: float) -> bool:
    """True when the file was last read more than ``seconds`` ago (or never: no date). The library's date is UTC."""
    if not stamp:
        return True
    try:
        when = datetime.datetime.strptime(str(stamp)[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=datetime.timezone.utc)
    except ValueError:
        return True
    return (datetime.datetime.now(datetime.timezone.utc) - when).total_seconds() > seconds


STAT_THREADS = 16  # a stat waits on the disk: on a spinning or network drive many at once finish much sooner than one by one
BAR_FROM = 200  # fewer files than this are looked at before the eye can follow


def _looked_at(rows: list[dict], out) -> list[str]:
    """``changed_on_disk`` of every row, in order. With thousands of files on a slow disk this alone takes a minute, and the
    command used to say nothing until it was over: it says what it does and how far it is."""
    if len(rows) < BAR_FROM:
        return [changed_on_disk(row) for row in rows]
    from concurrent.futures import ThreadPoolExecutor

    print(f"Looking at {len(rows)} file(s) on the disk (size and date)...", file=out, flush=True)
    bar = Bar(len(rows), "Looking", stream=sys.stderr)
    started, found = time.monotonic(), []
    with ThreadPoolExecutor(max_workers=STAT_THREADS) as pool:
        for row, why in zip(rows, pool.map(changed_on_disk, rows)):
            bar.update(os.path.basename(row["path"]))
            found.append(why)
    bar.finish(bar.line(f"done in {human_duration(time.monotonic() - started)}") if bar.tty else "")
    return found


def differences(before: dict, info, md5: str) -> list[str]:
    """What reading the file again found different, in words."""
    found = []
    if md5 != before["md5"]:
        found.append("content changed")
    if info.page_count != before["page_count"]:
        found.append(f"pages {before['page_count']} -> {info.page_count}")
    if bool(info.corrupted) != bool(before["corrupted"]):
        found.append("now damaged" if info.corrupted else "no longer damaged")
    if bool(info.has_metadata) != bool(before["has_metadata"]):
        found.append("its own ComicInfo.xml appeared" if info.has_metadata else "its own ComicInfo.xml is gone")
    elif (info.embedded or None) != (before.get("embedded") or None):
        found.append("its own tags changed")
    return found


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bdnex update", description=__doc__,
        epilog="The opposite of `bdnex write`: where `write` puts the library's metadata into the files, `update` records "
               "what the files are now (size, checksum, pages, damage, their own ComicInfo.xml) after you changed them "
               "with another tool. By default only the files whose size or date differs from what was recorded are read; "
               "--all reads every file of the query. The albums are not touched, and no file is changed. A file that is "
               "gone is listed (`bdnex relocate --find` finds moved files).")
    parser.add_argument("query", nargs="*", help="only these files, same terms as `bdnex ls --files`")
    parser.add_argument("--all", action="store_true", help="read every file of the query, not only the ones that changed")
    parser.add_argument("--not-read-for", metavar="AGE", type=_age, help="skip the files read in the last AGE (`30m`, `10h`, `2d`): to go on with a long "
                        "`--all` that was stopped (every file read is recorded as it is read, so a Ctrl-C loses nothing)")
    add_pretend(parser, "be read again")
    add_workers(parser, "files read")
    return parser


def run(argv: list[str], out=sys.stdout) -> int:
    return execute(build_parser().parse_args(argv), out=out)


def execute(args: argparse.Namespace, out=sys.stdout) -> int:
    """``update`` with its options already read (the web page's tasks call this)."""
    settings = context.settings()
    if settings is None:
        return 1
    on = color.enabled(out)
    from bdnex.importer.pipeline import resolve_workers

    with Library.for_settings(settings, readonly=args.pretend) as library:
        try:
            rows = library.query(args.query, files=True)
        except QueryError as err:
            return context.bad_query(err)
        if args.not_read_for is not None:
            stamps = {r[0]: r[1] for r in library.conn.execute("SELECT id, checked FROM files")}  # when each file was last read (UTC)
            rows = [row for row in rows if _read_before(stamps.get(row.get("file_id")), args.not_read_for)]
            print(f"{len(rows)} file(s) not read in the last {args.not_read_for.text}.", file=out, flush=True)
        todo, missing = [], []
        for row, why in zip(rows, _looked_at(rows, out)):
            if why != "missing" and args.all:
                why = why or "asked for"
            if why == "missing":
                missing.append(row["path"])
            elif why:
                todo.append((row, why))
    updated = unchanged = failed = valid = damaged = 0
    if args.pretend:
        for row, why in todo:
            print(results.head("would read", f"{row['path']}  ({why})", on), file=out)
    else:
        workers = resolve_workers(args.workers if args.workers is not None else settings.import_.workers)
        by_path = {row["path"]: row for row, _ in todo}
        # a slow disk and a big RAR make this long: say what is being read, how far, and how long is left
        bar = Bar(len(todo), "Reading", stream=sys.stderr)
        started = time.monotonic()
        print(f"Reading {len(todo)} file(s), {workers} at a time (each archive is tested whole: a CBR with `unrar t`, a CBZ page by page)...", file=out, flush=True)
        # The workers are forked here, with the library closed: a forked process that inherits an open SQLite connection is what SQLite's
        # documentation warns against (the child's copy of the file locks and of the write-ahead log is not the parent's), and these
        # workers never needed it. The library is opened again to record what they read.
        found_all = _started(analyse_many([row["path"] for row, _ in todo], workers))
        with Library.for_settings(settings, sync_sources=False) as library:
            for path, found in found_all:
                bar.update(os.path.basename(path))
                if isinstance(found, Exception):
                    failed += 1
                    bar.say(results.block("failed", path, [str(found)], on), stream=out)
                    continue
                info, md5 = found
                library.add_analysed(info, md5)
                if info.corrupted:
                    damaged += 1
                    bar.say(results.block("damaged", path, [info.problem or "damaged"], on, "failed"), stream=out)
                else:
                    valid += 1
                what = differences(by_path[path], info, md5)
                if what:
                    updated += 1
                    if not info.corrupted:  # a damaged file was just shown, with its reason
                        bar.say(results.block("updated", path, what, on), stream=out)
                else:
                    unchanged += 1
        # a short run draws the bar and wipes it before the eye can read it: keep the last state on the screen, with the time it took
        bar.finish(bar.line(f"done in {human_duration(time.monotonic() - started)}") if bar.tty else "")
    for path in missing[:20]:
        print(results.head("missing", path, on), file=out)
    if len(missing) > 20:
        print(f"... and {len(missing) - 20} more missing files", file=out)
    verb = "would be read" if args.pretend else "read"
    print(results.footer([(f"{len(todo) if args.pretend else updated + unchanged} {verb}", "updated"),
                          *([(f"{valid} valid", "updated"), (f"{damaged} damaged", "failed" if damaged else "unchanged"),
                             (f"{updated} different", "updated")] if not args.pretend else []),
                          *([(f"{len(missing)} missing", "failed")] if missing else []),
                          *([(f"{failed} failed", "failed")] if failed else [])], on, f"{len(rows)} file(s): "), file=out)
    if missing:
        print("`bdnex relocate --find FOLDER` finds files that were only moved or renamed.", file=out)
    return 1 if failed else 0
