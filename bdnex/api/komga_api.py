"""A link from a file to its book in Komga (read only).

The pairing is the one ``bdnex komga show`` makes: by file name and size (``komga.match``), never by path. Komga's books are listed once and kept for
a few minutes, so a click does not list them again. The page of a book is ``<komga.url>/book/<id>``.
"""

from __future__ import annotations

import threading
import time
from typing import Any

from fastapi import Depends, HTTPException

from bdnex import komga
from bdnex.library import Library

KEEP = 300  # seconds the list of Komga's books is kept
_lock = threading.Lock()
_cache: dict[str, Any] = {"at": 0.0, "key": None, "books": []}

NOT_SET = ("Komga is not set up: put the address of your Komga server in `komga.url` and an API key in `komga.api_key` "
           "(the Settings page, or `bdnex config --edit`; Komga: account settings, API keys).")


def books_of(settings, session=None) -> list[dict[str, Any]]:
    """Every book of Komga, kept for :data:`KEEP` seconds (one listing for many clicks)."""
    key = (settings.komga.url, settings.komga.api_key, settings.komga.username)
    with _lock:
        if _cache["key"] == key and time.monotonic() - _cache["at"] < KEEP:
            return _cache["books"]
    books = list(komga.Client(settings.komga, session=session).books())
    with _lock:
        _cache.update(at=time.monotonic(), key=key, books=books)
    return books


def link_for(settings, file: dict[str, Any], session=None) -> dict[str, Any]:
    config = settings.komga
    if not config.url or not (config.api_key or (config.username and config.password)):
        return {"state": "not_configured", "message": NOT_SET}
    try:
        books = books_of(settings, session)
    except komga.KomgaError as err:
        return {"state": "error", "message": str(err)}
    found = komga.match([{"path": file["path"], "size": file.get("size")}], books)
    if found["pairs"]:
        _, book, how = found["pairs"][0]
        return {"state": "found", "url": f"{config.url.rstrip('/')}/book/{book['id']}", "how": how}
    if found["ambiguous"]:
        return {"state": "none", "message": "Several books of Komga look like this file: bdnex does not guess (`bdnex komga show` lists them)."}
    return {"state": "none", "message": "Komga does not have this file (is its library scanned? the file name and size must be the same)."}


def register(app, settings, guarded, library_dep) -> None:
    @app.get("/api/files/{file_id}/komga", dependencies=guarded,
             summary="The page of this file's book in Komga (paired by file name and size), or why there is none (Komga not set up, not scanned)")
    def file_komga(file_id: int, lib: Library = Depends(library_dep)):
        row = lib.file_by_id(file_id)
        if row is None:
            raise HTTPException(404, f"no file {file_id}")
        return link_for(settings, row)
