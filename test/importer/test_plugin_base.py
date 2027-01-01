"""The base of a plugin (bdnex.importer.plugin), through the example of docs/dev/plugins.md: the guide can not drift from the code."""
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

from bdnex import net
from bdnex.config import build_settings
from bdnex.importer import registry
from bdnex.importer.source import SourceError
from bdnex.library import plugin_store
from helpers import _a_cover as picture

GUIDE = Path(__file__).parents[2] / "docs" / "dev" / "plugins.md"
SERIES, BOOK = "https://mysite.example/series/4", "https://mysite.example/book/{}"
ANSWERS = {
    "/search": [{"url": SERIES, "name": "Fell", "year": 2005}],
    "/series/4": [{"url": BOOK.format(n), "title": f"Fell {n}", "number": n} for n in (1, 2)],
    "/book/2": {"id": 2, "title": "Fell 2", "number": 2, "year": 2005, "isbn": None, "cover": "https://img.example/2.jpg", "series_id": 4, "series": "Fell", "writers": ["Ellis"]},
}


@pytest.fixture
def settings(tmp_path):
    return build_settings({"config_version": 2, "library": str(tmp_path / "lib.sqlite"), "cover": {"dir": str(tmp_path / "covers")}})[0]


@pytest.fixture
def site(settings, monkeypatch):
    """The example, in the plugins folder; `site.asked` is every address that was requested."""
    settings = settings.model_copy(update={"plugins": {"mysite": {"key": "s3cret"}}})
    folder = registry.plugins_folder()
    folder.mkdir(parents=True)
    (folder / "mysite.py").write_text(re.search(r"```python\n(# plugins/mysite\.py\n.*?)```", GUIDE.read_text(encoding="utf-8"), re.S).group(1), encoding="utf-8")
    asked = []

    def get(url, **_):
        asked.append(url)
        if "img.example" in url:
            return SimpleNamespace(status_code=200, content=picture(), raise_for_status=lambda: None)
        path = url.removeprefix("https://api.mysite.example").split("?")[0]
        return SimpleNamespace(status_code=200 if path in ANSWERS else 404, content=json.dumps(ANSWERS.get(path)).encode())

    monkeypatch.setattr(net, "get", get)
    sources, problems = registry.load_address_sources(settings)
    assert not problems
    found = sources["mysite"]
    found.asked = asked
    return found


def test_the_plugin_of_the_guide_searches_pairs_and_reads(site):
    assert registry.title_of(site) == "My site" and not site.missing()
    hit, = site.search("fell")
    assert hit.series and site.claims(hit.address) and not site.claims("https://elsewhere.example/book/2")
    plan = site.propose(hit.address, ["/c/Fell - T02.cbz", "/c/Fell - T09.cbz", "/c/Fell.cbz"])
    assert {path: offer.label for path, offer in plan.rows.items()} == {"/c/Fell - T02.cbz": "Fell 2"}  # no such volume, or none in the name: not guessed
    assert len(plan.choices) == 2 and "1 of 3" in plan.note
    album = site.album(plan.rows["/c/Fell - T02.cbz"].id, "/c/Fell - T02.cbz")
    assert (album.source, album.source_id, album.url, album.series.name) == ("mysite", "2", BOOK.format(2), "Fell")


def test_one_book_is_for_one_file(site):
    assert site.propose(BOOK.format(2), ["a.cbz"]).rows["a.cbz"].label == "Fell - Fell 2"
    with pytest.raises(ValueError, match="tick one file"):
        site.propose(BOOK.format(2), ["a.cbz", "b.cbz"])


def test_an_album_is_stored_under_the_name_of_its_source_whatever_the_author_wrote(site, monkeypatch):
    from bdnex.library import AlbumInfo, SeriesInfo

    monkeypatch.setattr(site, "book", lambda address: AlbumInfo("bedetheque", "2", "x", series=SeriesInfo("bedetheque", "4", "Fell")))
    album = site.album(BOOK.format(2), "a.cbz")
    assert (album.source, album.series.source) == ("mysite", "mysite")


def test_an_answer_is_kept_and_the_key_is_not(site):
    site.search("fell")
    site.search("fell")
    assert len(site.asked) == 1 and "key=s3cret" in site.asked[0]
    import sqlite3

    conn = sqlite3.connect(site.store.path)
    kept = conn.execute("SELECT plugin, name FROM kept").fetchall()
    conn.close()
    assert kept == [("mysite", "https://api.mysite.example/search?q=fell")]
    site.keep_days = 0
    site.search("fell")
    assert len(site.asked) == 2


def test_the_cover_is_downloaded_once_and_only_a_picture_is_kept(site, settings, monkeypatch, tmp_path):
    album = site.album(BOOK.format(2), "a.cbz")
    kept = site.cover(album)
    assert kept == site.cover(album) and (Path(settings.cover_path) / kept).read_bytes() == picture()
    assert sum("img.example" in url for url in site.asked) == 1
    monkeypatch.setattr(net, "get", lambda *a, **k: SimpleNamespace(status_code=200, content=b"<html>sorry</html>", raise_for_status=lambda: None))
    import dataclasses

    assert site.cover(dataclasses.replace(album, source_id="3")) is None


def test_what_goes_wrong_is_a_sentence_without_the_key_and_is_not_kept(site, monkeypatch):
    with pytest.raises(SourceError, match="My site has no such page"):
        site.album(BOOK.format(77), "a.cbz")

    def down(url, **_):
        raise requests.ConnectionError(f"can not reach {url}")

    monkeypatch.setattr(net, "get", down)
    with pytest.raises(SourceError, match="does not answer") as said:
        site.search("nope")
    assert "s3cret" not in str(said.value)
    monkeypatch.setattr(net, "get", lambda *a, **k: SimpleNamespace(status_code=200, content=b"<html>"))
    with pytest.raises(SourceError, match="something else"):
        site.search("nope")
    monkeypatch.setattr(net, "get", lambda *a, **k: SimpleNamespace(status_code=429, content=b"slow down"))
    with pytest.raises(SourceError, match="wait a minute"):
        site.search("nope")
    monkeypatch.setattr(net, "get", lambda *a, **k: SimpleNamespace(status_code=200, content=b"[]"))
    assert site.search("nope") == []


def test_a_web_page_goes_through_the_page_fetcher_and_a_challenge_is_not_kept(site, monkeypatch):
    from bdnex import fetchers

    answers = [b"<title>Just a moment...</title>", "<p>été</p>".encode()]
    monkeypatch.setattr(fetchers, "build_fetcher", lambda settings: lambda url: answers.pop(0))
    with pytest.raises(SourceError, match="robot"):
        site.page(SERIES)
    assert site.page(SERIES) == site.page(SERIES) == "<p>été</p>" and not answers and not site.asked


def test_a_drawer_is_the_plugins_own_and_a_damaged_file_is_an_empty_one(settings):
    one, two = (plugin_store.PluginStore(settings, name) for name in ("one", "two"))
    one.put("a", b"1")
    assert (one.get("a"), two.get("a"), one.get("b"), one.get("a", days=0)) == (b"1", None, None, None)
    plugin_store.path_for(settings).write_bytes(b"not a database" * 100)
    one.put("a", b"2")
    assert one.get("a") is None
