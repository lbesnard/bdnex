"""``/opds``: what a reading app (KOReader, Panels) sees of the library, and that it can download what it sees, with the login and not without."""

from urllib.parse import quote
from xml.etree import ElementTree as ET

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

from bdnex.api import opds_api  # noqa: E402
from bdnex.api.app import create_app  # noqa: E402
from bdnex.config import build_settings  # noqa: E402
from bdnex.library import AlbumInfo, Library, SeriesInfo  # noqa: E402

A = "{http://www.w3.org/2005/Atom}"
GET = "http://opds-spec.org/acquisition"


@pytest.fixture
def shelf(tmp_path, make_cbz):
    comics = tmp_path / "comics"
    comics.mkdir()
    settings = build_settings({"config_version": 2, "collection_path": str(comics), "library": str(tmp_path / "lib.sqlite"), "cover": {"dir": str(tmp_path / "covers")}})[0]
    with Library.for_settings(settings) as lib:
        nains = SeriesInfo("bedetheque", "s1", "Nains")
        def add(n, info, path, spare=False, **fields):
            album = lib.add_album(info)
            (comics / path).parent.mkdir(parents=True, exist_ok=True)
            file = make_cbz(path.rsplit("/", 1)[-1], directory=str((comics / path).parent))
            lib.add_file(file, album)
            if spare:
                lib.set_file_fields(file, spare=1)
            return album
        add(1, AlbumInfo("b", "2", "Ordo", series=nains, volume=2, credits={"Writer": ["Jarry, Nicolas"]}, year=2016, summary="Un nain & <ses> amis"), "Series/Nains/Nains - T02.cbz")
        first = add(2, AlbumInfo("b", "1", "Redwin", series=nains, volume=1, credits={"Writer": ["Jarry, Nicolas"], "Colorist": ["Coloriste"]}), "Series/Nains/Nains - T01.cbz")
        add(3, AlbumInfo("b", "1", "Redwin", series=nains, volume=1, credits={"Writer": ["Jarry, Nicolas"], "Colorist": ["Coloriste"]}), "_versions/Nains - T01 scan.cbz", spare=True)
        one = add(4, AlbumInfo("b", "3", "Le Démon"), "One-shots/Le Démon.cbz")
        lib.edit_album(one, {"category": "Manga"})
        lib.set_cover_file(first, "bedetheque/1/cover.jpg")
    return settings


@pytest.fixture
def web(shelf):
    return TestClient(create_app(shelf), base_url="http://localhost")


def feed(web, address):
    answer = web.get(address)
    assert answer.status_code == 200, answer.text
    assert answer.headers["content-type"].startswith("application/atom+xml;profile=opds-catalog")
    return ET.fromstring(answer.content)


def titles(web, address):
    return [e.findtext(A + "title") for e in feed(web, address).findall(A + "entry")]


def link(element, rel):
    return next((l.get("href") for l in element.findall(A + "link") if l.get("rel") == rel), None)


def menu(web, address, title):
    entry = next(e for e in feed(web, address).findall(A + "entry") if e.findtext(A + "title") == title)
    return link(entry, "subsection")


def test_the_first_menu(web):
    assert titles(web, "/opds") == ["Recently added", "Series", "One-shots", "Authors", "Categories", "Folders"]


def test_every_menu_leads_somewhere(web):
    for entry in feed(web, "/opds").findall(A + "entry"):
        feed(web, link(entry, "subsection"))


def test_a_series_is_in_volume_order_without_its_spare_versions(web):
    assert titles(web, menu(web, "/opds/series", "Nains")) == ["Nains - T01 - Redwin", "Nains - T02 - Ordo"]


def test_one_shots(web):
    assert titles(web, "/opds/oneshots") == ["Le Démon"]


def test_authors(web):
    assert titles(web, menu(web, "/opds/authors", "Jarry, Nicolas")) == ["Nains - T01 - Redwin", "Nains - T02 - Ordo"]


def test_categories(web):
    assert titles(web, menu(web, "/opds/categories", "Manga")) == ["Le Démon"]


def test_no_categories_menu_without_categories(shelf, web):
    with Library.for_settings(shelf) as lib:
        with lib.conn:
            lib.conn.execute("UPDATE albums SET category = NULL")
    assert "Categories" not in titles(web, "/opds")


def test_folders_are_the_ones_on_the_disk(web):
    assert titles(web, "/opds/folders") == ["_versions", "One-shots", "Series"]
    series = menu(web, "/opds/folders", "Series")
    assert titles(web, series) == ["Nains"]
    assert titles(web, menu(web, series, "Nains")) == ["Nains - T01 - Redwin", "Nains - T02 - Ordo"]


def test_a_file_of_an_import_folder_is_not_in_the_folders(shelf, web):
    with Library.for_settings(shelf) as lib:
        with lib.conn:
            lib.conn.execute("UPDATE files SET path = '/elsewhere/x.cbz' WHERE path LIKE 'One-shots/%'")
    assert titles(web, "/opds/folders") == ["_versions", "Series"]


@pytest.mark.parametrize("q, found", [("nains", 2), ("REDWIN nains", 1), ("demon", 1), ("t02", 1), ("nothing", 0), ("", 0), ("%", 0)])
def test_search(web, q, found):
    assert len(titles(web, "/opds/search?q=" + quote(q))) == found


def test_the_app_is_told_how_to_search(web):
    assert link(feed(web, "/opds"), "search") == "/opds/search.xml"
    assert 'template="/opds/search?q={searchTerms}"' in web.get("/opds/search.xml").text


def test_a_book_says_what_it_is_and_can_be_downloaded(web):
    books = feed(web, menu(web, "/opds/series", "Nains")).findall(A + "entry")
    second = books[1]
    assert [a.findtext(A + "name") for a in second.findall(A + "author")] == ["Jarry, Nicolas"]
    assert second.findtext(A + "summary") == "Un nain & <ses> amis"
    assert second.findtext("{http://purl.org/dc/terms/}issued") == "2016"
    got = web.get(link(second, GET))
    assert got.status_code == 200 and got.content[:2] == b"PK"
    assert next(l.get("type") for l in second.findall(A + "link") if l.get("rel") == GET) == "application/vnd.comicbook+zip"


def test_only_writers_and_artists_are_the_authors_of_a_book(web):
    first = feed(web, menu(web, "/opds/series", "Nains")).find(A + "entry")
    assert [a.findtext(A + "name") for a in first.findall(A + "author")] == ["Jarry, Nicolas"]


def test_the_cover_is_the_albums_when_there_is_one_else_the_first_page(web):
    books = feed(web, menu(web, "/opds/series", "Nains")).findall(A + "entry")
    assert link(books[0], "http://opds-spec.org/image").startswith("/api/albums/")
    assert link(books[1], "http://opds-spec.org/image").startswith("/api/files/")


def test_recently_added_comes_newest_first(shelf, web):
    with Library.for_settings(shelf) as lib:
        with lib.conn:
            lib.conn.execute("UPDATE files SET added = '2020-01-01 00:00:00'")
            lib.conn.execute("UPDATE files SET added = '2026-01-01 00:00:00' WHERE path LIKE '%T02%'")
    assert titles(web, "/opds/recent")[0] == "Nains - T02 - Ordo"


def test_a_long_shelf_comes_in_pages(web, monkeypatch):
    monkeypatch.setattr(opds_api, "SIZE", 1)
    first = feed(web, "/opds/series/1")
    assert len(first.findall(A + "entry")) == 1 and link(first, "previous") is None
    second = feed(web, link(first, "next"))
    assert [e.findtext(A + "title") for e in second.findall(A + "entry")] == ["Nains - T02 - Ordo"]
    assert link(second, "next") is None and link(second, "previous")


@pytest.mark.parametrize("address", ["/opds/series/999", "/opds/authors/999"])
def test_what_is_not_there(web, address):
    assert web.get(address).status_code == 404


def test_characters_xml_cannot_hold(shelf, web):
    with Library.for_settings(shelf) as lib:
        with lib.conn:
            lib.conn.execute("UPDATE albums SET summary = 'bad' || char(1) || 'char' WHERE title = 'Ordo'")
    assert feed(web, "/opds/series/1").findall(A + "entry")[1].findtext(A + "summary") == "badchar"


def test_with_a_password_the_app_is_asked_for_it(shelf):
    web = TestClient(create_app(shelf, password="secret", username="me"), base_url="http://localhost")
    refused = web.get("/opds")
    assert refused.status_code == 401 and refused.headers["www-authenticate"].startswith("Basic")
    web.auth = ("me", "secret")
    book = feed(web, "/opds/series/1").find(A + "entry")
    assert web.get(link(book, GET)).status_code == 200


@pytest.mark.parametrize("address", ["/opds", "/opds/recent", "/opds/series", "/opds/series/1", "/opds/oneshots", "/opds/authors", "/opds/authors/1",
                                     "/opds/categories", "/opds/category?name=Manga", "/opds/folders", "/opds/search?q=nains", "/opds/search.xml"])
def test_nothing_without_the_password(shelf, address):
    web = TestClient(create_app(shelf, password="secret", username="me"), base_url="http://localhost")
    assert web.get(address).status_code == 401
