"""``/opds``: the library as a catalogue for reading apps (KOReader, Panels...), in OPDS 1.2, which is Atom with a few rules.

The menus are made here, and the pages of a book for the apps that read without downloading (the Page Streaming Extension, OPDS-PSE 1.2). The covers and
the files themselves are the ones the page uses (``/api/albums/…/cover``, ``/api/files/…/download``), behind the same login: a reading app sends the user
name and password as HTTP Basic."""

from __future__ import annotations

import mimetypes
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlencode
from xml.etree import ElementTree as ET

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response

from bdnex.api.context import Context
from bdnex.formatting import trim_heap
from bdnex.library import Library, shelves

SIZE = 50
THUMB = 200  # pixels: the kept small picture of a cover
READ_WIDTH, MIN_WIDTH, MAX_WIDTH = 1600, 200, 3000  # pixels of a page: when the app names no width, and the least and the most it gets
ATOM = "application/atom+xml;profile=opds-catalog"
NAVIGATION, BOOKS = f"{ATOM};kind=navigation", f"{ATOM};kind=acquisition"
TYPES = {"cbz": "application/vnd.comicbook+zip", "cbr": "application/vnd.comicbook-rar", "pdf": "application/pdf"}
_NOT_XML = re.compile("[^\t\n\r\u0020-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


def _clean(text: Any) -> str:
    return _NOT_XML.sub("", str(text).encode("utf-8", "replace").decode("utf-8"))  # (a file name can hold bytes XML cannot)


def _date(stored: Optional[str] = None) -> str:
    if stored:
        return stored.replace(" ", "T") + "Z"
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _el(parent, tag: str, text: Any = None, **attributes):
    child = ET.SubElement(parent, tag, {k: _clean(v) for k, v in attributes.items()})
    if text is not None:
        child.text = _clean(text)
    return child


def _feed(title: str, here: str, kind: str):
    feed = ET.Element("feed", {"xmlns": "http://www.w3.org/2005/Atom", "xmlns:dc": "http://purl.org/dc/terms/", "xmlns:pse": "http://vaemendis.net/opds-pse/ns"})
    _el(feed, "id", "urn:bdnex:" + here)
    _el(feed, "title", title)
    _el(feed, "updated", _date())
    _el(feed, "link", rel="self", href=here, type=kind)
    _el(feed, "link", rel="start", href="/opds", type=NAVIGATION)
    _el(feed, "link", rel="search", href="/opds/search.xml", type="application/opensearchdescription+xml")
    return feed


def _menu(feed, title: str, href: str, note: str = "", kind: str = NAVIGATION) -> None:
    entry = _el(feed, "entry")
    _el(entry, "id", "urn:bdnex:" + href)
    _el(entry, "title", title)
    _el(entry, "updated", _date())
    if note:
        _el(entry, "content", note, type="text")
    _el(entry, "link", rel="subsection", href=href, type=kind)


def _covers(book: dict, folder: Path) -> tuple[str, str, str]:
    """``(address of the cover, its type, address of the small one)``: the album's cover, else (none, or its picture is gone) the file's first page."""
    kept = book["cover_file"]
    if kept and (folder / kept).is_file():
        address = f"/api/albums/{book['album_id']}/cover"
        return address, mimetypes.guess_type(kept)[0] or "image/jpeg", f"{address}?width={THUMB}"
    address = f"/api/files/{book['file_id']}/cover"
    return address, "image/jpeg", f"{address}?width={THUMB}"


def _width(asked: str) -> int:
    """The width an app asks for, kept within reason. Some leave it empty, or send the template's own ``{maxWidth}``: they get the usual one."""
    return min(max(int(asked), MIN_WIDTH), MAX_WIDTH) if asked.isascii() and asked.isdigit() else READ_WIDTH


def _book(feed, book: dict, cover_folder: Path) -> None:
    entry = _el(feed, "entry")
    _el(entry, "id", f"urn:bdnex:file:{book['file_id']}")
    _el(entry, "title", shelves.title_of(book))
    _el(entry, "updated", _date(book["added"]))
    for name in (book["authors"] or "").split("\n"):
        if name:
            _el(_el(entry, "author"), "name", name)
    if book["language"]:
        _el(entry, "dc:language", book["language"])
    if book["year"]:
        _el(entry, "dc:issued", book["year"])
    if book["summary"]:
        _el(entry, "summary", book["summary"], type="text")
    cover, kind, small = _covers(book, cover_folder)
    _el(entry, "link", rel="http://opds-spec.org/image", href=cover, type=kind)
    _el(entry, "link", rel="http://opds-spec.org/image/thumbnail", href=small, type="image/jpeg")
    extra = {"length": str(book["size"])} if book["size"] else {}
    _el(entry, "link", rel="http://opds-spec.org/acquisition", href=f"/api/files/{book['file_id']}/download",
        type=TYPES.get(book["format"], "application/octet-stream"), **extra)
    if book["page_count"]:  # to read it page by page, without downloading it
        _el(entry, "link", rel="http://vaemendis.net/opds-pse/stream", type="image/jpeg",
            href=f"/opds/page/{book['file_id']}/{{pageNumber}}?width={{maxWidth}}", **{"pse:count": book["page_count"]})


def _answer(feed, kind: str) -> Response:
    return Response(b'<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(feed, encoding="utf-8"), media_type=kind)


def _pages(feed, total: int, page: int, path: str, kind: str, /, **query) -> None:
    def link(rel: str, number: int) -> None:
        _el(feed, "link", rel=rel, href=f"{path}?{urlencode({**query, 'page': number})}", type=kind)
    if page > 1:
        link("previous", page - 1)
    if page * SIZE < total:
        link("next", page + 1)


def router(ctx: Context) -> APIRouter:
    router = APIRouter()
    guarded, library = ctx.guarded, ctx.library
    Number = Query(1, ge=1, le=1_000_000)

    def books(title: str, path: str, found: shelves.Page, page: int, /, **query) -> Response:
        feed = _feed(title, path + ("?" + urlencode(query) if query else ""), BOOKS)
        _pages(feed, found.total, page, path, BOOKS, **query)
        for book in found.items:
            _book(feed, book, ctx.settings.cover_path)
        return _answer(feed, BOOKS)

    @router.get("/opds", dependencies=guarded, summary="The catalogue for reading apps (OPDS 1.2): give this address to KOReader, Panels…")
    def root(lib: Library = Depends(library)):
        feed = _feed("bdnex", "/opds", NAVIGATION)
        _menu(feed, "Recently added", "/opds/recent", kind=BOOKS)
        _menu(feed, "Series", "/opds/series")
        _menu(feed, "One-shots", "/opds/oneshots", kind=BOOKS)
        _menu(feed, "Authors", "/opds/authors")
        if shelves.categories(lib):
            _menu(feed, "Categories", "/opds/categories")
        _menu(feed, "Folders", "/opds/folders")
        return _answer(feed, NAVIGATION)

    @router.get("/opds/recent", dependencies=guarded, summary="OPDS: the files added last")
    def recent(page: int = Number, lib: Library = Depends(library)):
        return books("Recently added", "/opds/recent", shelves.recent(lib, (page - 1) * SIZE, SIZE), page)

    @router.get("/opds/series", dependencies=guarded, summary="OPDS: the series that have a file")
    def series(page: int = Number, lib: Library = Depends(library)):
        found = shelves.series(lib, (page - 1) * SIZE, SIZE)
        feed = _feed("Series", "/opds/series", NAVIGATION)
        _pages(feed, found.total, page, "/opds/series", NAVIGATION)
        for row in found.items:
            _menu(feed, row["name"], f"/opds/series/{row['id']}", f"{row['files']} to read", BOOKS)
        return _answer(feed, NAVIGATION)

    @router.get("/opds/series/{series_id}", dependencies=guarded, summary="OPDS: the files of a series, in order")
    def one_series(series_id: int, page: int = Number, lib: Library = Depends(library)):
        name = shelves.name_of(lib, "series", series_id)
        if name is None:
            raise HTTPException(404, f"no series {series_id}")
        return books(name, f"/opds/series/{series_id}", shelves.of_series(lib, series_id, (page - 1) * SIZE, SIZE), page)

    @router.get("/opds/oneshots", dependencies=guarded, summary="OPDS: the one-shots")
    def oneshots(page: int = Number, lib: Library = Depends(library)):
        return books("One-shots", "/opds/oneshots", shelves.oneshots(lib, (page - 1) * SIZE, SIZE), page)

    @router.get("/opds/authors", dependencies=guarded, summary="OPDS: the authors")
    def authors(page: int = Number, lib: Library = Depends(library)):
        found = shelves.authors(lib, (page - 1) * SIZE, SIZE)
        feed = _feed("Authors", "/opds/authors", NAVIGATION)
        _pages(feed, found.total, page, "/opds/authors", NAVIGATION)
        for row in found.items:
            _menu(feed, row["name"], f"/opds/authors/{row['id']}", f"{row['files']} to read", BOOKS)
        return _answer(feed, NAVIGATION)

    @router.get("/opds/authors/{person_id}", dependencies=guarded, summary="OPDS: the files of one author")
    def one_author(person_id: int, page: int = Number, lib: Library = Depends(library)):
        name = shelves.name_of(lib, "people", person_id)
        if name is None:
            raise HTTPException(404, f"no author {person_id}")
        return books(name, f"/opds/authors/{person_id}", shelves.of_author(lib, person_id, (page - 1) * SIZE, SIZE), page)

    @router.get("/opds/categories", dependencies=guarded, summary="OPDS: your categories")
    def categories(lib: Library = Depends(library)):
        feed = _feed("Categories", "/opds/categories", NAVIGATION)
        for row in shelves.categories(lib):
            _menu(feed, row["name"], "/opds/category?" + urlencode({"name": row["name"]}), f"{row['files']} to read", BOOKS)
        return _answer(feed, NAVIGATION)

    @router.get("/opds/category", dependencies=guarded, summary="OPDS: the files of one category")
    def one_category(name: str = Query(..., max_length=500), page: int = Number, lib: Library = Depends(library)):
        return books(name, "/opds/category", shelves.of_category(lib, name, (page - 1) * SIZE, SIZE), page, name=name)

    @router.get("/opds/folders", dependencies=guarded, summary="OPDS: the collection folder by folder, as on the disk")
    def folders(path: str = Query("", max_length=4000), page: int = Number, lib: Library = Depends(library)):
        names, found = shelves.folder(lib, path, (page - 1) * SIZE, SIZE)
        kind = BOOKS if found.total else NAVIGATION
        feed = _feed(path.rsplit("/", 1)[-1] or "Folders", "/opds/folders?" + urlencode({"path": path}), kind)
        _pages(feed, found.total, page, "/opds/folders", kind, path=path)
        if page == 1:
            for name in names:
                _menu(feed, name, "/opds/folders?" + urlencode({"path": f"{path}/{name}" if path else name}))
        for book in found.items:
            _book(feed, book, ctx.settings.cover_path)
        return _answer(feed, kind)

    @router.get("/opds/search", dependencies=guarded, summary="OPDS: search by series, title, author or file name")
    def search(q: str = Query("", max_length=500), page: int = Number, lib: Library = Depends(library)):
        return books(f"Search: {q}", "/opds/search", shelves.search(lib, q, (page - 1) * SIZE, SIZE), page, q=q)

    @router.get("/opds/page/{file_id}/{number}", dependencies=guarded, summary="OPDS: one page of a file (0 is the first), to read it without downloading it")
    def page(file_id: int, number: int, width: str = Query("", max_length=20), lib: Library = Depends(library)):
        from bdnex import pictures
        from bdnex.importer import covers

        row = lib.file_by_id(file_id)
        if row is None:
            raise HTTPException(404, f"no file {file_id}")
        wanted = _width(width)
        image, count = covers.page_image(row["path"], row["format"], number, pdf_width=wanted) if number >= 0 and Path(row["path"]).is_file() else (None, 0)
        if number >= count:  # (`page_image` gives the last page for a number past it)
            raise HTTPException(404, f"file {file_id} has no page {number}")
        ready = pictures.for_reading(image, wanted) if image else None
        del image
        trim_heap()  # (the full-size page is freed: hand its memory back)
        if ready is None:
            raise HTTPException(404, "this page could not be read from the file")
        return Response(ready[0], media_type=ready[1], headers={"Cache-Control": "private, max-age=3600"})

    @router.get("/opds/search.xml", dependencies=guarded, summary="OPDS: how a reading app searches (OpenSearch)")
    def search_description():
        root = ET.Element("OpenSearchDescription", {"xmlns": "http://a9.com/-/spec/opensearch/1.1/"})
        _el(root, "ShortName", "bdnex")
        _el(root, "Description", "Search your comics")
        _el(root, "Url", type=BOOKS, template="/opds/search?q={searchTerms}")
        return _answer(root, "application/opensearchdescription+xml")

    return router
