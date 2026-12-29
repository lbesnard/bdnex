"""What was read from a site and kept: pages, the letter index; and the record of imports.

A part of :class:`~bdnex.library.database.Library` (the only class that uses it)."""

from __future__ import annotations

import sqlite3
import zlib
from typing import Any, Optional

class PagesStore:
    """What was read from a site and kept: pages, the letter index; and the record of imports."""

    # ----------------------------------------------------------- source cache
    COMPRESSED_KINDS = ("album", "series", "letter", "bdgest_top", "author")  # pages: about a tenth of their size once compressed (a whole catalogue is tens of GB)

    def cache_put(self, source: str, kind: str, url: str, content: bytes | str) -> None:
        if isinstance(content, str):
            content = content.encode("utf-8")
        if kind in self.COMPRESSED_KINDS:
            content = zlib.compress(content, 6)  # `cache_get` reads both: pages stored before this stay readable
        with self.conn:
            self.conn.execute(
                """INSERT INTO source_cache(source, kind, url, content) VALUES (?, ?, ?, ?)
                   ON CONFLICT(source, kind, url) DO UPDATE SET
                       content = excluded.content, fetched = CURRENT_TIMESTAMP""",
                (source, kind, url, content))

    # -- the series pages of bdtheque.com (`bdnex.importer.bdtheque`), compressed in their own table
    def bdtheque_put(self, url: str, page: str) -> None:
        with self.conn:
            self.conn.execute(
                """INSERT INTO bdtheque_pages(url, content) VALUES (?, ?)
                   ON CONFLICT(url) DO UPDATE SET content = excluded.content, fetched = CURRENT_TIMESTAMP""",
                (url, zlib.compress(page.encode("utf-8"), 6)))

    def bdtheque_get(self, url: str) -> Optional[str]:
        row = self.conn.execute("SELECT content FROM bdtheque_pages WHERE url = ?", (url,)).fetchone()
        return None if row is None else zlib.decompress(row["content"]).decode("utf-8")

    # -- the letter index of a source: every series by name (`bdnex init`)
    def series_index_replace(self, source: str, rows: list[tuple[str, str, str, str, str, str]]) -> None:
        """Put ``(series_id, name, folded, url, country, letter)`` rows in the index (a series already there is updated)."""
        with self.conn:
            self.conn.executemany(
                """INSERT INTO series_index(source, series_id, name, folded, url, country, letter) VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(source, series_id) DO UPDATE SET name = excluded.name, folded = excluded.folded,
                       url = excluded.url, country = excluded.country, letter = excluded.letter""",
                [(source, *row) for row in rows])

    def series_index_all(self, source: str) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT series_id, name, folded, url, country, letter FROM series_index WHERE source = ? ORDER BY folded, series_id",
            (source,)).fetchall()

    def series_index_count(self, source: str) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM series_index WHERE source = ?", (source,)).fetchone()[0]

    def cache_get(self, source: str, kind: str, url: str) -> Optional[bytes]:
        row = self.conn.execute(
            "SELECT content FROM source_cache WHERE source = ? AND kind = ? AND url = ?",
            (source, kind, url)).fetchone()
        if row is None:
            return None
        content = row["content"]
        if kind in self.COMPRESSED_KINDS and content[:1] == b"x":  # zlib's first byte; HTML starts with `<` or whitespace
            try:
                return zlib.decompress(content)
            except zlib.error:
                pass
        return content

    def cache_fetched(self, source: str, kind: str, url: str) -> Optional[str]:
        """When a stored page was fetched (UTC, ``YYYY-MM-DD HH:MM:SS``); ``None`` when there is none."""
        row = self.conn.execute("SELECT fetched FROM source_cache WHERE source = ? AND kind = ? AND url = ?", (source, kind, url)).fetchone()
        return row["fetched"] if row else None

    def album_states(self, source: str) -> dict[str, tuple[bool, bool, Optional[str]]]:
        """``source_id -> (page not read, has a saved cover, cover address)`` of every album of ``source`` (``bdnex init --mirror``)."""
        return {r["source_id"]: (bool(r["partial"]), bool(r["cover_file"]), r["cover_url"]) for r in self.conn.execute(
            "SELECT source_id, json_extract(extra, '$.partial') AS partial, cover_file, cover_url FROM albums WHERE source = ?",
            (source,))}

    def cache_has(self, source: str, kind: str, url: str) -> bool:
        """Is the page stored (without reading it)?"""
        return self.conn.execute("SELECT 1 FROM source_cache WHERE source = ? AND kind = ? AND url = ?",
                                 (source, kind, url)).fetchone() is not None

    def cache_delete(self, source: str, kind: str, url: str) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM source_cache WHERE source = ? AND kind = ? AND url = ?", (source, kind, url))


    # ------------------------------------------------------------ import log
    def log_import(self, path, outcome: str, score: Optional[float] = None,
                   album_id: Optional[int] = None, note: Optional[str] = None) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO import_log(path, file_id, outcome, score, album_id, note) VALUES (?1, (SELECT id FROM files WHERE path = ?1), ?2, ?3, ?4, ?5)",
                (self._store(path), outcome, score, album_id, (note or None) and note[:300]))

    def _own_imports(self, file_id: int, stored: str) -> None:
        """A file just recorded at ``stored`` takes the import lines written there before it was (a skip is logged first), those of no other file."""
        self.conn.execute("UPDATE import_log SET file_id = ? WHERE path = ? AND file_id IS NULL", (file_id, stored))

    def newest_import_of(self, path) -> Optional[int]:
        """The id of the newest import-log line of a library file, wherever it was when it was imported (``None``: no import looked at it)."""
        return self.conn.execute("SELECT MAX(l.id) FROM import_log l JOIN files f ON f.id = l.file_id WHERE f.path = ?", (self._store(path),)).fetchone()[0]

    def give_import(self, import_id: Optional[int], path) -> None:
        """An import-log line becomes that of the file now at ``path`` (it comes back from the trash: its record is a new one)."""
        with self.conn:
            self.conn.execute("UPDATE import_log SET file_id = (SELECT id FROM files WHERE path = ?) WHERE id = ?", (self._store(path), import_id))

    def last_import_id(self, path) -> int:
        """The id of the newest import-log row of a file (0: none yet)."""
        return self.conn.execute("SELECT COALESCE(MAX(id), 0) FROM import_log WHERE path = ?", (self._store(path),)).fetchone()[0]

    def forget_imports_since(self, path, last_kept: int) -> None:
        """Delete the import-log rows of a file newer than ``last_kept`` (an id from :meth:`last_import_id`): everything an import wrote."""
        with self.conn:
            self.conn.execute("DELETE FROM import_log WHERE path = ? AND id > ?", (self._store(path), last_kept))

    def forget_last_import(self, path) -> None:
        """Delete the newest import-log row of a file (used to take a decision back)."""
        with self.conn:
            self.conn.execute("DELETE FROM import_log WHERE id = (SELECT MAX(id) FROM import_log WHERE path = ?)",
                              (self._store(path),))

    def album_is_unused(self, album_id: int) -> bool:
        """No file is linked to the album and it holds nothing of yours (no hand edit, no mark) and no spare version hangs on it: it can be forgotten."""
        if self.conn.execute("SELECT 1 FROM files WHERE album_id = ?", (album_id,)).fetchone():
            return False
        if self.conn.execute("SELECT 1 FROM album_attrs WHERE album_id = ?", (album_id,)).fetchone():
            return False
        if self.conn.execute("SELECT 1 FROM albums WHERE parent_id = ?", (album_id,)).fetchone():
            return False
        return not self._edits_of(album_id)

    def delete_album_if_unused(self, album_id: int) -> bool:
        """Delete an album no file is linked to, and that holds nothing of yours (a hand edit, a mark). Returns whether it was deleted."""
        with self.conn:
            if self.conn.execute("SELECT 1 FROM files WHERE album_id = ?", (album_id,)).fetchone():
                return False
            if self._edits_of(album_id) or self.conn.execute("SELECT 1 FROM album_attrs WHERE album_id = ?", (album_id,)).fetchone():
                return False  # the cascade would erase them for good
            if self.conn.execute("SELECT 1 FROM albums WHERE parent_id = ?", (album_id,)).fetchone():
                return False  # a spare version hangs on it
            return self.conn.execute("DELETE FROM albums WHERE id = ?", (album_id,)).rowcount > 0

    def last_import(self, path) -> Optional[dict[str, Any]]:
        row = self.conn.execute(
            "SELECT * FROM import_log WHERE path = ? ORDER BY id DESC LIMIT 1",
            (self._store(path),)).fetchone()
        return self._file_row(row) if row else None

    def last_imports(self) -> dict[str, dict[str, Any]]:
        """The last import log row of every path, in one query (``{path: row}``): what asking `last_import` file by file costs on a whole library."""
        return {row["path"]: row for row in (self._file_row(r) for r in self.conn.execute(
            """SELECT l.* FROM import_log l JOIN (SELECT path, MAX(id) AS last FROM import_log GROUP BY path) m ON m.last = l.id"""))}
