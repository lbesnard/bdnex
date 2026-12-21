"""The wishlist: albums you want and have no file for. Wished for offline, read by a task, cleared by the file that arrives."""

import os

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from api.test_web_more import FILE, HEADERS, client, env, wait  # noqa: E402,F401
from bdnex import wishlist  # noqa: E402
from bdnex.api import link_api  # noqa: E402
from bdnex.importer.bedetheque import Bedetheque  # noqa: E402
from bdnex.library import Library  # noqa: E402
from bdnex.ui import wish_cmd  # noqa: E402
from helpers import FakeWeb, _a_cover  # noqa: E402

NAINS = "https://www.bedetheque.com/BD-Nains-Tome-1-Redwin-de-la-Forge-245127.html"


@pytest.fixture(autouse=True)
def fresh_list():
    link_api._index.update(key=None, list=None)


def wish(web, *albums, fetch=False):
    return web.post("/api/wishlist", json={"albums": list(albums), "fetch": fetch}, headers=HEADERS)


def test_a_wished_album_is_listed_with_no_file_and_nothing_read(env):
    settings, _, _ = env
    web = client(settings, allow_changes=True)
    got = wish(web, NAINS)
    assert got.status_code == 200, got.text
    assert got.json()["added"][0]["already"] is False and got.json()["job"] is None
    items = web.get("/api/wishlist").json()["items"]
    assert len(items) == 1 and items[0]["url"] == NAINS and "Nains" in items[0]["label"]
    assert items[0]["read"] is False and items[0]["added"]  # only what the album list says: its page is read afterwards
    assert wish(web, NAINS).json()["added"][0]["already"] is True  # twice is one wish
    assert len(web.get("/api/wishlist").json()["items"]) == 1


def test_a_wish_is_a_change_and_needs_the_permission(env):
    settings, _, _ = env
    assert wish(client(settings), NAINS).status_code == 403
    web = client(settings, allow_changes=True)
    assert web.post("/api/wishlist", json={"albums": []}, headers=HEADERS).status_code == 400


def test_an_album_you_already_have_is_refused_with_a_reason(env):
    settings, path, _ = env
    web = client(settings, allow_changes=True)
    wish(web, NAINS)
    with Library.for_settings(settings) as lib:
        wanted = wishlist.rows(lib)[0]["album_id"]
        lib.set_file_album(path, wanted)  # the file arrives
    got = wish(web, NAINS).json()
    assert got["added"] == [] and "already have" in got["messages"][0]


def test_something_that_is_not_an_album_is_said(env):
    settings, _, _ = env
    got = wish(client(settings, allow_changes=True), "not an album").json()
    assert got["added"] == [] and "not an album of the list" in got["messages"][0]


def test_a_file_linked_to_the_album_grants_the_wish_whatever_linked_it(env):
    settings, path, _ = env
    web = client(settings, allow_changes=True)
    wish(web, NAINS)
    with Library.for_settings(settings) as lib:
        album_id = wishlist.rows(lib)[0]["album_id"]
        lib.set_file_album(path, album_id)
    assert web.get("/api/wishlist").json()["items"] == []
    with Library.for_settings(settings, readonly=True) as lib:
        assert lib.get_album(album_id) is not None  # the album stays: it is the file's now


def test_a_new_file_registered_on_the_album_grants_it_too(env, make_cbz, tmp_path):
    settings, _, _ = env
    web = client(settings, allow_changes=True)
    wish(web, NAINS)
    other = make_cbz("Nains - T01 bis.cbz", pages=2, directory=str(tmp_path / "comics"))
    with Library.for_settings(settings) as lib:
        lib.add_file(other, wishlist.rows(lib)[0]["album_id"])
    assert web.get("/api/wishlist").json()["items"] == []


def test_taking_a_wish_back_forgets_the_record_and_undo_puts_it_back(env):
    settings, _, _ = env
    web = client(settings, allow_changes=True)
    wish(web, NAINS)
    album_id = web.get("/api/wishlist").json()["items"][0]["album_id"]
    assert web.delete(f"/api/wishlist/{album_id}", headers=HEADERS).status_code == 200
    assert web.get("/api/wishlist").json()["items"] == []
    with Library.for_settings(settings, readonly=True) as lib:
        assert lib.get_album(album_id) is None  # nothing of yours was on it: the record goes
    assert web.delete(f"/api/wishlist/{album_id}", headers=HEADERS).status_code == 404
    assert web.post("/api/undo", headers=HEADERS).status_code == 200
    assert len(web.get("/api/wishlist").json()["items"]) == 1


def test_a_wish_can_be_found_with_a_query(env):
    settings, _, _ = env
    wish(client(settings, allow_changes=True), NAINS)
    with Library.for_settings(settings, readonly=True) as lib:
        assert [r["url"] for r in lib.query(["attr:wanted"], files=False)] == [NAINS]


def test_the_task_reads_the_page_and_downloads_the_cover(env, monkeypatch):
    settings, _, _ = env
    wish(client(settings, allow_changes=True), NAINS)
    with Library.for_settings(settings) as lib:
        source = Bedetheque(lib, fetch=FakeWeb(), sleep=lambda s: None)
        monkeypatch.setattr(source, "fetch_cover", lambda url: _a_cover())
        said = []
        done = wishlist.fetch(lib, settings, source, say=said.append)
        assert done["read"] == 1 and done["covers"] == 1 and done["failed"] == 0, said
        row = wishlist.rows(lib)[0]
        assert row["read"] is True and row["has_cover"] is True and row["added"]  # still wanted, now with its details
        assert wishlist.fetch(lib, settings, source, say=said.append) == {"read": 0, "covers": 0, "failed": 0}  # nothing left to read


def test_a_cover_that_failed_is_asked_again_and_a_picture_is_checked_before_it_is_kept(env, monkeypatch):
    settings, _, _ = env
    wish(client(settings, allow_changes=True), NAINS)
    with Library.for_settings(settings) as lib:
        source = Bedetheque(lib, fetch=FakeWeb(), sleep=lambda s: None)
        said = []
        monkeypatch.setattr(source, "fetch_cover", lambda url: b"<html>not a picture</html>")
        done = wishlist.fetch(lib, settings, source, say=said.append)
        assert done == {"read": 1, "covers": 0, "failed": 0} and any("cover not downloaded" in line for line in said)
        assert said[0].startswith("[1/1] reading") and wishlist.rows(lib)[0]["has_cover"] is False  # the page is read, the "cover" is not kept
        monkeypatch.setattr(source, "fetch_cover", lambda url: _a_cover())
        assert wishlist.fetch(lib, settings, source, say=said.append) == {"read": 0, "covers": 1, "failed": 0}  # the next run only asks for the cover
        assert wishlist.rows(lib)[0]["has_cover"] is True


def test_a_page_that_cannot_be_read_is_left_for_the_next_time(env):
    settings, _, _ = env
    wish(client(settings, allow_changes=True), NAINS)

    class Down(Bedetheque):
        def album_info(self, url, recache=False, album_fresh=False):
            raise OSError("down")

    with Library.for_settings(settings) as lib:
        done = wishlist.fetch(lib, settings, Down(lib, fetch=FakeWeb(), sleep=lambda s: None), say=lambda line: None)
        assert done["failed"] == 1 and wishlist.rows(lib)[0]["read"] is False


def test_the_command_lists_adds_and_removes(env, capsys):
    import io

    def call(*argv):
        out = io.StringIO()
        return wish_cmd.run(list(argv), out=out), out.getvalue()

    assert call() == (0, call()[1]) and "Nothing wanted" in call()[1]
    code, said = call("add", "245127", "nope")
    assert code == 1 and "wanted:" in said and "nope" in capsys.readouterr().err  # the second is refused, the first is kept
    listed = call()[1]
    assert "Nains" in listed and "page not read yet" in listed
    number = listed.split()[0]
    assert call("rm", number)[0] == 0 and call("rm", number)[0] == 1
    assert "Nothing wanted" in call()[1]


def test_a_wished_album_is_not_counted_as_part_of_the_library(env):
    settings, _, _ = env
    web = client(settings, allow_changes=True)
    before = web.get("/api/overview").json()
    stats = web.get("/api/stats").json()
    series = [s["name"] for s in web.get("/api/series").json()["items"]]
    wish(web, NAINS)
    after = web.get("/api/overview").json()
    assert (after["albums"], after["series"], after["partial"], after["decades"]) == (before["albums"], before["series"], before["partial"], before["decades"])
    assert web.get("/api/stats").json()["albums"] == stats["albums"]
    assert [s["name"] for s in web.get("/api/series").json()["items"]] == series  # no series of its own with nothing owned


def test_a_wished_album_opens_in_the_album_window_with_what_says_it_is_wanted_and_unread(env):
    settings, _, _ = env
    web = client(settings, allow_changes=True)
    wish(web, NAINS)
    album_id = web.get("/api/wishlist").json()["items"][0]["album_id"]
    got = web.get(f"/api/albums/{album_id}").json()  # what the Wishlist page's click opens: the album window reads this
    assert got["files"] == [] and got["marks"]["wanted"] and got["extra"]["partial"] is True and got["url"] == NAINS
    with Library.for_settings(settings) as lib:
        wishlist.fetch(lib, settings, Bedetheque(lib, fetch=FakeWeb(), sleep=lambda s: None), say=lambda line: None)
    read = web.get(f"/api/albums/{album_id}").json()
    assert read["marks"]["wanted"] and not read["extra"].get("partial") and read["credits"]  # now it has its authors (and genres, summary) to show


@pytest.fixture
def many(env):
    """Five wished albums with authors, genres and years, wished on different days."""
    from bdnex.library import AlbumInfo, SeriesInfo

    settings, _, _ = env
    spec = [("Zorglub", "Zorglub", 2, 2010, "Franquin", ["Humour"], "2026-01-03", "Dupuis"),
            ("Écho", "Les échos", 1, 1999, "Moebius", ["Science-fiction", "Humour"], "2026-01-01", "Casterman"),
            ("Alpha", "Alpha", 1, 2020, "Hugo", ["Aventure"], "2026-01-05", "Delcourt"),
            ("Alpha", "Alpha", 10, 2021, "Hugo", ["Aventure"], "2026-01-04", "Delcourt"),
            (None, "Sans année", None, None, "Zed", [], "2026-01-02", None)]
    with Library.for_settings(settings) as lib:
        for n, (series, title, volume, year, author, genres, day, publisher) in enumerate(spec):
            info = AlbumInfo("bedetheque", f"9{n}", title, series=SeriesInfo("bedetheque", f"s{n}", series) if series else None, volume=volume, year=year,
                             credits={"Writer": [author]}, genres=genres, publisher=publisher, url=f"https://www.bedetheque.com/BD-X-9{n}.html",
                             extra={"partial": n == 4})
            lib.set_attr("album", lib.add_album(info), "wanted", day)
    return settings


def names(web, **params):
    got = web.get("/api/wishlist", params=params).json()
    return [i["label"] for i in got["items"]], got


def test_the_wishlist_is_sorted_on_the_whole_list(many):
    web = client(many, allow_changes=True)

    def column(key, **params):
        return [r[key] for r in web.get("/api/wishlist", params=params).json()["items"]]

    assert column("added", sort="added") == ["2026-01-01", "2026-01-02", "2026-01-03", "2026-01-04", "2026-01-05"]
    assert column("added", sort="added", desc="true") == ["2026-01-05", "2026-01-04", "2026-01-03", "2026-01-02", "2026-01-01"]
    assert column("year", sort="year") == [1999, 2010, 2020, 2021, None]  # no year: last
    assert column("year", sort="year", desc="true") == [None, 2021, 2020, 2010, 1999]
    assert column("label", sort="title") == sorted(column("label", sort="title"), key=lambda t: t.casefold().replace("é", "e")) and column("label", sort="title")[0].startswith("Alpha - T01")
    assert [(r["series"], r["volume"]) for r in web.get("/api/wishlist", params={"sort": "series"}).json()["items"]][:2] == [("Alpha", 1), ("Alpha", 10)]  # 1 before 10
    assert column("authors", sort="authors") == ["Franquin", "Hugo", "Hugo", "Moebius", "Zed"]
    assert column("publisher", sort="publisher")[-1] is None  # none: last
    assert web.get("/api/wishlist", params={"sort": "price"}).status_code == 400


def test_the_wishlist_is_filtered_by_words_genre_and_year_and_the_filters_are_counted(many):
    web = client(many, allow_changes=True)
    first = web.get("/api/wishlist").json()
    assert first["total"] == first["count"] == 5 and first["unread"] == 1
    assert dict(first["genres"]) == {"Humour": 2, "Aventure": 2, "Science-fiction": 1} and first["years"] == [[2021, 1], [2020, 1], [2010, 1], [1999, 1]]
    only = lambda **p: web.get("/api/wishlist", params=p).json()  # noqa: E731
    assert only(genre="Humour")["count"] == 2 and only(genre="Humour")["total"] == 5  # the filter narrows the list, not what it counts
    assert only(year=2020)["count"] == 1 and only(genre="Humour", year=1999)["count"] == 1 and only(genre="Aventure", year=1999)["count"] == 0
    assert {i["series"] for i in only(q="alpha hugo")["items"]} == {"Alpha"}  # words in any of the fields, every word needed
    assert only(q="moebius")["count"] == 1 and only(q="ECHO")["count"] == 1  # authors; case and accents do not matter
    assert only(q="dupuis")["count"] == 1  # the publisher
    assert only(q="nothing here")["count"] == 0


def test_a_later_page_goes_on_from_the_same_order(many):
    web = client(many, allow_changes=True)
    everything = [i["album_id"] for i in web.get("/api/wishlist", params={"sort": "title", "desc": "true", "limit": 500}).json()["items"]]
    paged = []
    for offset in (0, 2, 4):
        got = web.get("/api/wishlist", params={"sort": "title", "desc": "true", "limit": 2, "offset": offset}).json()
        assert got["count"] == 5 and got["limit"] == 2
        paged += [i["album_id"] for i in got["items"]]
    assert paged == everything and len(set(paged)) == 5
    assert web.get("/api/wishlist", params={"limit": 0}).status_code == 422


def test_an_album_whose_cover_never_came_is_still_counted_as_missing_something(env, monkeypatch):
    settings, _, _ = env
    web = client(settings, allow_changes=True)
    wish(web, NAINS)
    first = web.get("/api/wishlist").json()
    assert (first["unread"], first["missing"]) == (1, 1) and first["items"][0]["to_fetch"] is True
    with Library.for_settings(settings) as lib:
        source = Bedetheque(lib, fetch=FakeWeb(), sleep=lambda s: None)
        monkeypatch.setattr(source, "fetch_cover", lambda url: (_ for _ in ()).throw(OSError("down")))
        wishlist.fetch(lib, settings, source, say=lambda line: None)  # the page is read, the cover is not (the server went down between the two)
    half = web.get("/api/wishlist").json()
    assert (half["unread"], half["missing"]) == (0, 1) and half["items"][0]["to_fetch"] is True  # the button is still offered
    with Library.for_settings(settings) as lib:
        source = Bedetheque(lib, fetch=FakeWeb(), sleep=lambda s: None)
        monkeypatch.setattr(source, "fetch_cover", lambda url: _a_cover())
        wishlist.fetch(lib, settings, source, say=lambda line: None)
    done = web.get("/api/wishlist").json()
    assert (done["unread"], done["missing"]) == (0, 0) and done["items"][0]["to_fetch"] is False


def test_the_pages_and_the_covers_are_two_pieces_of_work(env, monkeypatch):
    settings, _, _ = env
    wish(client(settings, allow_changes=True), NAINS)
    with Library.for_settings(settings) as lib:
        source = Bedetheque(lib, fetch=FakeWeb(), sleep=lambda s: None)
        asked = []
        monkeypatch.setattr(source, "fetch_cover", lambda url: asked.append(url) or _a_cover())
        assert wishlist.fetch(lib, settings, source, say=lambda line: None, covers=False) == {"read": 1, "covers": 0, "failed": 0} and asked == []  # pages only
        assert wishlist.rows(lib)[0]["has_cover"] is False and wishlist.rows(lib)[0]["to_fetch"] is True
        assert wishlist.fetch_covers(lib, settings, source, say=lambda line: None) == {"covers": 1, "failed": 0} and len(asked) == 1
        assert wishlist.rows(lib)[0]["has_cover"] is True
        assert wishlist.fetch_covers(lib, settings, source, say=lambda line: None) == {"covers": 0, "failed": 0}  # nothing left


def test_the_covers_task_follows_the_pages_being_read_and_does_a_last_pass_after_them(env, monkeypatch):
    settings, _, _ = env
    wish(client(settings, allow_changes=True), NAINS)
    with Library.for_settings(settings) as lib:
        source = Bedetheque(lib, fetch=FakeWeb(), sleep=lambda s: None)
        monkeypatch.setattr(source, "fetch_cover", lambda url: _a_cover())
        asked = iter([True, True, False])  # the pages are read for two looks, then they are not
        seen = []

        def reading():
            answer = next(asked)
            seen.append(answer)
            if len(seen) == 2:  # the page of the album arrives between two looks
                wishlist.fetch(lib, settings, source, say=lambda line: None, covers=False)
            return answer

        done = wishlist.fetch_covers(lib, settings, source, say=lambda line: None, keep_going=reading, wait=0)
        assert seen == [True, True, False] and done == {"covers": 1, "failed": 0}  # picked up as soon as the page was there, then it stopped
        assert wishlist.rows(lib)[0]["has_cover"] is True


def test_a_cover_that_fails_is_not_asked_again_in_the_same_run(env, monkeypatch):
    settings, _, _ = env
    wish(client(settings, allow_changes=True), NAINS)
    with Library.for_settings(settings) as lib:
        source = Bedetheque(lib, fetch=FakeWeb(), sleep=lambda s: None)
        wishlist.fetch(lib, settings, source, say=lambda line: None, covers=False)
        asked = []
        monkeypatch.setattr(source, "fetch_cover", lambda url: asked.append(url) or (_ for _ in ()).throw(OSError("down")))
        looks = iter([True, True, True, False])
        done = wishlist.fetch_covers(lib, settings, source, say=lambda line: None, keep_going=lambda: next(looks), wait=0)
        assert done == {"covers": 0, "failed": 1} and len(asked) == 1  # four looks, one request


def test_the_commands_read_pages_only_or_covers_only(env, monkeypatch):
    import io

    from bdnex.importer import registry
    from bdnex.ui import wish_cmd

    settings, _, _ = env
    wish(client(settings, allow_changes=True), NAINS)

    def source_of_the_fixtures(name, library, options):
        source = Bedetheque(library, fetch=FakeWeb(), sleep=lambda s: None)
        source.fetch_cover = lambda url: _a_cover()
        return source

    monkeypatch.setattr(registry, "create_source", source_of_the_fixtures)
    out = io.StringIO()
    assert wish_cmd.run(["fetch", "--no-covers"], out=out) == 0 and "1 page(s) read" in out.getvalue() and "cover(s)" not in out.getvalue()
    out = io.StringIO()
    assert wish_cmd.run(["covers"], out=out) == 0 and "1 cover(s) downloaded" in out.getvalue()
    with pytest.raises(SystemExit):
        wish_cmd.run(["covers", "x"], out=io.StringIO())  # takes no album


def test_adding_albums_starts_the_pages_task_and_the_covers_task(env, monkeypatch):
    from bdnex.api import jobs

    settings, _, _ = env
    for name in ("wish-fetch", "wish-covers"):
        monkeypatch.setitem(jobs.SPECS, name, jobs.Spec(name, True, lambda o, s: ((lambda out: 0), []), preview=False, listed=False, lane=jobs.SPECS[name].lane))
    web = client(settings, allow_changes=True)
    got = web.post("/api/wishlist", json={"albums": [NAINS], "fetch": True}, headers=HEADERS).json()
    assert got["job"]
    wait(web, got["job"])
    commands = sorted(j["command"] for j in web.get("/api/jobs").json()["items"])
    assert commands == ["wish-covers", "wish-fetch"]


def test_pages_that_failed_are_asked_for_again_in_the_same_run(env, monkeypatch):
    settings, _, _ = env
    wish(client(settings, allow_changes=True), NAINS)
    asked = []

    class Anywhere(FakeWeb):  # every album of the list has the fixture's page; the first request of the second one fails
        def __call__(self, url):
            asked.append(url)
            if url.endswith("-1000000.html") and asked.count(url) == 1:
                raise OSError("busy")
            if url.startswith("https://www.bedetheque.com/BD-") and url not in self.pages:
                return super().__call__(NAINS)
            return super().__call__(url)

    with Library.for_settings(settings) as lib:
        source = Bedetheque(lib, fetch=Anywhere(), sleep=lambda s: None)
        monkeypatch.setattr(source, "fetch_cover", lambda url: _a_cover())
        wishlist.add(lib, source, "1000000")
        said = []
        done = wishlist.fetch(lib, settings, source, say=said.append, covers=False)
        assert done["failed"] == 0 and done["read"] == 2, said
        assert any("asking again" in line for line in said) and asked.count([u for u in asked if u.endswith("-1000000.html")][0]) == 2


def test_the_pages_are_fetched_by_every_endpoint_at_once(env, monkeypatch):
    import threading
    import time

    settings, _, _ = env
    wish(client(settings, allow_changes=True), NAINS)
    inside, most, lock = [0], [0], threading.Lock()

    class Slow(FakeWeb):
        def __call__(self, url):
            with lock:
                inside[0] += 1
                most[0] = max(most[0], inside[0])
            time.sleep(0.3)
            with lock:
                inside[0] -= 1
            if url.startswith("https://www.bedetheque.com/BD-") and url not in self.pages:
                return super().__call__(NAINS)
            return super().__call__(url)

    with Library.for_settings(settings) as lib:
        source = Bedetheque(lib, fetch=Slow(), sleep=lambda s: None)
        source.parallel = 3  # three endpoints
        for number in ("1000000", "1000001", "1000002"):
            wishlist.add(lib, source, number)
        done = wishlist.fetch(lib, settings, source, say=lambda line: None, covers=False)
        assert done["read"] == 4 and most[0] >= 2  # (the fixture's series page is read once, then it is cached)


def test_the_wishlist_can_be_cut_into_series_albums_and_one_shots(env):
    settings, _, _ = env
    wish(client(settings, allow_changes=True), NAINS)
    with Library.for_settings(settings) as lib:
        album = wishlist.rows(lib)[0]["album_id"]
        assert wishlist.rows(lib)[0]["series"]
        assert wishlist.listing(lib, kind="series")["count"] == 1 and wishlist.listing(lib, kind="oneshot")["count"] == 0
        lib.conn.execute("UPDATE albums SET series_id = NULL, kind = 'oneshot' WHERE id = ?", (album,))
        lib.conn.commit()
        assert wishlist.listing(lib, kind="series")["count"] == 0 and wishlist.listing(lib, kind="oneshot")["count"] == 1
        assert wishlist.listing(lib)["count"] == 1
        with pytest.raises(ValueError):
            wishlist.listing(lib, kind="both")
    web = client(settings)
    assert web.get("/api/wishlist?kind=oneshot").json()["count"] == 1 and web.get("/api/wishlist?kind=nope").status_code == 400


def test_the_origin_a_top_page_gave_is_kept_with_the_wish_and_filters_the_list(env):
    settings, _, _ = env
    web = client(settings, allow_changes=True)
    got = web.post("/api/wishlist", json={"albums": [NAINS], "fetch": False, "origins": {NAINS: " manga "}}, headers=HEADERS)
    assert got.status_code == 200 and got.json()["added"], got.text
    listed = web.get("/api/wishlist").json()
    assert listed["items"][0]["origin"] == "Manga" and listed["origins"] == [["Manga", 1]]
    assert web.get("/api/wishlist?origin=Manga").json()["count"] == 1
    assert web.get("/api/wishlist?origin=Comics").json()["count"] == 0 and web.get("/api/wishlist?origin=none").json()["count"] == 0
    assert web.get("/api/wishlist?origin=Mangas").status_code == 400
    # an origin that is not one of the three (the page's "Tout") is not kept
    assert wishlist.origin_of("Tout") is None and wishlist.origin_of("Franco-Belge") == "Franco-Belge"


def test_the_stored_top_pages_say_the_origin_of_their_albums(env):
    from bdnex.importer import bdgest

    settings, _, _ = env
    page = {"lists": [{"id": "readers-manga", "origin": "Manga", "items": [{"album_id": "7", "origin": None}, {"album_id": "8", "origin": "Comics"}, {"album_id": "9", "origin": "Tout"}]}]}
    assert wishlist.origins_in(page) == {"7": "Manga", "8": "Comics", "9": "Manga"}  # the album's own origin first, else the list's (an item saying "Tout" has none of its own)
    with Library.for_settings(settings) as lib:
        here = os.path.dirname(__file__)
        lib.cache_put(bdgest.SOURCE, bdgest.KIND, bdgest.month_url(2026, 9), open(os.path.join(here, "..", "bdgest_top_2026_09.html"), encoding="utf-8").read())
        lib.cache_put(bdgest.SOURCE, bdgest.KIND, bdgest.month_url(2026, 8), "<html>not a top page</html>")  # ignored, never a failure
        assert set(wishlist._origins_on_stored_pages(lib).values()) >= {"Franco-Belge", "Comics"}


def test_albums_wished_before_the_origin_was_noted_get_it_once_for_good(env, monkeypatch):
    """The origin of an old wish used to be worked out from the stored Top pages at every start (30 pages parsed: the first look at the wishlist waited);
    now it is written once, as the mark every newer wish has, and the pages are not read again."""
    from bdnex.importer import bdgest

    settings, _, _ = env
    web = client(settings, allow_changes=True)
    wish(web, NAINS)
    with Library.for_settings(settings) as lib:
        number = lib.conn.execute("SELECT source_id FROM albums WHERE id = ?", (wishlist.rows(lib)[0]["album_id"],)).fetchone()[0]
        lib.cache_put(bdgest.SOURCE, bdgest.KIND, bdgest.month_url(2026, 9), "<html>a top page</html>")
    assert web.get("/api/wishlist").json()["origins"] == [["none", 1]]
    real, parsed = bdgest.parse, []
    monkeypatch.setattr(bdgest, "parse", lambda text, kind: (parsed.append(kind), {"lists": [{"origin": "Comics", "items": [{"album_id": number}]}]})[1])
    with Library.for_settings(settings) as lib:
        assert wishlist.settle_origins(lib) == 1 and len(parsed) == 1
    got = web.get("/api/wishlist?origin=Comics").json()
    assert got["count"] == 1 and got["items"][0]["origin"] == "Comics"
    with Library.for_settings(settings) as lib:
        assert wishlist.settle_origins(lib) == 0 and len(parsed) == 1  # (done: the pages are not parsed again)
    monkeypatch.setattr(bdgest, "parse", real)
    assert web.get("/api/wishlist?origin=Comics").json()["count"] == 1  # (and it is in the library for good, not worked out per request)


def test_settling_the_origins_of_a_library_with_no_wish_is_noted_and_changes_nothing_else(env):
    settings, _, _ = env
    with Library.for_settings(settings) as lib:
        assert wishlist.settle_origins(lib) == 0
        assert lib.get_meta(wishlist.SETTLED)


@pytest.fixture
def rated_wishes(env):
    """Four wished albums: a 5.0 from two votes, a 4.6 from three hundred, a 3.2 from forty, and one nobody rated."""
    from bdnex.library import AlbumInfo, SeriesInfo

    settings, _, _ = env
    spec = [("Mince", 5.0, 2), ("Solide", 4.6, 300), ("Moyen", 3.2, 40), ("Inconnu", None, None)]
    with Library.for_settings(settings) as lib:
        for n, (title, mark, votes) in enumerate(spec):
            info = AlbumInfo("bedetheque", f"7{n}", title, series=SeriesInfo("bedetheque", f"r{n}", title), volume=1, rating=mark,
                             extra={"rating_votes": votes} if votes else {}, url=f"https://www.bedetheque.com/BD-R-7{n}.html")
            lib.set_attr("album", lib.add_album(info), "wanted", f"2026-02-0{n + 1}")
    return settings


def test_a_wish_carries_its_rating_votes_and_weighted_rating(rated_wishes):
    from bdnex import ratings

    web = client(rated_wishes)
    items = {i["label"].split(" - ")[0]: i for i in web.get("/api/wishlist").json()["items"]}
    assert (items["Solide"]["rating"], items["Solide"]["votes"]) == (4.6, 300) and items["Inconnu"]["rating"] is None and items["Inconnu"]["weighted"] is None
    assert items["Mince"]["weighted"] < items["Mince"]["rating"] < 5.01 and items["Mince"]["weighted"] < items["Solide"]["weighted"]
    with Library.for_settings(rated_wishes, readonly=True) as lib:
        assert items["Moyen"]["weighted"] == pytest.approx(ratings.weighted(3.2, 40, ratings.library_mean(lib.conn)))


def test_the_wishlist_sorts_on_a_rating_with_the_unrated_last_either_way(rated_wishes):
    web = client(rated_wishes)
    order = lambda **p: [i["label"].split(" - ")[0] for i in web.get("/api/wishlist", params=p).json()["items"]]  # noqa: E731
    assert order(sort="rating", desc="true") == ["Mince", "Solide", "Moyen", "Inconnu"]  # the site's number: two votes win
    assert order(sort="weighted", desc="true") == ["Solide", "Mince", "Moyen", "Inconnu"]  # the weighted one: three hundred votes win
    assert order(sort="weighted") == ["Moyen", "Mince", "Solide", "Inconnu"]  # (worst first: the unrated still last)


def test_the_wishlist_is_filtered_by_stars_on_either_number(rated_wishes):
    web = client(rated_wishes)
    names = lambda **p: sorted(i["label"].split(" - ")[0] for i in web.get("/api/wishlist", params=p).json()["items"])  # noqa: E731
    assert names(rating="4.5", rating_on="rating") == ["Mince", "Solide"]  # the site's 5.0 from two votes
    assert names(rating="4.5", rating_on="weighted") == ["Solide"]  # pulled down: it is not 4.5 any more
    assert names(rating="3") == ["Mince", "Moyen", "Solide"]  # (every rated one, the unrated not)
    assert names(rating="4") == ["Mince", "Solide"] and names(rating="4", rating_on="rating") == ["Mince", "Solide"]
    assert names(rating="3.5", rating_on="rating") == ["Mince", "Solide"] and names(rating="3.5") == ["Mince", "Solide"]  # (the 3.2 is under, on both)
    assert names(rating="none") == ["Inconnu"]
    assert web.get("/api/wishlist", params={"rating": "9"}).status_code == 400
    assert web.get("/api/wishlist", params={"rating": "4", "rating_on": "x"}).status_code == 400


def test_a_rating_filter_includes_the_stars_it_names(rated_wishes):
    from bdnex.library import AlbumInfo, SeriesInfo

    with Library.for_settings(rated_wishes) as lib:
        info = AlbumInfo("bedetheque", "79", "Pile", series=SeriesInfo("bedetheque", "r9", "Pile"), volume=1, rating=4.0, extra={"rating_votes": 50},
                         url="https://www.bedetheque.com/BD-R-79.html")
        lib.set_attr("album", lib.add_album(info), "wanted", "2026-02-09")
    got = client(rated_wishes).get("/api/wishlist", params={"rating": "4", "rating_on": "rating"}).json()["items"]
    assert "Pile" in [i["label"].split(" - ")[0] for i in got]  # exactly 4.0: "4 and up" has it
