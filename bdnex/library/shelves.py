"""The library as shelves to browse from a reading app (``/opds``): series, one-shots, authors, categories, folders, what arrived lately.

Reading only. A shelf lists files (what a tablet can download), each with what its album says about it. Spare versions are left out, except
in the folders, which show what is there."""

from __future__ import annotations

import posixpath
from dataclasses import dataclass
from typing import Any, Optional

from bdnex.library.query import fold


@dataclass
class Page:
    total: int
    items: list[dict[str, Any]]


_BOOK = """SELECT f.id AS file_id, f.path, f.format, f.size, f.page_count, f.added, a.id AS album_id, a.title, a.volume, a.alternate_number, a.summary, a.language,
                  a.year, a.cover_file, s.name AS series,
                  (SELECT group_concat(name, char(10)) FROM (SELECT DISTINCT p.name AS name FROM album_credits c JOIN people p ON p.id = c.person_id
                   WHERE c.album_id = a.id AND c.role IN ('Writer', 'Penciller') ORDER BY p.name)) AS authors
           FROM files f LEFT JOIN albums a ON a.id = f.album_id LEFT JOIN series s ON s.id = a.series_id"""
_IN_ORDER = "a.volume IS NULL, a.volume, a.alternate_number, fold(a.title), f.id"


def _books(lib, where: str, args: tuple, order: str, offset: int, size: int) -> Page:
    total = lib.conn.execute(f"SELECT COUNT(*) FROM files f LEFT JOIN albums a ON a.id = f.album_id LEFT JOIN series s ON s.id = a.series_id WHERE {where}", args).fetchone()[0]
    rows = lib.conn.execute(f"{_BOOK} WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?", (*args, size, offset)).fetchall()
    return Page(total, [dict(r) for r in rows])


def _groups(lib, sql: str, args: tuple, offset: int, size: int) -> Page:
    total = lib.conn.execute(f"SELECT COUNT(*) FROM ({sql})", args).fetchone()[0]
    rows = lib.conn.execute(f"SELECT * FROM ({sql}) ORDER BY fold(name), id LIMIT ? OFFSET ?", (*args, size, offset)).fetchall()
    return Page(total, [dict(r) for r in rows])


def recent(lib, offset: int, size: int) -> Page:
    return _books(lib, "f.spare = 0", (), "f.added DESC, f.id DESC", offset, size)


def series(lib, offset: int, size: int) -> Page:
    return _groups(lib, """SELECT s.id AS id, s.name AS name, COUNT(*) AS files FROM series s JOIN albums a ON a.series_id = s.id
                           JOIN files f ON f.album_id = a.id AND f.spare = 0 GROUP BY s.id""", (), offset, size)


def of_series(lib, series_id: int, offset: int, size: int) -> Page:
    return _books(lib, "f.spare = 0 AND a.series_id = ?", (series_id,), _IN_ORDER, offset, size)


def oneshots(lib, offset: int, size: int) -> Page:
    return _books(lib, "f.spare = 0 AND a.kind = 'oneshot'", (), "fold(a.title), f.id", offset, size)


def authors(lib, offset: int, size: int) -> Page:
    return _groups(lib, """SELECT p.id AS id, p.name AS name, COUNT(DISTINCT f.id) AS files FROM people p JOIN album_credits c ON c.person_id = p.id
                           JOIN files f ON f.album_id = c.album_id AND f.spare = 0 GROUP BY p.id""", (), offset, size)


def of_author(lib, person_id: int, offset: int, size: int) -> Page:
    return _books(lib, "f.spare = 0 AND EXISTS (SELECT 1 FROM album_credits c WHERE c.album_id = a.id AND c.person_id = ?)", (person_id,),
                  "fold(COALESCE(s.name, a.title)), " + _IN_ORDER, offset, size)


def categories(lib) -> list[dict[str, Any]]:
    return [dict(r) for r in lib.conn.execute("""SELECT a.category AS name, COUNT(*) AS files FROM albums a JOIN files f ON f.album_id = a.id AND f.spare = 0
        WHERE a.category IS NOT NULL AND a.category != '' GROUP BY a.category ORDER BY fold(a.category)""")]


def of_category(lib, name: str, offset: int, size: int) -> Page:
    return _books(lib, "f.spare = 0 AND a.category = ?", (name,), "fold(COALESCE(s.name, a.title)), " + _IN_ORDER, offset, size)


def search(lib, text: str, offset: int, size: int) -> Page:
    """Every word, in any order, somewhere in the series, the title, the file name or a name of its credits; case and accents do not matter."""
    words = fold(text).split()
    if not words:
        return Page(0, [])
    one = ("(fold(COALESCE(s.name, '') || ' ' || COALESCE(a.title, '') || ' ' || basename(f.path)) LIKE ? ESCAPE '\\' OR a.id IN "
           "(SELECT c.album_id FROM album_credits c JOIN people p ON p.id = c.person_id WHERE fold(p.name) LIKE ? ESCAPE '\\'))")
    likes = tuple("%" + w.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%" for w in words for _ in range(2))  # (each word twice: the names of the book, the people)
    return _books(lib, " AND ".join(["f.spare = 0", *[one] * len(words)]), likes, "fold(COALESCE(s.name, a.title)), " + _IN_ORDER, offset, size)


def folder(lib, path: str, offset: int, size: int) -> tuple[list[str], Page]:
    """The folders directly in ``path`` of the collection (``""``: its top) and the files directly in it."""
    prefix = f"{path}/" if path else ""
    mine = "substr(f.path, 1, ?) = ? AND f.path NOT LIKE '/%' AND f.path NOT LIKE '@%'"  # the collection's own files: stored relative to it
    below = [r[0][len(prefix):] for r in lib.conn.execute(f"SELECT f.path FROM files f WHERE {mine}", (len(prefix), prefix))]
    folders = sorted({p.split("/", 1)[0] for p in below if "/" in p}, key=fold)
    here = _books(lib, f"{mine} AND instr(substr(f.path, ?), '/') = 0", (len(prefix), prefix, len(prefix) + 1), "fold(basename(f.path)), f.id", offset, size)
    return folders, here


def title_of(book: dict[str, Any]) -> str:
    if not book["album_id"]:
        return posixpath.basename(book["path"]).rsplit(".", 1)[0]
    number = f"T{book['volume']:02d}" if book["volume"] is not None else (book["alternate_number"] or "")
    return " - ".join(part for part in (book["series"], number, book["title"]) if part)


def name_of(lib, table: str, row_id: int) -> Optional[str]:
    assert table in ("series", "people")
    row = lib.conn.execute(f"SELECT name FROM {table} WHERE id = ?", (row_id,)).fetchone()
    return row[0] if row else None
