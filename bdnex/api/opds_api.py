"""``/opds``: the library as a catalogue for reading apps (KOReader, Panels...), in OPDS 1.2, which is Atom with a few rules.

Only menus are made here. The covers and the files themselves are the ones the page uses (``/api/albums/…/cover``, ``/api/files/…/download``),
behind the same login: a reading app sends the user name and password as HTTP Basic."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Optional
from urllib.parse import urlencode
from xml.etree import ElementTree as ET

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response

from bdnex.api.context import Context
from bdnex.library import Library, shelves

SIZE = 50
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
    feed = ET.Element("feed", {"xmlns": "http://www.w3.org/2005/Atom", "xmlns:dc": "http://purl.org/dc/terms/"})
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


def _book(feed, book: dict) -> None:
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
    cover = f"/api/albums/{book['album_id']}/cover" if book["cover_file"] else f"/api/files/{book['file_id']}/cover"
    _el(entry, "link", rel="http://opds-spec.org/image", href=cover, type="image/jpeg")
    _el(entry, "link", rel="http://opds-spec.org/image/thumbnail", href=cover, type="image/jpeg")
    extra = {"length": str(book["size"])} if book["size"] else {}
    _el(entry, "link", rel="http://opds-spec.org/acquisition", href=f"/api/files/{book['file_id']}/download",
        type=TYPES.get(book["format"], "application/octet-stream"), **extra)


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
            _book(feed, book)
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
            _book(feed, book)
        return _answer(feed, kind)

    @router.get("/opds/search", dependencies=guarded, summary="OPDS: search by series, title or file name")
    def search(q: str = Query("", max_length=500), page: int = Number, lib: Library = Depends(library)):
        return books(f"Search: {q}", "/opds/search", shelves.search(lib, q, (page - 1) * SIZE, SIZE), page, q=q)

    @router.get("/opds/search.xml", dependencies=guarded, summary="OPDS: how a reading app searches (OpenSearch)")
    def search_description():
        root = ET.Element("OpenSearchDescription", {"xmlns": "http://a9.com/-/spec/opensearch/1.1/"})
        _el(root, "ShortName", "bdnex")
        _el(root, "Description", "Search your comics")
        _el(root, "Url", type=BOOKS, template="/opds/search?q={searchTerms}")
        return _answer(root, "application/opensearchdescription+xml")

    return router
