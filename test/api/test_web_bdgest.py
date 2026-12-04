"""Wishing for the albums of a bdgest.com Top 5 (a month or a year): the page is read, kept compressed and read again offline; the person unticks."""

import os

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from api.test_web_more import HEADERS, client, env  # noqa: E402,F401
from bdnex import wishlist  # noqa: E402
from bdnex.api import bdgest_api, link_api  # noqa: E402
from bdnex.importer import bdgest  # noqa: E402
from bdnex.importer.bedetheque import Bedetheque  # noqa: E402
from bdnex.library import Library  # noqa: E402

HERE = os.path.dirname(os.path.dirname(__file__))
MONTH_URL = "https://www.bdgest.com/top?DL=09%2F2026"
YEAR_URL = "https://www.bdgest.com/top/annuel?annee=2026"
NAINS = "https://www.bedetheque.com/BD-Nains-Tome-1-Redwin-de-la-Forge-245127.html"


def page(name):
    with open(os.path.join(HERE, name), "rb") as fh:
        return fh.read()


@pytest.fixture
def site(monkeypatch):
    """A fetcher that serves the two fixture pages, and counts the requests."""
    calls = []
    pages = {MONTH_URL: page("bdgest_top_2026_09.html"), YEAR_URL: page("bdgest_annuel_2026.html")}

    def fetch(url):
        calls.append(url)
        if url not in pages:
            raise OSError(f"no page {url}")
        return pages[url]

    monkeypatch.setattr(bdgest_api, "make_fetch", lambda settings: fetch)
    fetch.calls, fetch.pages = calls, pages
    return fetch


@pytest.fixture(autouse=True)
def fresh_list():
    link_api._index.update(key=None, list=None)


def look(web, **body):
    return web.post("/api/bdgest/preview", json=body, headers=HEADERS)


def test_a_month_shows_the_readers_lists_and_the_editors_picks_marked_new(env, site):
    settings, _, _ = env
    got = look(client(settings, allow_changes=True), kind="month", year=2026, month=9)
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["url"] == MONTH_URL and body["voters"] == 356 and body["from_library"] is False and site.calls == [MONTH_URL]
    assert [(one["id"], len(one["items"])) for one in body["lists"]] == [("readers", 5), ("readers-franco-belge", 5), ("readers-manga", 2),
                                                                       ("readers-comics", 2), ("editorial", 6)]
    first = body["lists"][0]["items"][0]
    assert first["label"] == "Nanbanjin" and first["votes"] == 83 and first["state"] == "new" and first["has_cover"] is True
    assert first["authors"] == "Pedrosa, Matsumoto" and first["publisher"] == "Dupuis"  # the podium does not say it: the month's long list does
    editorial = body["lists"][-1]
    assert "chroniquées par la rédaction" in editorial["label"] and editorial["items"][0]["note"] == 9.1


def test_the_page_is_kept_compressed_and_read_again_offline_until_asked_again(env, site):
    settings, _, _ = env
    web = client(settings, allow_changes=True)
    look(web, kind="month", year=2026, month=9)
    with Library.for_settings(settings, readonly=True) as lib:
        raw = lib.conn.execute("SELECT content FROM source_cache WHERE kind = 'bdgest_top'").fetchone()[0]
        assert raw[:1] == b"x" and len(raw) < len(site.pages[MONTH_URL])  # zlib: smaller than the page, like every stored page
        assert b"Nanbanjin" in lib.cache_get("bdgest", "bdgest_top", MONTH_URL)
    again = look(web, kind="month", year=2026, month=9).json()
    assert again["from_library"] is True and again["fetched"] and site.calls == [MONTH_URL]  # no second request
    site.pages[MONTH_URL] = site.pages[MONTH_URL].replace(b">83<", b">90<")
    assert look(web, kind="month", year=2026, month=9, refresh=True).json()["lists"][0]["items"][0]["votes"] == 90
    assert site.calls == [MONTH_URL, MONTH_URL]


def test_an_album_already_wished_or_owned_is_said(env, site):
    settings, _, _ = env
    web = client(settings, allow_changes=True)
    web.post("/api/wishlist", json={"albums": ["https://www.bedetheque.com/BD-Montefiore-541853.html"], "fetch": False}, headers=HEADERS)
    with Library.for_settings(settings) as lib:
        source = Bedetheque(lib, fetch=lambda url: b"", sleep=lambda s: None)
        have = wishlist.add(lib, source, "https://www.bedetheque.com/BD-Big-Sky-541954.html")["album_id"]
        lib.add_file(env[1], have)  # the file of the library is now that album's
    states = {i["album_id"]: i["state"] for i in look(web, kind="month", year=2026, month=9).json()["lists"][0]["items"]}
    assert states == {"542587": "new", "541853": "wished", "543160": "new", "544018": "new", "541954": "owned"}


def test_a_year_and_an_address_and_a_wrong_address(env, site):
    settings, _, _ = env
    web = client(settings, allow_changes=True)
    year = look(web, kind="year", year=2026).json()
    assert year["url"] == YEAR_URL and year["voters"] == 921 and year["votes"] == 11852
    items = year["lists"][0]["items"]
    assert [i["rank"] for i in items] == [1, 2, 3, 4, 5, 6, 7, 11, 39, 100] and items[6]["label"] == "Murena #14 · À l'ombre de Mithra"
    pasted = look(web, kind="address", url="http://bdgest.com/top?DL=9/2026&x=1").json()  # any spelling of the address: rebuilt
    assert pasted["url"] == MONTH_URL
    for bad in ("https://evil.example/top?DL=09%2F2026", "https://www.bdgest.com/forum/", "", "file:///etc/passwd"):
        assert look(web, kind="address", url=bad).status_code == 400
    assert look(web, kind="month", year=2026, month=13).status_code == 400
    assert look(web, kind="year", year=1999).status_code == 400
    assert look(web, kind="weekly").status_code == 400
    assert site.calls == [YEAR_URL, MONTH_URL]  # a refused address never reached the fetcher


def test_a_page_that_is_not_a_top_page_or_a_fetch_that_fails_is_said_and_nothing_is_kept(env, site):
    settings, _, _ = env
    web = client(settings, allow_changes=True)
    site.pages[MONTH_URL] = b"<html><body><h1>Just a moment...</h1><p>challenges.cloudflare.com</p></body></html>"
    got = look(web, kind="month", year=2026, month=9)
    assert got.status_code == 409
    site.pages[MONTH_URL] = b"<html><body><p>another page</p></body></html>"
    assert look(web, kind="month", year=2026, month=9).status_code == 409
    assert look(web, kind="month", year=2026, month=8).status_code == 502  # the fetcher could not get it
    with Library.for_settings(settings, readonly=True) as lib:
        assert lib.conn.execute("SELECT COUNT(*) FROM source_cache WHERE kind = 'bdgest_top'").fetchone()[0] == 0


def test_the_preview_is_a_change_it_reaches_the_site(env, site):
    settings, _, _ = env
    assert look(client(settings), kind="month", year=2026, month=9).status_code == 403
    assert site.calls == []


def test_the_ticked_albums_go_to_the_wishlist_by_their_addresses(env, site):
    settings, _, _ = env
    web = client(settings, allow_changes=True)
    items = look(web, kind="month", year=2026, month=9).json()["lists"][-1]["items"]  # the editors' picks, a new album of the list among them
    urls = [i["url"] for i in items[:3]]
    got = web.post("/api/wishlist", json={"albums": urls, "fetch": False}, headers=HEADERS).json()
    assert [a["label"] for a in got["added"]] and got["messages"] == []
    assert {r["url"] for r in web.get("/api/wishlist").json()["items"]} == set(urls)
    assert [i["state"] for i in look(web, kind="month", year=2026, month=9).json()["lists"][-1]["items"][:3]] == ["wished"] * 3


def test_a_cover_is_loaded_through_the_server_only_from_bedetheque_thumbnails(env, monkeypatch):
    settings, _, _ = env
    from helpers import _a_cover

    asked = []
    monkeypatch.setattr(Bedetheque, "fetch_cover", lambda self, url: asked.append(url) or _a_cover())
    web = client(settings, allow_changes=True)
    good = "https://www.bedetheque.com/cache/thb_couv/Couv_542587_fadd2e.jpg"
    assert web.get("/api/bdgest/cover", params={"url": good}).status_code == 200
    assert web.get("/api/bdgest/cover", params={"url": good}).status_code == 200 and asked == [good]  # kept: one request
    for bad in ("https://evil.example/cache/thb_couv/a.jpg", "https://www.bedetheque.com/cache/thb_couv/../../x.jpg",
                "https://www.bedetheque.com/BD-Nains-245127.html", "http://www.bedetheque.com/cache/thb_couv/a.jpg"):
        assert web.get("/api/bdgest/cover", params={"url": bad}).status_code == 400
    assert asked == [good]


def test_several_wishes_are_taken_back_in_one_step(env):
    settings, _, _ = env
    web = client(settings, allow_changes=True)
    urls = ["https://www.bedetheque.com/BD-Montefiore-541853.html", "https://www.bedetheque.com/BD-Big-Sky-541954.html", NAINS]
    web.post("/api/wishlist", json={"albums": urls, "fetch": False}, headers=HEADERS)
    ids = [i["album_id"] for i in web.get("/api/wishlist").json()["items"]]
    assert client(settings).post("/api/wishlist/remove", json={"album_ids": ids}, headers=HEADERS).status_code == 403
    assert web.post("/api/wishlist/remove", json={"album_ids": []}, headers=HEADERS).status_code == 400
    assert web.post("/api/wishlist/remove", json={"album_ids": ids[:2] + [9999]}, headers=HEADERS).json() == {"removed": 2, "not_wished": 1}
    assert len(web.get("/api/wishlist").json()["items"]) == 1
    assert web.post("/api/undo", headers=HEADERS).status_code == 200
    assert len(web.get("/api/wishlist").json()["items"]) == 3  # both at once


def test_the_command_lists_a_month_and_wishes_only_for_what_is_new(env, monkeypatch):
    import io

    from bdnex.ui import wish_cmd

    settings, _, _ = env
    pages = {MONTH_URL: page("bdgest_top_2026_09.html"), bdgest.year_url(2026, 2): page("bdgest_annuel_2026.html")}
    asked = []
    monkeypatch.setattr("bdnex.fetchers.build_fetcher", lambda s: lambda url: asked.append(url) or pages[url])

    def call(*argv):
        out = io.StringIO()
        return wish_cmd.run(["top", *argv], out=out), out.getvalue()

    def wished():
        with Library.for_settings(settings, readonly=True) as lib:
            return len(wishlist.rows(lib))

    code, said = call("09/2026")
    assert code == 0 and "Nanbanjin" in said and "Readers' favourites" in said and "read from the site" in said
    assert "Face A Face B" in said and "Fleurs de pierre" not in said and wished() == 0  # the editors' picks come with it; listing wishes for nothing
    code, said = call("09/2026", "--only", "readers", "--add")
    assert code == 0 and "5 album(s) wished for" in said and wished() == 5 and asked == [MONTH_URL]
    code, said = call("09/2026", "--add")  # the page is kept: no second request; the ones wished for already are said, only the others are added
    assert "kept in the library" in said and said.count("[wished]") == 8 and "3 album(s) wished for" in said and wished() == 8 and asked == [MONTH_URL]
    code, said = call("09/2026", "--origin", "manga", "--only", "readers", "--limit", "1")
    assert "Fleurs de pierre" in said and "Probleme" not in said and "Nanbanjin" not in said
    code, said = call("2026", "--origin", "manga")
    assert code == 0 and "Top 100 BD de 2026" in said and asked[-1] == bdgest.year_url(2026, 2)
    for bad in ("13/2026", "yesterday", "https://example.com/top?DL=09%2F2026"):
        assert call(bad)[0] == 2
    with pytest.raises(SystemExit):
        wish_cmd.run(["top"], out=io.StringIO())  # no period
