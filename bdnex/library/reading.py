"""What has been read, of the files of a library.

bdnex does not keep this itself: the web server asks Komga and tells this module (:func:`publish`), and the library's connections have a
SQL function ``read_state(file id)`` over it, so a filter is a condition like any other. Nothing is stored: without Komga it is empty."""

from __future__ import annotations

import os
from typing import Any, Optional

_known: dict[str, dict[int, dict[str, Any]]] = {}


def _key(path) -> str:
    return path if path == ":memory:" else os.path.abspath(os.path.expanduser(str(path)))


def publish(path, files: dict[int, dict[str, Any]]) -> None:
    """``{file id: {"state": "read" | "reading" | "unread", "page": n, "pages": n}}`` for the library at ``path``, in place of what was known."""
    _known[_key(path)] = files


def of(path) -> dict[int, dict[str, Any]]:
    return _known.get(_key(path), {})


def register(conn, path) -> None:
    key = _key(path)

    def read_state(file_id):
        found = _known.get(key, {}).get(file_id)
        return found["state"] if found else None

    conn.create_function("read_state", 1, read_state)


def of_book(book: dict[str, Any]) -> dict[str, Any]:
    """What a book of Komga says about having been read (by the account bdnex logs in with)."""
    progress = book.get("readProgress") or {}
    pages = int((book.get("media") or {}).get("pagesCount") or 0)
    page = int(progress.get("page") or 0)
    if progress.get("completed"):
        state = "read"
    elif page > 0:
        state = "reading"
    else:
        state = "unread"
    return {"state": state, "page": page, "pages": pages}
