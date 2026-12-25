"""``/opds``: what a reading app (KOReader, Panels) sees of the library, and that it can download what it sees, with the login and not without."""

import shutil
import zipfile
from pathlib import Path
from urllib.parse import quote
from xml.etree import ElementTree as ET

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

from bdnex.api import opds_api  # noqa: E402
from bdnex.api.app import create_app  # noqa: E402
from bdnex.config import build_settings  # noqa: E402
from bdnex.importer import covers  # noqa: E402
from bdnex.library import AlbumInfo, Library, SeriesInfo  # noqa: E402
from conftest import make_image_bytes  # noqa: E402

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
        lib.set_cover_file(first, "bedetheque/1/cover.png")
        cover = tmp_path / "covers" / "bedetheque" / "1" / "cover.png"
        cover.parent.mkdir(parents=True)
        cover.write_bytes(make_image_bytes(size=(500, 700)))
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


@pytest.mark.parametrize("q, found", [("nains", 2), ("REDWIN nains", 1), ("demon", 1), ("t02", 1), ("jarry", 2), ("nicolas ordo", 1), ("coloriste", 1), ("nothing", 0), ("", 0), ("%", 0)])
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
                                     "/opds/categories", "/opds/category?name=Manga", "/opds/folders", "/opds/search?q=nains", "/opds/search.xml", "/opds/page/1/0"])
def test_nothing_without_the_password(shelf, address):
    web = TestClient(create_app(shelf, password="secret", username="me"), base_url="http://localhost")
    assert web.get(address).status_code == 401


# ---------------------------------------------------------------- covers
THUMB = "http://opds-spec.org/image/thumbnail"


def test_a_list_gets_the_small_cover_of_the_album(web):
    book = feed(web, "/opds/series/1").find(A + "entry")
    small, full = web.get(link(book, THUMB)), web.get(link(book, "http://opds-spec.org/image"))
    assert covers.image_size(small.content)[0] == 200 and small.headers["content-type"] == "image/jpeg"
    assert covers.image_size(full.content)[0] == 500
    said = next(l.get("type") for l in book.findall(A + "link") if l.get("rel") == "http://opds-spec.org/image")
    assert said == full.headers["content-type"] == "image/png"


def test_a_cover_that_is_gone_from_the_disk_is_the_first_page(shelf, web):
    (shelf.cover_path / "bedetheque" / "1" / "cover.png").unlink()
    book = feed(web, "/opds/series/1").find(A + "entry")
    for rel in (THUMB, "http://opds-spec.org/image"):
        assert link(book, rel).startswith("/api/files/") and web.get(link(book, rel)).status_code == 200


# ---------------------------------------------------------------- reading page by page (OPDS-PSE)
STREAM = "http://vaemendis.net/opds-pse/stream"
COUNT = "{http://vaemendis.net/opds-pse/ns}count"


def pages_of(web, shelf, file):
    """The address of a file of the collection in the reading app: a template, and how many pages it says there are."""
    with Library.for_settings(shelf) as lib:
        file_id = lib.get_file(str(file))["id"]
    for entry in feed(web, "/opds/recent").findall(A + "entry"):
        if entry.findtext(A + "id") == f"urn:bdnex:file:{file_id}":
            stream = next((l for l in entry.findall(A + "link") if l.get("rel") == STREAM), None)
            return (stream.get("href"), int(stream.get(COUNT))) if stream is not None else (None, 0)
    raise AssertionError("not in the list")


def added(shelf, path):
    with Library.for_settings(shelf) as lib:
        lib.add_file(str(path), None)
    return path


def cbz_of(shelf, *pages):
    path = Path(shelf.collection_path) / "read.cbz"
    with zipfile.ZipFile(path, "w") as archive:
        for n, page in enumerate(pages):
            archive.writestr(f"{n}.png", page)
    return added(shelf, path)


def turn(web, template, number, width="1000"):
    return web.get(template.replace("{pageNumber}", str(number)).replace("{maxWidth}", str(width)))


def test_the_pages_are_numbered_from_0_and_come_as_they_are_in_the_file(shelf, web):
    first, last = make_image_bytes(size=(300, 400), color=(1, 2, 3)), make_image_bytes(size=(310, 400), color=(4, 5, 6))
    template, count = pages_of(web, shelf, cbz_of(shelf, first, last))
    assert count == 2 and "{pageNumber}" in template and "{maxWidth}" in template
    got = turn(web, template, 0)
    assert got.content == first and got.headers["content-type"] == "image/png"
    assert turn(web, template, 1).content == last
    assert turn(web, template, 2).status_code == 404 and turn(web, template, -1).status_code == 404


def test_a_page_wider_than_the_screen_is_made_smaller(shelf, web):
    template, _ = pages_of(web, shelf, cbz_of(shelf, make_image_bytes(size=(900, 1200))))
    got = turn(web, template, 0, 450)
    assert covers.image_size(got.content) == (450, 600) and got.headers["content-type"] == "image/jpeg"


@pytest.mark.parametrize("asked, width", [("", 1600), ("{maxWidth}", 1600), ("-5", 1600), ("1", 200), ("99999", 3000), ("800", 800)])
def test_the_width_is_kept_within_reason(asked, width):
    assert opds_api._width(asked) == width


def test_a_page_of_a_pdf_is_drawn_at_the_width_of_the_screen(shelf, web, make_pdf):
    template, count = pages_of(web, shelf, added(shelf, shutil.copy(make_pdf(pages=2), Path(shelf.collection_path) / "read.pdf")))
    got = turn(web, template, 1, 1200)
    assert count == 2 and got.headers["content-type"] == "image/jpeg" and abs(covers.image_size(got.content)[0] - 1200) <= 1


def test_a_page_that_is_no_picture_and_a_file_that_is_gone_are_404(shelf, web):
    path = cbz_of(shelf, b"not a picture")
    template, _ = pages_of(web, shelf, path)
    assert turn(web, template, 0).status_code == 404
    path.unlink()
    assert turn(web, template, 0).status_code == 404
    assert web.get("/opds/page/9999/0").status_code == 404


def test_a_file_whose_pages_were_not_counted_is_only_downloaded(shelf, web):
    path = cbz_of(shelf, make_image_bytes())
    with Library.for_settings(shelf) as lib:
        with lib.conn:
            lib.conn.execute("UPDATE files SET page_count = NULL")
    assert pages_of(web, shelf, path) == (None, 0)
