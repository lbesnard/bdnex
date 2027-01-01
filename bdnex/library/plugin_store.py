"""What the plugins keep between two runs (the pages they read, their own notes), in a small database of its own beside the library
(``<library>.plugins.sqlite``).

Not in the library, on purpose: a plugin is somebody else's program, and it never gets a table there nor a reason to open it. This file can be deleted at any time.
"""

from __future__ import annotations

import contextlib
import logging
import sqlite3
import time
import zlib
from pathlib import Path
from typing import Iterator, Optional

logger = logging.getLogger(__name__)


def path_for(settings) -> Path:
    return Path(str(settings.library_path) + ".plugins.sqlite")


class PluginStore:
    """The drawer of one plugin: bytes under a name. A help: one that can not be read or written is empty, and never a reason to fail."""

    def __init__(self, settings, plugin: str):
        self.path, self.plugin = path_for(settings), plugin

    @contextlib.contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=10)
        try:
            with conn:  # commit, or roll back on an error
                conn.execute("CREATE TABLE IF NOT EXISTS kept (plugin TEXT NOT NULL, name TEXT NOT NULL, at REAL NOT NULL, content BLOB NOT NULL, PRIMARY KEY (plugin, name))")
                yield conn
        finally:
            conn.close()

    def get(self, name: str, days: Optional[float] = None) -> Optional[bytes]:
        """What was put under ``name``, unless it is older than ``days``."""
        try:
            with self._open() as conn:
                row = conn.execute("SELECT at, content FROM kept WHERE plugin = ? AND name = ?", (self.plugin, name)).fetchone()
            return zlib.decompress(row[1]) if row and (days is None or time.time() - row[0] < days * 86400) else None
        except (sqlite3.Error, zlib.error, OSError) as err:
            logger.warning("what %s keeps can not be read: %s", self.plugin, err)
            return None

    def put(self, name: str, content: bytes) -> None:
        try:
            with self._open() as conn:
                conn.execute("INSERT OR REPLACE INTO kept (plugin, name, at, content) VALUES (?, ?, ?, ?)", (self.plugin, name, time.time(), zlib.compress(content)))
        except (sqlite3.Error, OSError) as err:
            logger.warning("what %s keeps can not be written: %s", self.plugin, err)
