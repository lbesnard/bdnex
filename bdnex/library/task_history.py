"""The runs of the web page's tasks, in a small database of their own beside the library (``<library>.tasks.sqlite``).

Not in the library: it is only a history. Restoring a backup of the library or emptying it keeps the list of what ran, and writing
it never gets in the way of the library file. Each call opens its own connection (tasks run in threads), and the output of a run is
stored compressed.
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
import zlib
from pathlib import Path
from typing import Any, Iterator, Optional

ACTIVE = ("running", "queued")
_COLUMNS = ("id", "command", "label", "argv", "status", "started", "finished", "exit_code")


class TaskHistory:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        with self._open() as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS runs (id INTEGER PRIMARY KEY, command TEXT NOT NULL, label TEXT NOT NULL, argv TEXT NOT NULL, "
                         "status TEXT NOT NULL, started REAL, finished REAL, exit_code INTEGER, output BLOB)")
            if "files" not in {row[1] for row in conn.execute("PRAGMA table_info(runs)")}:  # (a history made before the outcomes of files were kept as data)
                conn.execute("ALTER TABLE runs ADD COLUMN files BLOB")

    @contextlib.contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=10)
        try:
            with conn:  # commit, or roll back on an error
                yield conn
        finally:
            conn.close()

    def save(self, record: dict[str, Any]) -> None:
        """Add a run, or bring the stored one up to date. ``record``: the columns and ``lines``, the output."""
        values = [json.dumps(record["argv"]) if name == "argv" else record.get(name) for name in _COLUMNS]
        output = zlib.compress("\n".join(record["lines"]).encode("utf-8", errors="replace")) if record["lines"] else None
        files = zlib.compress(json.dumps(record["files"]).encode("utf-8")) if record.get("files") else None
        with self._open() as conn:
            conn.execute(f"INSERT OR REPLACE INTO runs ({', '.join(_COLUMNS)}, output, files) VALUES ({', '.join('?' * (len(_COLUMNS) + 2))})", [*values, output, files])

    def get(self, run_id: int) -> Optional[dict[str, Any]]:
        with self._open() as conn:
            row = conn.execute(f"SELECT {', '.join(_COLUMNS)}, output, files FROM runs WHERE id = ?", (run_id,)).fetchone()
        return None if row is None else self._record(row[:-2], row[-2], row[-1])

    def page(self, before: Optional[int] = None, limit: int = 50) -> list[dict[str, Any]]:
        """Finished runs, newest first, without their output. ``before``: only those with a lower number (the next page)."""
        with self._open() as conn:
            rows = conn.execute(f"SELECT {', '.join(_COLUMNS)} FROM runs WHERE status NOT IN ({', '.join('?' * len(ACTIVE))}) AND id < ? "
                                "ORDER BY id DESC LIMIT ?", (*ACTIVE, before if before is not None else 2 ** 62, limit)).fetchall()
        return [self._record(row, None) for row in rows]

    def unfinished(self) -> list[dict[str, Any]]:
        """The runs that were going or waiting when the last server stopped."""
        with self._open() as conn:
            ids = [row[0] for row in conn.execute(f"SELECT id FROM runs WHERE status IN ({', '.join('?' * len(ACTIVE))}) ORDER BY id", ACTIVE)]
        return [record for record in map(self.get, ids) if record]

    def last_id(self) -> int:
        with self._open() as conn:
            return conn.execute("SELECT COALESCE(MAX(id), 0) FROM runs").fetchone()[0]

    def forget_before(self, moment: float) -> int:
        """Remove the runs that ended before ``moment`` (seconds since the epoch). Returns how many."""
        with self._open() as conn:
            return conn.execute(f"DELETE FROM runs WHERE status NOT IN ({', '.join('?' * len(ACTIVE))}) AND COALESCE(finished, started, 0) < ?",
                                (*ACTIVE, moment)).rowcount

    @staticmethod
    def _record(row, output: Optional[bytes], files: Optional[bytes] = None) -> dict[str, Any]:
        record = dict(zip(_COLUMNS, row))
        record["argv"] = json.loads(record["argv"])
        record["lines"] = zlib.decompress(output).decode("utf-8").split("\n") if output else []
        record["files"] = json.loads(zlib.decompress(files).decode("utf-8")) if files else []
        return record
