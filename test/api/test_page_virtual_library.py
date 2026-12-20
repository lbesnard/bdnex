"""The Library's virtual library (the files as they will be after a move), and what every table of the page does when it scrolls, used in a browser."""

import os
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from api.page import demo, show  # noqa: E402,F401
from browser import browse  # noqa: E402,F401

from bdnex.api import browse_api  # noqa: E402
from bdnex.library import AlbumInfo, Library, SeriesInfo, browse as planning  # noqa: E402


@pytest.fixture
def waiting(demo, make_cbz):  # noqa: F811
    """The demo library plus a volume of a new series that waits in an inbox, and a file with no album."""
    inbox = Path(demo.collection_path) / "inbox"
    inbox.mkdir()
    with Library.for_settings(demo) as lib:
        album = lib.add_album(AlbumInfo("bedetheque", "99901", "Adios Carlotta", series=SeriesInfo("bedetheque", "99900", "Charlotte"), volume=3, language="fr"))
        first = str(inbox / "charlotte 03 scan.cbz")
        os.rename(make_cbz("c3.cbz"), first)
        lib.add_file(first, album)
        stray = str(inbox / "no idea what this is.cbz")
        os.rename(make_cbz("stray.cbz", pages=4), stray)
        lib.add_file(stray, None)
    return demo


def switch(page, which):
    page.run(f"[...document.querySelectorAll('.lib-mode button')].find(b => b.textContent === {which + ' library'!r}).click();")


def test_the_same_table_with_the_new_paths_and_nothing_is_changed(show, waiting):  # noqa: F811
    before = sorted(str(p) for p in Path(waiting.collection_path).rglob("*"))
    page = show("#/library")
    page.wait("document.querySelector('.lib-mode button') && document.querySelector('.lib-table tbody tr')")
    assert page.run("return !!document.querySelector('.lib-table th[data-col=dest]') && !document.querySelector('.lib-table .vpath');")
    switch(page, "Virtual")
    page.wait("document.querySelector('.lib-table td.vpath') && document.body.textContent.includes('A preview: nothing is changed')", 30)
    assert page.run("return !document.querySelector('.lib-table th[data-col=dest]') && !!document.querySelector('.lib-table th[data-col=album]') && location.hash.includes('show=virtual');")
    row = "[...document.querySelectorAll('.lib-table tbody tr')].find(tr => tr.querySelector('.vpath').title.includes('charlotte 03 scan'))"
    said = page.run(f"return {row}.querySelector('.vpath').textContent;")
    assert "Series/Charlotte/" in said and "scan" not in said
    last = page.run("return [...document.querySelectorAll('.lib-table tbody tr')].pop().querySelector('.vpath').textContent;")
    assert "no idea what this is.cbz" in last and "can not be placed" in last and "no album yet" in last
    page.run(f"{row}.querySelector('.vpath').click();")  # a file opens its card, as in the physical library
    page.wait("document.querySelector('.lib-card') && document.querySelector('.lib-card').textContent.includes('charlotte 03 scan.cbz')")
    switch(page, "Physical")
    page.wait("document.querySelector('.lib-table') && !document.querySelector('.lib-table .vpath') && !location.hash.includes('show=')")
    assert sorted(str(p) for p in Path(waiting.collection_path).rglob("*")) == before
    assert page.errors == []


def test_a_search_narrows_the_virtual_library_too(show, waiting):  # noqa: F811
    page = show("#/library?show=virtual&q=" + "series:charlotte")
    page.wait("document.querySelectorAll('.lib-table tbody tr').length === 1 && document.querySelector('.lib-table td.vpath')", 30)


def test_the_order_is_that_of_the_new_paths():
    planned, paths = {1: "B/z.cbz", 2: "a/y.cbz", 3: "C/x.cbz"}, {1: "1", 2: "2", 3: "3", 4: "n/late", 5: "n/Early"}
    seen = []
    real, planning._page_of = planning._page_of, lambda lib, ids, *a: seen.append(ids)
    try:
        planning.virtual_rows(None, [1, 2, 3, 4, 5], planned, paths, 10)
        planning.virtual_rows(None, [1, 2, 3, 4, 5], planned, paths, 10, desc=True)
    finally:
        planning._page_of = real
    assert seen == [[2, 1, 3, 5, 4], [3, 1, 2, 5, 4]]  # what can not be placed stays last, whichever way


def test_the_header_stays_in_view_and_shift_wheel_scrolls_sideways(show, waiting):  # noqa: F811
    page = show("#/library")
    page.wait("document.querySelector('.lib-table tbody tr')")
    page.run("""const body = document.querySelector('.lib-table tbody'), tr = body.querySelector('tr');
        for (let i = 0; i < 150; i++) body.append(tr.cloneNode(true));
        document.querySelector('.lib-table').style.minWidth = '3000px';
        window.scrollTo(0, document.querySelector('.lib-table').getBoundingClientRect().top + scrollY + 1500);""")
    page.wait("""(() => { const head = document.querySelector('.lib-table thead'), bar = document.querySelector('.lib-bar').getBoundingClientRect();
        const top = head.querySelectorAll('th')[2].getBoundingClientRect().top;
        return head.classList.contains('head-follows') && bar.bottom > 0 && Math.abs(top - bar.bottom) < 4; })()""")
    wheel = "const box = document.querySelector('.lib-table').parentElement; box.querySelector('tbody td').dispatchEvent(new WheelEvent('wheel', {bubbles: true, cancelable: true, deltaY: 300, shiftKey: %s})); return box.scrollLeft;"
    assert page.run(wheel % "false") == 0
    assert page.run(wheel % "true") == 300
    page.run("window.scrollTo(0, 0);")
    page.wait("!document.querySelector('.lib-table thead').classList.contains('head-follows')")
    assert page.errors == []


def test_the_plan_is_worked_out_once_and_again_only_when_something_changed(waiting, monkeypatch):
    calls = []
    real = planning.plan
    monkeypatch.setattr(planning, "plan", lambda *a, **k: calls.append(1) or real(*a, **k))
    monkeypatch.setattr(browse_api.StampCache, "SETTLED", -(10 ** 18))
    cache = browse_api.PlanCache()
    with Library.for_settings(waiting, readonly=True) as lib:
        first = cache.fresh(lib, waiting)
        assert cache.fresh(lib, waiting) is first and calls == [1]
        waiting.paths.series = "Elsewhere/$series/$series $volume"  # another template: every destination may change
        assert cache.fresh(lib, waiting) is not first and calls == [1, 1]


def test_after_a_change_the_last_plan_is_given_at_once_and_a_new_one_is_worked_out_behind(waiting, monkeypatch):
    calls, threads = [], []
    real = planning.plan
    monkeypatch.setattr(planning, "plan", lambda *a, **k: calls.append(1) or real(*a, **k))
    monkeypatch.setattr(browse_api.StampCache, "SETTLED", -(10 ** 18))

    class Later:
        def __init__(self, target, args, **_):
            threads.append(lambda: target(*args))

        def start(self):
            pass

    now = [1000.0]
    cache = browse_api.PlanCache(clock=lambda: now[0])
    with Library.for_settings(waiting, readonly=True) as lib:
        first, current = cache.get(lib, waiting)
        assert current and calls == [1]
        stamp = browse_api.CheckCache.stamp_of(waiting)
        monkeypatch.setattr(browse_api.CheckCache, "stamp_of", staticmethod(lambda settings: (*stamp, (1, 1))))
        monkeypatch.setattr(browse_api.threading, "Thread", Later)
        assert cache.get(lib, waiting) == (first, False) and threads == []  # too soon after the last one
        now[0] += 60
        assert cache.get(lib, waiting) == (first, False) and calls == [1] and len(threads) == 1
        assert cache.get(lib, waiting) == (first, False) and len(threads) == 1  # one at a time
        threads.pop()()
        new, current = cache.get(lib, waiting)
        assert current and new is not first and calls == [1, 1]


def test_the_page_asks_again_until_the_new_plan_is_in(show, waiting, monkeypatch):  # noqa: F811
    import time

    real, asked = browse_api.PLAN.get, []

    def stale_at_first(lib, settings):
        value, _ = real(lib, settings)
        asked.append(time.monotonic())
        return value, asked[-1] - asked[0] > 3

    monkeypatch.setattr(browse_api.PLAN, "get", stale_at_first)
    page = show("#/library?show=virtual")
    page.wait("document.body.textContent.includes('Updating after a change')", 30)
    page.wait("!document.body.textContent.includes('Updating after a change') && document.body.textContent.includes('A preview: nothing is changed')", 30)
    assert len(asked) >= 3  # the first list, the question, and the list again, still with the new paths
    assert page.run("return !!document.querySelector('.lib-table td.vpath');")


def test_the_keeper_prepares_the_plan_and_leaves_a_busy_library_alone(waiting, monkeypatch):
    from bdnex.api.plan_keeper import BUSY, EVERY, FIRST_LOOK, PlanKeeper

    calls = []
    real = planning.plan
    monkeypatch.setattr(planning, "plan", lambda *a, **k: calls.append(1) or real(*a, **k))
    monkeypatch.setattr(browse_api.StampCache, "SETTLED", -(10 ** 18))
    monkeypatch.setattr(browse_api, "PLAN", browse_api.PlanCache())
    monkeypatch.setattr(browse_api, "CHECKS", browse_api.CheckCache())
    busy, waits = [True, False, False], []
    browse_api.PLAN.value = ({}, {})  # not the server's first moments: there is a plan already, out of date

    class Jobs:
        def busy(self):
            return busy.pop(0)

    def wait(delay):
        waits.append((delay, len(calls)))
        return not busy

    PlanKeeper(waiting, Jobs(), wait=wait).run()
    assert [delay for delay, _ in waits] == [FIRST_LOOK, BUSY, EVERY, EVERY]
    assert waits[1][1] == 0 and waits[2][1] >= 1  # nothing while the task ran, the plan after it
    assert waits[3][1] == waits[2][1]  # nothing changed since: not worked out again
    assert browse_api.CHECKS.known


def test_the_folders_are_those_of_the_virtual_library(show, waiting):  # noqa: F811
    folders = "[...document.querySelectorAll('.lib-tree .node button.name')].map(b => b.textContent)"
    page = show("#/library")
    page.wait(f"{folders}.includes('inbox') && document.querySelector('.lib-mode button')")
    switch(page, "Virtual")
    page.wait(f"!{folders}.includes('inbox') && {folders}.includes('Series')")  # where they will be, and not where they are
    page.run("[...document.querySelectorAll('.lib-tree .node')].find(n => n.querySelector('button.name').textContent === 'Series').querySelector('button.twist').click();")
    page.wait(f"{folders}.includes('Charlotte')")
    page.run("[...document.querySelectorAll('.lib-tree .node button.name')].find(b => b.textContent === 'Charlotte').click();")
    page.wait("document.querySelectorAll('.lib-table tbody tr').length === 1 && document.querySelector('.lib-table td.vpath')?.title.includes('charlotte 03 scan')", 30)
    page.run("document.querySelector('.lib-table thead input.tick-all').click();")
    page.wait("document.querySelectorAll('.lib-table tbody input[type=checkbox]:checked').length === 1")
    switch(page, "Physical")  # its own folders again, none of them chosen
    page.wait(f"{folders}.includes('inbox') && !location.hash.includes('folder=') && document.querySelectorAll('.lib-table tbody tr').length > 1")
    assert page.errors == []


def test_a_virtual_folder_is_what_will_land_in_it(waiting):
    from fastapi.testclient import TestClient

    from bdnex.api.app import create_app
    from bdnex.library.folders import GROUP_SEP

    web = TestClient(create_app(waiting), base_url="http://127.0.0.1")
    there = web.get("/api/browse/files", params={"virtual": True, "folder": "Series/Charlotte"}).json()
    assert [item["now"] for item in there["items"]] == ["inbox/charlotte 03 scan.cbz"]
    ids = web.get("/api/browse/ids", params={"virtual": True, "folder": "Series/Charlotte"}).json()
    assert ids == {"count": 1, "ids": [there["items"][0]["file_id"]], "truncated": False}
    assert web.get("/api/browse/ids", params={"folder": "Series/Charlotte"}).json()["count"] == 0  # nothing is there on the disk
    letter = web.get("/api/browse/ids", params={"virtual": True, "folder": f"Series{GROUP_SEP}C"}).json()
    assert there["items"][0]["file_id"] in letter["ids"]
    assert web.get("/api/browse/ids", params={"virtual": True, "folder": f"Series{GROUP_SEP}Q"}).json()["count"] == 0


def test_a_server_that_starts_during_a_task_still_prepares_the_plan_once(waiting, monkeypatch):
    from bdnex.api.plan_keeper import PlanKeeper

    calls = []
    real = planning.plan
    monkeypatch.setattr(planning, "plan", lambda *a, **k: calls.append(1) or real(*a, **k))
    monkeypatch.setattr(browse_api, "PLAN", browse_api.PlanCache())
    monkeypatch.setattr(browse_api, "CHECKS", browse_api.CheckCache())

    class Jobs:
        def busy(self):
            return True

    keeper = PlanKeeper(waiting, Jobs())
    assert keeper.look() is False and calls == [1]
    assert keeper.look() is False and calls == [1]


def two_in_a_collection(settings, make_cbz):
    settings.paths.series = "Series/$collection/$series/$series $volume"
    albums = []
    with Library.for_settings(settings) as lib:
        for number in (1, 2):
            album = lib.add_album(AlbumInfo("bedetheque", f"7770{number}", f"Tome {number}", series=SeriesInfo("bedetheque", "77700", "Deux"), volume=number, language="fr"))
            lib.edit_album(album, {"collection": "Avant"})
            path = str(Path(settings.collection_path) / "inbox" / f"deux {number}.cbz")
            os.rename(make_cbz(f"d{number}.cbz", pages=4 + number), path)
            lib.add_file(path, album)
            albums.append(album)
    return albums


def test_a_save_in_the_middle_of_working_out_the_plan_is_in_it_for_all_files_or_none(waiting, make_cbz, monkeypatch):
    from bdnex.organizer.organizer import Organizer

    albums = two_in_a_collection(waiting, make_cbz)
    real, saved = Organizer._destination, []

    def destination(self, path, fmt, album_id, *args, **kwargs):
        found = real(self, path, fmt, album_id, *args, **kwargs)
        if album_id == albums[0] and not saved:  # the first of the two is done: you press Save now
            saved.append(1)
            with Library.for_settings(waiting) as other, other.change():
                for album in albums:
                    other.edit_album(album, {"collection": "Apres"})
        return found

    monkeypatch.setattr(Organizer, "_destination", destination)
    with Library.for_settings(waiting, readonly=True) as lib:
        planned = browse_api.PlanCache().fresh(lib, waiting)[0]
    collections = {dest.split("/")[1] for dest in planned.values() if "/Deux/" in dest}
    assert saved and len(collections) == 1, collections


def test_an_edit_shows_in_the_listed_paths_before_the_plan_is_worked_out_again(waiting, make_cbz, monkeypatch):
    from fastapi.testclient import TestClient

    from bdnex.api.app import create_app

    albums = two_in_a_collection(waiting, make_cbz)
    cache = browse_api.PlanCache()
    cache.MIN_GAP = 10 ** 9  # no new plan of the whole library during this test
    monkeypatch.setattr(browse_api, "PLAN", cache)
    web = TestClient(create_app(waiting), base_url="http://127.0.0.1")

    def paths():
        data = web.get("/api/browse/files", params={"virtual": True, "q": "series:deux"}).json()
        return data["updating"], sorted(item["dest"] for item in data["items"])

    assert paths()[1] == ["Series/Avant/Deux/Deux 1.cbz", "Series/Avant/Deux/Deux 2.cbz"]
    cache.finished = cache.clock()
    with Library.for_settings(waiting) as lib, lib.change():
        for album in albums:
            lib.edit_album(album, {"collection": "Apres"})
    assert paths() == (True, ["Series/Apres/Deux/Deux 1.cbz", "Series/Apres/Deux/Deux 2.cbz"])
    assert {dest.split("/")[1] for dest in cache.value[0].values() if "/Deux/" in dest} == {"Avant"}  # ... and it was not the whole plan again


def test_a_file_that_is_not_where_the_virtual_library_shows_it_is_marked(show, waiting, make_cbz):  # noqa: F811
    two_in_a_collection(waiting, make_cbz)
    with Library.for_settings(waiting, readonly=True) as lib:
        planned = planning.plan(lib, waiting)
        ids = {Path(path).name: i for i, path in lib.conn.execute("SELECT id, path FROM files")}
    there = Path(waiting.collection_path) / planned[ids["deux 1.cbz"]]  # one is put where it belongs, the other in its folder under another name
    there.parent.mkdir(parents=True)
    with Library.for_settings(waiting) as lib:
        for name, to in (("deux 1.cbz", there), ("deux 2.cbz", there.parent / "scan 2.cbz")):
            old = str(Path(waiting.collection_path) / "inbox" / name)
            album = lib.get_file(old)["album_id"]
            os.rename(old, to)
            lib.remove_file(old)
            lib.add_file(str(to), album)
    page = show("#/library?show=virtual&q=series:deux")
    page.wait("document.querySelectorAll('.lib-table td.vpath').length === 2", 30)
    said = page.run("return [...document.querySelectorAll('.lib-table td.vpath')].map(td => td.querySelector('.move-mark')?.textContent || 'no mark');")
    assert said == ["no mark", "\u21e2 rename"]
    page.run("location.hash = '#/library?show=virtual&q=series:charlotte';")
    page.wait("document.querySelectorAll('.lib-table td.vpath').length === 1 && document.querySelector('.lib-table .move-mark')?.textContent === '\u21e2 move'", 30)
    assert page.errors == []


def test_the_folders_say_so_while_they_are_out_of_date_and_refresh_by_themselves(show, waiting, monkeypatch):  # noqa: F811
    import time

    real, asked = browse_api.PLAN.get, []

    def stale_at_first(lib, settings):
        value, _ = real(lib, settings)
        asked.append(time.monotonic())
        return value, asked[-1] - asked[0] > 5

    monkeypatch.setattr(browse_api.PLAN, "get", stale_at_first)
    page = show("#/library?show=virtual")
    page.wait("document.querySelector('.lib-tree.stale .lib-tree-updating')", 30)
    page.wait("document.querySelector('.lib-tree .node') && !document.querySelector('.lib-tree.stale') && !document.querySelector('.lib-tree-updating')", 40)
    assert page.run("return /^\\d+\\/\\d+ confirmed$/.test(document.querySelector('.lib-tree .node .count').textContent);")
    assert page.errors == []


def test_the_imports_page_has_the_folders_of_the_library(show, waiting):  # noqa: F811
    folders = "[...document.querySelectorAll('.lib-tree .node button.name')].map(b => b.textContent)"
    page = show("#/imports?scope=any+time")
    page.wait(f"{folders}.includes('inbox') && document.querySelector('.lib-mode button')", 30)
    switch(page, "Virtual")
    page.wait(f"!{folders}.includes('inbox') && {folders}.includes('Series')")
    page.run("[...document.querySelectorAll('.lib-tree .node button.name')].find(b => b.textContent === 'Series').click();")
    page.wait("location.hash.startsWith('#/imports') && location.hash.includes('folder=Series') && document.querySelector('.lib-table td.vpath')", 30)
    assert page.errors == []


def test_the_folders_of_a_window_of_time_are_those_of_its_files(waiting):
    from fastapi.testclient import TestClient

    from bdnex.api.app import create_app

    waiting.import_.unsorted = "inbox"  # the window "to check" is then the two files waiting in it
    web = TestClient(create_app(waiting), base_url="http://127.0.0.1")
    everything = web.get("/api/browse/tree").json()
    there = web.get("/api/browse/tree", params={"scope": "to check"}).json()
    assert there["total"] == 2 < everything["total"] and [child["name"] for child in there["children"]] == ["inbox"]
    after = web.get("/api/browse/tree", params={"scope": "to check", "virtual": True}).json()
    assert after["total"] == 1 and [child["name"] for child in after["children"]] == ["Series"]  # (the other has no album: it can not be placed)


def test_the_suggestions_of_the_imports_page_are_of_what_waits_in_the_inbox(waiting):
    from fastapi.testclient import TestClient

    from bdnex.api.app import create_app

    waiting.import_.unsorted = "inbox"
    web = TestClient(create_app(waiting), base_url="http://127.0.0.1")
    got = web.get("/api/suggest", params={"q": "charl", "scope": "to check"}).json()
    assert [x["label"] for x in got["series"]] == ["Charlotte"] and [x["label"] for x in got["files"]] == ["charlotte 03 scan.cbz"]
    assert [x["label"] for x in web.get("/api/suggest", params={"q": "no idea", "scope": "to check"}).json()["files"]] == ["no idea what this is.cbz"]  # (no album: found by its name)
    library = web.get("/api/suggest", params={"q": "charl"}).json()
    assert "files" not in library and [x["label"] for x in library["series"]] == ["Charlotte"]
    for q in ("blue", "tunic", "asterix"):  # the demo library's own series are not in the inbox
        assert web.get("/api/suggest", params={"q": q, "scope": "to check"}).json() == {"series": [], "albums": [], "people": [], "files": []}
    assert web.get("/api/suggest", params={"q": "charl", "scope": "nonsense"}).status_code == 400


def test_a_folder_to_check_is_marked_on_the_imports_page_too(waiting, monkeypatch):
    from fastapi.testclient import TestClient

    from bdnex.api.app import create_app

    waiting.import_.unsorted = "inbox"
    found = {"inbox": {"reason": "2 series names", "series": ["A", "B"], "dests": []}}
    monkeypatch.setattr(browse_api.CHECKS, "get", lambda settings, wait=False, refresh=True: (found, True))
    web = TestClient(create_app(waiting), base_url="http://127.0.0.1")
    there = web.get("/api/browse/tree", params={"scope": "to check"}).json()
    assert there["to_check"] == 1 and [(c["name"], c["check"]) for c in there["children"]] == [("inbox", "2 series names")]


@pytest.mark.parametrize(("since", "still_for", "due"), [
    (6, 6, True),      # one change, then quiet: at once, however long the last plan took
    (6, 1, False),     # still being written: the long wait holds
    (2, 6, False),     # never closer together than MIN_GAP
    (130, 1, True),    # written all the time: a new one anyway, once the long wait is over
])
def test_a_slow_plan_is_only_waited_for_while_the_library_is_being_written(since, still_for, due):
    import time

    cache = browse_api.PlanCache(clock=lambda: 1000.0)
    cache.took, cache.finished = 30.0, 1000.0 - since
    written = time.time_ns() - int(still_for * 1e9)
    assert cache.due(("library", (written - 10 ** 12, 1), (written, 1))) is due  # the newest of the file and its write-ahead log counts
