"""Copy what can still be read of a damaged bdnex library into a new, clean file.

    python3 tools/salvage_library.py DAMAGED.sqlite NEW.sqlite [--skip TABLE,TABLE]

Never changes DAMAGED (it is opened read-only; work on a COPY of the library made while nothing used it: stop bdnex first). NEW must not exist.

What it does, like SQLite's own ``.recover`` but with the standard library only:
  1. creates NEW with the same tables, in the same order, and the same ``user_version``;
  2. copies each table as a whole; a table whose copy fails on a damaged page is copied again row by row (by rowid), skipping what cannot be
     read, and says how many rows were lost;
  3. rebuilds every index, trigger and view from the copied rows (a damaged index is just rebuilt: it holds nothing the table does not);
  4. checks NEW (``PRAGMA quick_check``, ``foreign_key_check``) and prints a report.

``--skip``: tables not copied at all (for instance ``undo_log``: the undo history is of no use after a repair).
Exit code 0 when NEW is fine, 1 when something is wrong with it, 2 for a wrong command line.
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
import time
from typing import Optional
from urllib.parse import quote

CHUNK = 5000  # rows copied at a time when a table has to be read row by row


def tables_of(conn) -> list[tuple[str, str]]:
    return [(n, s) for n, s in conn.execute("SELECT name, sql FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY rowid")]


def create_all(source, target) -> list[str]:
    """Create the tables of ``source`` in ``target``; return the SQL of the indexes, triggers and views (made after the data is in)."""
    later = []
    for name, sql in tables_of(source):
        target.execute(sql)
    for kind, sql in source.execute("SELECT type, sql FROM sqlite_master WHERE type IN ('index', 'trigger', 'view') AND sql IS NOT NULL ORDER BY rowid"):
        later.append(sql)  # (an index made for a PRIMARY KEY or UNIQUE has no sql: the table's own definition makes it)
    return later


def columns_of(conn, table: str) -> list[str]:
    return [row[1] for row in conn.execute(f'PRAGMA main.table_info("{table}")')]


def copy_whole(target, table: str) -> int:
    columns = ", ".join(f'"{c}"' for c in columns_of(target, table))
    before = target.total_changes
    target.execute(f'INSERT INTO main."{table}"({columns}) SELECT {columns} FROM old."{table}"')
    return target.total_changes - before


def _readable(target, table: str, after: int) -> bool:
    """Can the first row above ``after`` be read (or is there none)?"""
    try:
        target.execute(f'SELECT rowid FROM old."{table}" WHERE rowid > ? ORDER BY rowid LIMIT 1', (after,)).fetchall()
        return True
    except sqlite3.DatabaseError:
        target.rollback()
        return False


def _first_readable(target, table: str, bad: int) -> Optional[int]:
    """Where the walk can go on when the row above ``bad`` cannot be read: gallop up (1, 2, 4... rowids) to a place that reads, then bisect back to the
    first one that does, so that no readable row is stepped over. ``None``: nothing readable above (the damage runs to the end of the table)."""
    low, step = bad, 1
    while True:
        high = low + step
        if high > (1 << 40):
            return None
        if _readable(target, table, high):
            break
        low, step = high, step * 2
    while high - low > 1:
        middle = (low + high) // 2
        if _readable(target, table, middle):
            high = middle
        else:
            low = middle
    return high


def copy_by_rows(target, table: str, say) -> tuple[int, int, Optional[int]]:
    """Row by row, from the lowest rowid up: ``(copied, rowids stepped over, the rowid above which nothing could be read or None)``. A read that reaches a damaged page fails; the chunk is halved until the rows
    before the damage are read, and a row that cannot be read alone is stepped over: the walk goes on at the first rowid above the damage that reads (or
    stops when there is none: the damage runs to the end of the table, which is where the newest rows, and the pages that were written last, are)."""
    names = columns_of(target, table)
    columns = ", ".join(f'"{c}"' for c in names)
    insert = f'INSERT OR IGNORE INTO main."{table}"({columns}) VALUES ({", ".join("?" * len(names))})'
    copied, stepped, last, limit = 0, 0, -1, CHUNK
    while True:
        try:
            rows = target.execute(f'SELECT rowid, {columns} FROM old."{table}" WHERE rowid > ? ORDER BY rowid LIMIT ?', (last, limit)).fetchall()
        except sqlite3.DatabaseError:
            target.rollback()  # (a read that met a damaged page leaves the connection in an error state until the transaction ends: nothing is pending)
            if limit > 1:
                limit //= 2
                continue
            above = _first_readable(target, table, last)
            if above is None:
                return copied, stepped, last  # the damage runs to the end of the table: what is above `last` cannot be told
            stepped += above - last
            last = above
            limit = 1
            continue
        limit = min(limit * 2, CHUNK)
        if not rows:
            break
        target.executemany(insert, [tuple(r)[1:] for r in rows])
        target.commit()
        copied += len(rows)
        last = rows[-1][0]
        if copied % 20000 < len(rows):
            say(f"    {table}: {copied:,} rows so far")
    return copied, stepped, None


def fill_from(target, backup_path: str, tables: list[str], say) -> None:
    """Add to the tables that were damaged the rows a backup has and the copy has not (``INSERT OR IGNORE``: a row of the copy, which is newer, is never
    replaced), then take out what points at nothing (a file that was added after the backup, a row of a file removed since)."""
    if not tables:
        return
    plain = backup_path
    temporary = None
    if backup_path.endswith(".gz"):
        import gzip
        import shutil

        temporary = plain = os.path.abspath(target.execute("PRAGMA database_list").fetchone()[2]) + ".fill.tmp"
        say(f"  unpacking {os.path.basename(backup_path)}…")
        with gzip.open(backup_path, "rb") as packed, open(temporary, "wb") as unpacked:
            shutil.copyfileobj(packed, unpacked, 1024 * 1024)
    try:
        target.execute(f"ATTACH DATABASE 'file:{quote(os.path.abspath(plain))}?mode=ro' AS backup")
        have = {r[0] for r in target.execute("SELECT name FROM backup.sqlite_master WHERE type = 'table'")}
        for name in tables:
            if name not in have:
                say(f"  {name}: not in the backup")
                continue
            columns = ", ".join(f'"{c}"' for c in columns_of(target, name))
            before = target.execute(f'SELECT COUNT(*) FROM main."{name}"').fetchone()[0]
            target.execute(f'INSERT OR IGNORE INTO main."{name}"({columns}) SELECT {columns} FROM backup."{name}"')
            removed = 0
            for row in target.execute(f'PRAGMA main.foreign_key_check("{name}")').fetchall():
                target.execute(f'DELETE FROM main."{name}" WHERE rowid = ?', (row[1],))
                removed += 1
            after = target.execute(f'SELECT COUNT(*) FROM main."{name}"').fetchone()[0]
            target.commit()
            say(f"  {name}: {after - before + removed:,} rows added from the backup ({removed:,} dropped because their file or album is not in this library); now {after:,}")
        target.execute("DETACH DATABASE backup")
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)


def salvage(source_path: str, target_path: str, skip: set[str], out=sys.stdout, fill: Optional[str] = None) -> int:
    def say(text: str) -> None:
        print(text, file=out, flush=True)

    if os.path.exists(target_path):
        say(f"{target_path} exists: choose a name that does not")
        return 2
    source = sqlite3.connect(f"file:{os.path.abspath(source_path)}?mode=ro", uri=True)
    target = sqlite3.connect(f"file:{quote(os.path.abspath(target_path))}", uri=True)  # (a URI: the damaged file is attached read-only below)
    target.execute("PRAGMA journal_mode = DELETE")
    target.execute("PRAGMA synchronous = OFF")  # a copy being made: if it is interrupted it is made again
    target.execute("PRAGMA foreign_keys = OFF")
    target.execute(f"PRAGMA user_version = {int(source.execute('PRAGMA user_version').fetchone()[0])}")
    later = create_all(source, target)
    source.close()
    target.commit()
    target.execute(f"ATTACH DATABASE 'file:{quote(os.path.abspath(source_path))}?mode=ro' AS old")  # (read through the target's connection: one transaction)
    report, damaged = [], []
    started = time.monotonic()
    for name, _ in tables_of(target):
        if name in skip:
            report.append((name, "skipped", 0, 0))
            say(f"  {name}: skipped")
            continue
        try:
            total = target.execute(f'SELECT COUNT(*) FROM old."{name}"').fetchone()[0]
        except sqlite3.DatabaseError:
            total = None
        try:
            copied = copy_whole(target, name)
            target.commit()
            report.append((name, "ok", copied, 0))
            say(f"  {name}: {copied:,} rows")
        except sqlite3.DatabaseError as err:
            target.rollback()
            say(f"  {name}: damaged ({err}): copying row by row")
            target.execute(f'DELETE FROM main."{name}"')
            copied, ranges, cut = copy_by_rows(target, name, say)
            target.commit()
            report.append((name, "damaged", copied, ranges))
            damaged.append(name)
            if cut is not None:
                say(f"  {name}: {copied:,} rows copied; EVERYTHING ABOVE ROWID {cut:,} IS UNREADABLE (the damage runs to the end of the table: how many rows "
                    "that is cannot be told; `--fill-from` a backup brings back what it has)")
            else:
                lost = f"{total - copied:,} lost" if total is not None and total >= copied else f"about {ranges:,} lost"  # (the count of a damaged table can fail too)
                say(f"  {name}: {copied:,} rows copied, {lost} ({ranges:,} unreadable row(s) stepped over)")
    seq = [r for r in target.execute("SELECT name FROM old.sqlite_master WHERE name = 'sqlite_sequence'")]
    if seq:
        try:
            target.execute("INSERT OR REPLACE INTO main.sqlite_sequence SELECT * FROM old.sqlite_sequence")
            target.commit()
        except sqlite3.DatabaseError as err:
            say(f"  sqlite_sequence: not copied ({err}): the counters start again from the rows copied")
    target.execute("DETACH DATABASE old")
    if fill:
        say(f"\nfilling the damaged tables from {fill}:")
        fill_from(target, fill, damaged, say)
    for sql in later:
        try:
            target.execute(sql)
        except sqlite3.Error as err:
            say(f"  not rebuilt: {sql[:60]}… ({err})")
    target.commit()
    check = target.execute("PRAGMA quick_check").fetchone()[0]
    broken = target.execute("PRAGMA foreign_key_check").fetchall()
    target.close()
    say(f"\nquick_check of {target_path}: {check}")
    if broken:
        say(f"foreign keys that point at nothing: {len(broken)} (rows kept; look at them with `PRAGMA foreign_key_check`)")
    say(f"done in {time.monotonic() - started:.0f} s")
    return 0 if check == "ok" else 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("damaged")
    parser.add_argument("new")
    parser.add_argument("--skip", default="", help="tables not copied, separated by commas (for instance undo_log)")
    parser.add_argument("--fill-from", default="", metavar="BACKUP", help="a backup of the library (a .sqlite or a .sqlite.gz from backups/): the rows it has "
                        "that the damaged tables lost are added (the rows of the copy are never replaced)")
    args = parser.parse_args(argv)
    if not os.path.exists(args.damaged):
        print(f"{args.damaged}: no such file")
        return 2
    return salvage(args.damaged, args.new, {t for t in args.skip.split(",") if t}, fill=args.fill_from or None)


if __name__ == "__main__":
    sys.exit(main())
