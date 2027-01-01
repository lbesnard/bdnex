"""examples/plugins/openlibrary.py, from the search to the score of the cover, over what the site really answered (shortened)."""
import json
import shutil
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
pytest.importorskip("cv2")

from api.test_web_more import HEADERS, client, env  # noqa: E402,F401
from bdnex import net  # noqa: E402
from bdnex.importer import covers, registry  # noqa: E402
from bdnex.importer.source import SourceError  # noqa: E402
from bdnex.library import Library  # noqa: E402
from library.test_editions import art, jpeg  # noqa: E402

EXAMPLE = Path(__file__).parents[2] / "examples" / "plugins" / "openlibrary.py"
MAUS = "https://openlibrary.org/books/OL10487209M"
SEARCH = {"docs": [{"author_name": ["Art Spiegelman"], "cover_edition_key": "OL10487209M", "first_publish_year": 1986, "title": "Maus I"},
                   {"author_name": ["Art Spiegelman"], "first_publish_year": 2011, "title": "MetaMaus"}]}
BOOK = {"OLID:OL10487209M": {"url": "http://openlibrary.org/books/OL10487209M/Maus", "title": "Maus", "authors": [{"name": "Art Spiegelman"}],
                             "identifiers": {"isbn_10": ["0329144537"], "isbn_13": ["9780329144531"]}, "publishers": [{"name": "Pantheon Books"}],
                             "publish_date": "1986", "cover": {"large": "https://covers.openlibrary.org/b/id/10210168-L.jpg"}}}


@pytest.fixture
def answers(monkeypatch):
    def get(url, **_):
        if url.startswith("https://covers."):
            return SimpleNamespace(status_code=200, content=jpeg(art(5)), raise_for_status=lambda: None)
        found = SEARCH if "/search.json?" in url else BOOK if "OL10487209M" in url else {}
        return SimpleNamespace(status_code=200, content=json.dumps(found).encode())

    monkeypatch.setattr(net, "get", get)
    registry.plugins_folder().mkdir(parents=True)
    shutil.copy(EXAMPLE, registry.plugins_folder())


def test_a_file_is_searched_linked_and_its_cover_compared(env, answers, monkeypatch):
    monkeypatch.setattr(covers, "opencv_installed", lambda: True)  # the suite switches it off
    settings, path, _ = env
    settings = settings.model_copy(update={"cover": settings.cover.model_copy(update={"check": True})})
    with zipfile.ZipFile(path, "w") as comic:
        comic.writestr("page000.jpg", jpeg(art(5)))
    web = client(settings, allow_changes=True)
    hit, = web.get("/api/browse/sources/search", params={"source": "openlibrary", "q": "maus"}).json()["items"]  # (the one without a cover is left out)
    assert (hit["url"], hit["label"], hit["about"], hit["type"]) == (MAUS, "Maus I", "Art Spiegelman · 1986", "album")
    with Library.for_settings(settings, readonly=True) as lib:
        fid = lib.get_file(path)["id"]
    plan = web.post("/api/browse/link/plan", json={"file_ids": [fid], "text": hit["url"]}, headers=HEADERS).json()
    done = web.post("/api/browse/link/apply", json={"source": plan["source"], "links": [{"file_id": fid, "target": plan["rows"][0]["target"]["id"]}]}, headers=HEADERS)
    assert done.status_code == 200, done.text
    with Library.for_settings(settings, readonly=True) as lib:
        file = lib.get_file(path)
        album = lib.get_album(file["album_id"])
    assert (album["source"], album["title"], album["year"], album["isbn"], album["publisher"]) == ("openlibrary", "Maus", 1986, "9780329144531", "Pantheon Books")
    assert album["credits"] == {"Writer": ["Art Spiegelman"]} and album["cover_file"] == "openlibrary/OL10487209M/cover.jpg"
    assert file["cover_score"] > 50


def test_an_address_with_the_title_is_read_and_an_unknown_book_is_said(env, answers):
    source = registry.address_sources(env[0])["openlibrary"]
    assert source.claims(MAUS + "/Maus") and not source.claims("https://openlibrary.org/works/OL2056818W")
    assert source.album(MAUS + "/Maus", "a.cbz").source_id == "OL10487209M"
    with pytest.raises(SourceError, match="no such book"):
        source.album("https://openlibrary.org/books/OL1M", "a.cbz")
