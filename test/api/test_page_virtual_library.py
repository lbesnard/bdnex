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
    real, asked = browse_api.PLAN.get, []

    def stale_once(lib, settings):
        value, _ = real(lib, settings)
        asked.append(1)
        return value, len(asked) > 1

    monkeypatch.setattr(browse_api.PLAN, "get", stale_once)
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
