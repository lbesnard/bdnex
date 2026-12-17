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
from bdnex.library import Library, reading
from fastapi import APIRouter
from bdnex.api.context import Context

KEEP = 3600     # seconds a list of Komga's books is still served (old, but at once) while a fresh one is read in the background
REFRESH = 300   # a list older than this is read again in the background (the next click is not made to wait for it)
RETRY = 30      # seconds before a failed listing is tried again
_lock = threading.Lock()
_cache: dict[str, Any] = {"at": 0.0, "key": None, "books": [], "loading": False, "error": None, "error_at": 0.0, "thread": None}

NOT_SET = ("Komga is not set up: put the address of your Komga server in `komga.url` and an API key in `komga.api_key` "
           "(the Settings page, or `bdnex config --edit`; Komga: account settings, API keys).")


def _key(settings) -> tuple:
    return (settings.komga.url, settings.komga.api_key, settings.komga.username)


def configured(settings) -> bool:
    config = settings.komga
    return bool(config.url and (config.api_key or (config.username and config.password)))


def books_of(settings, session=None) -> list[dict[str, Any]]:
    """Every book of Komga, read now when the list is not kept (a test passes its ``session``; the page uses :func:`warm`, which reads it
    in the background)."""
    key = _key(settings)
    with _lock:
        if _cache["key"] == key and time.monotonic() - _cache["at"] < REFRESH:
            return _cache["books"]
    books = list(komga.Client(settings.komga, session=session).books())
    with _lock:
        _cache.update(at=time.monotonic(), key=key, books=books, error=None)
    return books


def _load(settings) -> None:
    """The background reading of the list (one at a time)."""
    key = _key(settings)
    try:
        books = list(komga.Client(settings.komga).books())
        with _lock:
            _cache.update(at=time.monotonic(), key=key, books=books, error=None)
    except Exception as err:  # Komga down or refusing: said by the button, tried again after RETRY seconds
        with _lock:
            _cache.update(error=str(err), error_at=time.monotonic(), key=key if _cache["key"] == key else _cache["key"])
    finally:
        with _lock:
            _cache["loading"] = False


def warm(settings) -> dict[str, Any]:
    """Make sure a list of the books is kept, reading it in the background when there is none or it is older than :data:`REFRESH`;
    the state at once: ``not_configured``, ``loading`` (no list yet), ``ready`` (a list, possibly being refreshed) or ``error``."""
    if not configured(settings):
        return {"state": "not_configured", "message": NOT_SET}
    key, now = _key(settings), time.monotonic()
    with _lock:
        mine = _cache["key"] == key and _cache["books"] is not None and _cache["at"] != 0.0  # (0.0: never read)
        age = now - _cache["at"] if mine else None
        recent_error = _cache["error"] and now - _cache["error_at"] < RETRY
        if (not mine or age >= REFRESH) and not _cache["loading"] and not recent_error:
            _cache["loading"] = True
            thread = threading.Thread(target=_load, args=(settings,), daemon=True, name="bdnex-komga")
            _cache["thread"] = thread
            thread.start()
        if mine and age < KEEP:
            return {"state": "ready", "books": len(_cache["books"]), "age": int(age)}
        if _cache["error"] and not _cache["loading"]:
            return {"state": "error", "message": _cache["error"]}
        return {"state": "loading"}


_read: dict[str, Any] = {}  # the last (list of books, library) the read states were worked out for
_read_lock = threading.Lock()


def read_states(settings, lib) -> dict[int, dict[str, Any]]:
    """What has been read, by file id, from the kept list of Komga's books (``{}`` without Komga, or until the list is read). It never waits
    for Komga, and pairs the files again only when the list or the library changed."""
    if not configured(settings):
        return {}
    warm(settings)  # (starts a refresh in the background when the list is old)
    with _lock:
        if _cache["key"] != _key(settings) or not _cache["at"]:
            return reading.of(lib.path)
        books, at = _cache["books"], _cache["at"]
    files = lib.conn.execute("SELECT COUNT(*), COALESCE(MAX(id), 0), COALESCE(SUM(size), 0), COALESCE(SUM(LENGTH(path)), 0) FROM files").fetchone()
    stamp = (at, _key(settings), str(lib.path), *files)
    with _read_lock:
        if _read.get("stamp") != stamp:
            rows = [{"id": r[0], "path": r[1], "size": r[2]} for r in lib.conn.execute("SELECT id, path, size FROM files")]
            pairs = komga.match(rows, books)["pairs"]
            reading.publish(lib.path, {file["id"]: reading.of_book(book) for file, book, _ in pairs})
            _read["stamp"] = stamp
    return reading.of(lib.path)


def link_for(settings, file: dict[str, Any], session=None) -> dict[str, Any]:
    config = settings.komga
    if not configured(settings):
        return {"state": "not_configured", "message": NOT_SET}
    if session is not None:  # a test: read now
        try:
            books = books_of(settings, session)
        except komga.KomgaError as err:
            return {"state": "error", "message": str(err)}
    else:
        state = warm(settings)  # a kept list answers at once, even an old one; the refresh is in the background
        if state["state"] != "ready":
            return state
        with _lock:
            books = _cache["books"]
    found = komga.match([{"path": file["path"], "size": file.get("size")}], books)
    if found["pairs"]:
        _, book, how = found["pairs"][0]
        return {"state": "found", "url": f"{config.url.rstrip('/')}/book/{book['id']}", "how": how}
    if found["ambiguous"]:
        return {"state": "none", "message": "Several books of Komga look like this file: bdnex does not guess (`bdnex komga show` lists them)."}
    return {"state": "none", "message": "Komga does not have this file (is its library scanned? the file name and size must be the same)."}


def router(ctx: Context) -> APIRouter:
    router = APIRouter()
    settings, guarded, library = ctx.settings, ctx.guarded, ctx.library

    @router.get("/api/komga/status", dependencies=guarded,
             summary="Is the list of Komga's books ready? (also starts reading it in the background, so a click on a file's Komga button is at once)")
    def komga_status():
        return warm(settings)

    @router.get("/api/files/{file_id}/komga", dependencies=guarded,
             summary="The page of this file's book in Komga (paired by file name and size), or why there is none (Komga not set up, not scanned)")
    def file_komga(file_id: int, lib: Library = Depends(library)):
        row = lib.file_by_id(file_id)
        if row is None:
            raise HTTPException(404, f"no file {file_id}")
        return link_for(settings, row)

    return router
