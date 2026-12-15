"""Where files are: stored paths (relative, `@alias/…`, absolute), the import sources and where copies came from.

A part of :class:`~bdnex.library.database.Library` (the only class that uses it)."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
from typing import Any, Optional

from bdnex.library.common import LibraryRootError

logger = logging.getLogger("bdnex.library.database")  # (one name for the whole library, as it is filtered by it)

class PathsStore:
    """Where files are: stored paths (relative, `@alias/…`, absolute), the import sources and where copies came from."""

    # ------------------------------------------------------------------ paths
    def _load_roots(self) -> None:
        self.roots: dict[str, str] = {row["alias"]: row["path"] for row in self.conn.execute("SELECT alias, path FROM roots")}

    def _store(self, path) -> str:
        """The form of ``path`` kept in the database: relative to the collection when under it, ``@alias/…`` when
        under a registered source, absolute otherwise."""
        absolute = os.path.abspath(os.path.expanduser(str(path)))
        if self.root and absolute.startswith(self.root + os.sep):
            return self._relative_form(absolute[len(self.root) + 1:])
        for alias, folder in sorted(self.roots.items(), key=lambda item: -len(item[1])):
            if absolute.startswith(folder + os.sep):
                return f"@{alias}/{absolute[len(folder) + 1:]}"
        return absolute

    @staticmethod
    def _relative_form(relative: str) -> str:
        """A path below the collection as it is stored: a name that starts with `@` (the mark of a source) is written `./@...`."""
        return "./" + relative if relative.startswith("@") else relative

    def _resolve(self, stored: str) -> str:
        """The absolute path of a stored one."""
        if os.path.isabs(stored):
            return stored
        if stored.startswith("@"):
            alias, _, relative = stored[1:].partition("/")
            if alias not in self.roots:
                raise LibraryRootError(f"a file is stored under the source {alias!r}, which is not registered "
                                       "(`import.sources` in the configuration)")
            return os.path.join(self.roots[alias], relative)
        if stored.startswith("./"):
            stored = stored[2:]
        if not self.root:
            raise LibraryRootError(
                "this library stores paths relative to your comics folder, but `collection_path` is not set "
                "in the configuration (`bdnex config --edit`)")
        return os.path.join(self.root, stored)

    # ------------------------------------------------------------- sources (roots)
    def add_root(self, alias: str, path) -> bool:
        """Register a source folder under ``alias``; paths already stored under it become ``@alias/…``.
        Returns ``False`` when the alias is registered for another folder (nothing changes: `bdnex relocate`)."""
        folder = os.path.abspath(os.path.expanduser(str(path))).rstrip("/")
        known = self.roots.get(alias)
        if known is not None:
            return known == folder
        if folder in self.roots.values():  # registered under another name (the folder was renamed): the same source
            return True
        with self.conn:
            self.conn.execute("INSERT INTO roots(alias, path) VALUES (?, ?)", (alias, folder))
            prefix = folder + os.sep
            for table, column in (("files", "path"), ("import_log", "path"), ("trash", "path"),
                                  ("staged_files", "origin"), ("origins", "origin")):
                for row in self.conn.execute(f"SELECT rowid AS rid, {column} AS value FROM {table} "
                                             f"WHERE substr({column}, 1, ?) = ?", (len(prefix), prefix)).fetchall():
                    try:
                        self.conn.execute(f"UPDATE {table} SET {column} = ? WHERE rowid = ?",
                                          (f"@{alias}/{row['value'][len(prefix):]}", row["rid"]))
                    except sqlite3.IntegrityError:
                        logger.warning(f"{row['value']} is registered twice; left as it was")
        self._load_roots()
        return True

    def sync_sources(self, sources: list[tuple[str, str]]) -> list[str]:
        """Register the configured sources ``[(alias, path)]``. Returns a warning per source whose alias is already
        registered for another folder (it was moved: `bdnex relocate OLD NEW`)."""
        problems = []
        for alias, path in sources:
            if not self.add_root(alias, path):
                problems.append(f"the source {alias!r} is registered at {self.roots[alias]} but your configuration says "
                                f"{os.path.abspath(os.path.expanduser(path))}: if the folder moved, run "
                                f"`bdnex relocate {self.roots[alias]} {path}`")
        return problems


    # ------------------------------------------------------------ origins (copies)
    def record_origin(self, path, origin, size: int, mtime: float) -> None:
        """``path`` is a copy of ``origin`` (a file as it was then: size and date)."""
        row = self.get_file(path)
        if row is None:
            raise KeyError(f"{path} is not in the library")
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO origins(file_id, origin, size, mtime) VALUES (?, ?, ?, ?)",
                              (row["id"], self._store(origin), size, mtime))

    def get_origin(self, origin) -> Optional[dict[str, Any]]:
        """What was copied from this source path: ``{"path": where the copy is now, "size", "mtime", "copied"}``."""
        row = self.conn.execute(
            "SELECT f.path AS path, o.size, o.mtime, o.copied FROM origins o JOIN files f ON f.id = o.file_id "
            "WHERE o.origin = ?", (self._store(origin),)).fetchone()
        if row is None:
            return None
        found = dict(row)
        found["path"] = self._resolve(found["path"])
        return found

    def _file_row(self, row) -> dict[str, Any]:
        record = dict(row)
        if "path" in record and record["path"] is not None:
            record["path"] = self._resolve(record["path"])
        if isinstance(record.get("embedded"), str):
            record["embedded"] = json.loads(record["embedded"])
        return record

    def _adopt_root(self) -> None:
        """Store the paths under the root relative to it; refuse relative ones without a root."""
        if not self.root:
            if self.conn.execute("SELECT 1 FROM files WHERE path NOT LIKE '/%' AND path NOT LIKE '@%' LIMIT 1").fetchone():
                self.conn.close()
                raise LibraryRootError(
                    "this library stores paths relative to your comics folder, but `collection_path` is not set "
                    "in the configuration (`bdnex config --edit`)")
            return
        prefix = self.root + os.sep
        converted = 0
        with self.conn:
            for table in ("files", "import_log"):
                rows = self.conn.execute(
                    f"SELECT rowid AS rid, path FROM {table} WHERE substr(path, 1, ?) = ?", (len(prefix), prefix)).fetchall()
                for row in rows:
                    try:
                        self.conn.execute(f"UPDATE {table} SET path = ? WHERE rowid = ?",
                                          (self._relative_form(row["path"][len(prefix):]), row["rid"]))
                        converted += 1
                    except sqlite3.IntegrityError:  # the relative form is registered already: leave it
                        logger.warning(f"{row['path']} is registered twice; left as it was")
        if converted:
            logger.info(f"Stored {converted} path(s) relative to {self.root}")

    @property
    def schema_version(self) -> int:
        return self.conn.execute("PRAGMA user_version").fetchone()[0]

    def close(self):
        self.conn.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
