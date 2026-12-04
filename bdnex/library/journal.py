"""A journal of the library's own edits, for undo and redo.

``with record(library, "label"):`` around a change of the library (a form for many files, a link, a confirm...) notes, with temporary SQLite triggers,
every row that the change inserted, updated or deleted (cascades and upserts included, whatever code made them), and keeps what each was before and
after as one entry of the ``undo_log`` table. :func:`undo` puts the last entry back; :func:`redo` does it again. Only rows of the library are
involved: a comic file is never touched (``bdnex undo`` takes back a ``write`` / ``move`` / ``convert`` run), and an entry is refused when something
else changed its rows since (an import, a task, another program), so a newer change is never overwritten.
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
import zlib
from typing import Any, Iterator, Optional

TABLES = ("publishers", "people", "person_aliases", "person_splits", "genres", "series", "albums", "album_credits", "album_genres", "files", "file_attrs", "album_attrs")  # parents first
KEEP = 50  # entries kept


class Conflict(Exception):
    """The rows of the entry are not as it left them: something else changed them since."""


DERIVED = ("changed_at", "written_at", "komga_at")  # kept by triggers and by `write` / `komga push`, not part of an edit: noting them would make a redo refuse (an undo moves `changed_at` again)


def _columns(conn, table: str) -> list[str]:
    """The columns that can be noted (a BLOB cannot be a JSON value: none of these tables has one)."""
    return [row[1] for row in conn.execute(f"PRAGMA table_info({table})") if (row[2] or "").upper() != "BLOB" and row[1] not in DERIVED]


def _object(prefix: str, columns: list[str]) -> str:
    return "json_object(" + ", ".join(f"'{c}', {prefix}.\"{c}\"" for c in columns) + ")"


def _has(conn, table: str) -> bool:
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone())


class Step:
    """The step being noted: its ``label`` can be set while the block runs, once what it does is known (the name of the album...)."""

    def __init__(self, label: str):
        self.label = label


@contextlib.contextmanager
def record(library, label: str) -> Iterator[Step]:
    """Note what the block changes in the library as one undoable step named ``label`` (nothing is kept when it changed nothing).

    A block inside another one is part of the outer step. A library that has no journal yet (an older schema, read only) is left alone."""
    conn = library.conn
    step = Step(label)
    if getattr(library, "_journaling", False) or not _has(conn, "undo_log"):
        yield step
        return
    library._journaling = True
    columns = {table: _columns(conn, table) for table in TABLES if _has(conn, table)}
    conn.execute("DROP TABLE IF EXISTS temp.j_log")
    conn.execute("CREATE TEMP TABLE j_log (seq INTEGER PRIMARY KEY AUTOINCREMENT, t TEXT, o TEXT, rid INTEGER, old TEXT)")
    for table, cols in columns.items():
        for name, event, ref, old in (("i", "INSERT", "new", "NULL"), ("u", "UPDATE", "old", _object("old", cols)), ("d", "DELETE", "old", _object("old", cols))):
            conn.execute(f"DROP TRIGGER IF EXISTS temp.j_{table}_{name}")
            conn.execute(f"CREATE TEMP TRIGGER j_{table}_{name} AFTER {event} ON main.{table} "
                         f"BEGIN INSERT INTO j_log(t, o, rid, old) VALUES ('{table}', '{event[0]}', {ref}.rowid, {old}); END")
    recursive = conn.execute("PRAGMA recursive_triggers").fetchone()[0]
    conn.execute("PRAGMA recursive_triggers = ON")  # an INSERT OR REPLACE deletes the row it replaces: that is noted too
    try:
        yield step
    finally:
        try:
            conn.execute(f"PRAGMA recursive_triggers = {int(recursive)}")
            ops = _collect(conn, columns)
            for table in columns:
                for name in "iud":
                    conn.execute(f"DROP TRIGGER IF EXISTS temp.j_{table}_{name}")
            conn.execute("DROP TABLE IF EXISTS temp.j_log")
            if ops:
                _save(conn, step.label, ops)
        except sqlite3.Error:  # the journal is a help: never a reason to hide what the block did or raised
            pass
        finally:
            library._journaling = False


def _row(conn, table: str, rowid: int, columns: list[str]) -> Optional[dict[str, Any]]:
    found = conn.execute(f"SELECT {_object(table, columns)} FROM {table} WHERE rowid = ?", (rowid,)).fetchone()
    return json.loads(found[0]) if found else None


def _collect(conn, columns: dict[str, list[str]]) -> list[dict[str, Any]]:
    """The net effect of the block, one entry per row it touched: inserted (``i``), deleted (``d``, the row) or changed (``u``, each column's
    before and after)."""
    first: dict[tuple[str, int], Optional[dict]] = {}
    for _, table, op, rowid, old in conn.execute("SELECT seq, t, o, rid, old FROM j_log ORDER BY seq").fetchall():
        first.setdefault((table, rowid), None if op == "I" else json.loads(old))
    ops: list[dict[str, Any]] = []
    for (table, rowid), before in first.items():
        after = _row(conn, table, rowid, columns[table])
        if before is None and after is None:
            continue
        if before is None:
            ops.append({"t": table, "id": rowid, "i": after})
        elif after is None:
            ops.append({"t": table, "id": rowid, "d": before})
        else:
            changed = {c: [before[c], after[c]] for c in before if before[c] != after.get(c)}
            if changed:
                ops.append({"t": table, "id": rowid, "u": changed})
    return ops


def _save(conn, label: str, ops: list[dict[str, Any]]) -> None:
    packed = zlib.compress(json.dumps(ops, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    with conn:
        conn.execute("DELETE FROM undo_log WHERE state = 'undone'")  # a new edit ends the redo line
        conn.execute("INSERT INTO undo_log(label, ops) VALUES (?, ?)", (label, packed))
        conn.execute("DELETE FROM undo_log WHERE id NOT IN (SELECT id FROM undo_log ORDER BY id DESC LIMIT ?)", (KEEP,))


def status(library) -> dict[str, Optional[dict[str, Any]]]:
    """``{"undo": the step that Undo would take back, "redo": the one Redo would do again}`` (each ``{id, label, at}`` or ``None``)."""
    conn = library.conn
    if not _has(conn, "undo_log"):
        return {"undo": None, "redo": None}

    def one(sql: str) -> Optional[dict[str, Any]]:
        found = conn.execute(sql).fetchone()
        return {"id": found[0], "label": found[1], "at": found[2]} if found else None

    return {"undo": one("SELECT id, label, at FROM undo_log WHERE state = 'done' ORDER BY id DESC LIMIT 1"),
            "redo": one("SELECT id, label, at FROM undo_log WHERE state = 'undone' ORDER BY id ASC LIMIT 1")}


def undo(library) -> dict[str, Any]:
    """Take the last step back. ``Conflict`` when something else changed its rows since (nothing is changed then); ``LookupError`` when there is none."""
    return _turn(library, "done", "DESC", back=True)


def redo(library) -> dict[str, Any]:
    """Do the step that was taken back again (same rules)."""
    return _turn(library, "undone", "ASC", back=False)


def _turn(library, state: str, order: str, back: bool) -> dict[str, Any]:
    conn = library.conn
    found = conn.execute(f"SELECT id, label, ops FROM undo_log WHERE state = ? ORDER BY id {order} LIMIT 1", (state,)).fetchone() if _has(conn, "undo_log") else None
    if found is None:
        raise LookupError("nothing to undo" if back else "nothing to redo")
    entry_id, label, packed = found
    ops = json.loads(zlib.decompress(packed).decode("utf-8"))
    columns = {table: _columns(conn, table) for table in TABLES if _has(conn, table)}
    problems = _conflicts(conn, ops, columns, back)
    if problems:
        raise Conflict(f"“{label}” cannot be {'undone' if back else 'redone'}: " + "; ".join(problems[:3]) +
                       (f" (and {len(problems) - 3} more)" if len(problems) > 3 else "") + ". Something else changed these rows since (an import, a task, the terminal).")
    rank = {table: n for n, table in enumerate(TABLES)}
    with conn:
        conn.execute("PRAGMA defer_foreign_keys = ON")
        inserts = [op for op in ops if ("d" in op if back else "i" in op)]
        updates = [op for op in ops if "u" in op]
        deletes = [op for op in ops if ("i" in op if back else "d" in op)]
        for op in sorted(inserts, key=lambda o: rank[o["t"]]):
            row = op["d"] if back else op["i"]
            names = list(row)
            conn.execute(f"INSERT INTO {op['t']}(rowid, {', '.join(chr(34) + c + chr(34) for c in names)}) VALUES (?, {', '.join('?' * len(names))})",
                         [op["id"], *(row[c] for c in names)])
        for op in updates:
            sets = {c: pair[0 if back else 1] for c, pair in op["u"].items()}
            conn.execute(f"UPDATE {op['t']} SET {', '.join(chr(34) + c + chr(34) + ' = ?' for c in sets)} WHERE rowid = ?", [*sets.values(), op["id"]])
        for op in sorted(deletes, key=lambda o: -rank[o["t"]]):
            conn.execute(f"DELETE FROM {op['t']} WHERE rowid = ?", (op["id"],))
        conn.execute("UPDATE undo_log SET state = ? WHERE id = ?", ("undone" if back else "done", entry_id))
    return {"label": label, "rows": len(ops), "id": entry_id}


def _conflicts(conn, ops: list[dict[str, Any]], columns: dict[str, list[str]], back: bool) -> list[str]:
    """What is not as the entry left it (when undoing) or as it was before it (when redoing)."""
    problems: list[str] = []
    for op in ops:
        table, rowid = op["t"], op["id"]
        current = _row(conn, table, rowid, columns[table]) if table in columns else None
        if "u" in op:
            wanted = {c: pair[1 if back else 0] for c, pair in op["u"].items()}
            if current is None or any(current.get(c) != v for c, v in wanted.items()):
                problems.append(f"{table} #{rowid} is not as expected")
        elif ("i" in op) == back:  # the row exists in the state the entry left, and has to go
            if current is None:
                problems.append(f"{table} #{rowid} is gone")
        elif current is not None:  # the row is missing in the state the entry left, and has to come back
            problems.append(f"{table} #{rowid} exists again")
    return problems
