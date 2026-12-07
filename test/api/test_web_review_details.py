"""The Review page's details: what the file says next to what the album says, and the pages of a file to read."""
import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from test_web_browser import shelf  # noqa: E402,F401
from api.test_web_features import client, env  # noqa: E402,F401
from bdnex.library import Library  # noqa: E402


def test_a_review_item_carries_what_the_file_and_the_album_say(shelf):
    settings, book, a, b = shelf
    with Library.for_settings(settings) as lib:
        lib.flag_review(b, "the match looks doubtful: the file says 1945, the album is from 2013")
    item = next(i for i in client(settings).get("/api/review").json()["items"] if i["path"] == b)
    assert item["album"]["title"] == "Tonnerre" and "language" in item["album"] and "authors" in item["album"] and "summary" in item["album"]
    assert item["file"]["pages"] == 2 and isinstance(item["file"]["says"], dict)


def test_a_page_of_a_file_is_a_picture_and_says_how_many_pages_there_are(shelf):
    settings, book, a, b = shelf
    web = client(settings)
    file_id = next(i["file_id"] for i in web.get("/api/files", params={"q": "Blueberry"}).json()["items"] if i["path"] == b)
    first = web.get(f"/api/files/{file_id}/page/1", params={"width": 300})
    assert first.status_code == 200 and first.headers["content-type"] == "image/png" and first.content[:4] == b"\x89PNG"
    assert first.headers["x-page-count"] == "2"
    assert web.get(f"/api/files/{file_id}/page/2").status_code == 200
    assert web.get(f"/api/files/{file_id}/page/3").status_code == 404  # past the last page
    assert web.get(f"/api/files/{file_id}/page/0").status_code == 400
    assert web.get(f"/api/files/{file_id}/page/1", params={"width": 5000}).status_code == 422
    assert web.get("/api/files/99999/page/1").status_code == 404


def test_the_library_card_gets_what_the_file_and_its_album_say(shelf):
    settings, book, a, b = shelf
    web = client(settings)
    file_id = next(i["file_id"] for i in web.get("/api/files", params={"q": "Blueberry"}).json()["items"] if i["path"] == b)
    got = web.get(f"/api/browse/file/{file_id}").json()
    assert got["file"]["pages"] == 2 and got["album"]["title"] == "Tonnerre" and got["album"]["series"] == "Blueberry" and got["album"]["volume"] == 2
    assert got["album"]["publisher"] == "Dargaud" and "summary" in got["album"]
    assert web.get("/api/browse/file/99999").status_code == 404


def test_a_thumbnail_can_be_asked_at_a_size_for_the_icon_views(shelf):
    from bdnex.importer import covers  # noqa: F401  (the page reads the first page of the file itself)
    settings, book, a, b = shelf
    web = client(settings)
    file_id = next(i["file_id"] for i in web.get("/api/files", params={"q": "Blueberry"}).json()["items"] if i["path"] == b)
    small, big = web.get(f"/api/files/{file_id}/cover", params={"width": 100}), web.get(f"/api/files/{file_id}/cover", params={"width": 400})
    assert small.status_code == 200 and big.status_code == 200 and len(small.content) < len(big.content)
    assert web.get(f"/api/files/{file_id}/cover", params={"width": 5000}).status_code == 422


def test_the_library_page_offers_details_small_and_large_icons():
    from pathlib import Path

    script = (Path(__file__).resolve().parents[2] / "bdnex" / "api" / "static" / "library.js").read_text()
    for needle in ('"details", "small", "large"', "function drawGrid", "bdnex.libview", "/api/browse/file/"):
        assert needle in script


def test_ticks_are_cleared_when_the_selection_changes():
    from pathlib import Path

    script = (Path(__file__).resolve().parents[2] / "bdnex" / "api" / "static" / "library.js").read_text()
    body = script[script.index("function changed(keepFilters)"):][:260]
    assert "state.ticked.clear()" in body  # a tick in another folder must not reach an edit or an action that is not on screen


def test_the_card_gives_each_name_of_the_credits_apart_for_the_links(shelf):
    """A name holds a comma (`Arleston, Scotch`), so the line `Writer: Arleston, Scotch · …` cannot be split back into people: the names come as a list."""
    from bdnex.library import AlbumInfo, SeriesInfo

    settings, book, a, b = shelf
    with Library.for_settings(settings) as lib:
        album = lib.add_album(AlbumInfo("bedetheque", "31", "Le glyphe du bouffon", series=SeriesInfo("bedetheque", "3", "Les maîtres cartographes"), volume=2,
                                        language="fr", credits={"Writer": ["Arleston, Scotch"], "Colorist": ["Morel, Nathaly", "Sirvent, Alain"]}))
        lib.add_file(b, album)
    web = client(settings)
    file_id = next(i["file_id"] for i in web.get("/api/files", params={"q": "Blueberry"}).json()["items"] if i["path"] == b)
    got = web.get(f"/api/browse/file/{file_id}").json()["album"]
    assert got["credits"] == [["Writer", ["Arleston, Scotch"]], ["Colorist", ["Morel, Nathaly", "Sirvent, Alain"]]]
    assert got["series"] == "Les maîtres cartographes"
