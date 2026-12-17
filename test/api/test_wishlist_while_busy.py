"""Adding to the wishlist while something else is going on: a task that runs, or anything that holds the library file. The add waits its turn and says so."""

import sqlite3
import threading
import time

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from api.page import demo, listed, show  # noqa: E402,F401
from api.test_web_more import HEADERS, client, env  # noqa: E402,F401
from browser import browse  # noqa: E402,F401
from bdnex.api import bdgest_api, jobs, link_api  # noqa: E402
from api.test_web_bdgest import MONTH_URL, NAINS, page as fixture_page  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_list():
    link_api._index.update(key=None, list=None)


@pytest.fixture
def read_after(monkeypatch):
    """The two tasks that read the pages and the covers of new wishes, replaced by ones that only note that they ran."""
    ran = []
    for name, lane in (("wish-fetch", "site"), ("wish-covers", "covers")):
        monkeypatch.setitem(jobs.SPECS, name, jobs.Spec(name, True, lambda options, settings, name=name: (lambda out: ran.append(name) or 0, []), preview=False, lane=lane))
    return ran


def wait_for(check, seconds=20):
    end = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < end, "it never happened"
        time.sleep(0.05)


def wished(web):
    return [item["url"] for item in web.get("/api/wishlist").json()["items"]]


def test_a_wish_that_waited_behind_a_task_has_its_pages_read_like_any_other(env, read_after, monkeypatch):
    settings, _, _ = env
    release = threading.Event()
    monkeypatch.setitem(jobs.SPECS, "slow", jobs.Spec("slow", False, lambda options, settings: (lambda out: release.wait(10) and 0, [])))
    web = client(settings, allow_changes=True)
    web.post("/api/jobs", json={"command": "slow"}, headers=HEADERS)
    got = web.post("/api/wishlist", json={"albums": [NAINS]}, headers=HEADERS).json()
    assert got["queued"] and wished(web) == []
    release.set()
    wait_for(lambda: wished(web) == [NAINS])
    wait_for(lambda: sorted(read_after) == ["wish-covers", "wish-fetch"])


def test_a_wish_while_the_library_file_is_held_waits_in_the_queue_instead_of_failing(env, read_after):
    settings, _, _ = env
    web = client(settings, allow_changes=True)
    holder = sqlite3.connect(settings.library_path, check_same_thread=False)
    holder.execute("BEGIN IMMEDIATE")  # something is writing, and takes its time
    letting_go = threading.Timer(45, holder.rollback)  # (so that code which just waits for the lock ends too)
    letting_go.start()
    try:
        began = time.monotonic()
        got = web.post("/api/wishlist", json={"albums": [NAINS]}, headers=HEADERS)
        assert got.status_code == 200 and got.json().get("queued"), got.text
        assert time.monotonic() - began < 10  # answered at once, not after the lock
    finally:
        letting_go.cancel()
        holder.rollback()
        holder.close()
    wait_for(lambda: wished(web) == [NAINS])


def test_the_add_button_of_a_top_5_says_that_it_waits(listed, show, read_after, monkeypatch):  # noqa: F811
    release = threading.Event()
    monkeypatch.setitem(jobs.SPECS, "slow", jobs.Spec("A slow task", False, lambda options, settings: (lambda out: release.wait(60) and 0, [])))
    monkeypatch.setattr(bdgest_api, "make_fetch", lambda settings: lambda url: fixture_page("bdgest_top_2026_09.html"))
    monkeypatch.setattr(bdgest_api.bdgest, "recognise", lambda url: {"url": MONTH_URL, "kind": "month"})
    page = show("#/wishlist")
    button = "[...document.querySelectorAll('#dialog button, #view button')].find(b => b.textContent.trim().startsWith(%r))"
    page.wait(button % "Add from BDGest tops")
    page.run(f"{button % 'Add from BDGest tops'}.click();")
    page.wait(button % "Look at it")
    page.run(f"{button % 'Look at it'}.click();")
    page.wait(f"document.querySelector('#dialog .tops-bar button.primary:not([disabled])')", 30)
    page.run("await api('/api/jobs', { method: 'POST', body: { command: 'slow' } });")
    try:
        page.run("document.querySelector('#dialog .tops-bar button.primary').click();")
        page.wait("document.querySelector('#toast') && !document.querySelector('#toast').hidden && document.querySelector('#toast').textContent.includes('waits its turn')")
    finally:
        release.set()
    page.wait("api('/api/wishlist').then(w => w.total > 0)", 30)


def test_more_albums_than_one_request_takes_are_sent_in_requests_the_server_accepts(show):  # noqa: F811
    """170 albums of a year, each with its origin: the albums went a hundred at a time, but every request carried the 170 origins and was refused."""
    from bdnex.api.wish_api import Wish

    page = show("#/wishlist")
    button = "[...document.querySelectorAll('#dialog button, #view button')].find(b => b.textContent.trim().startsWith(%r))"
    page.wait(button % "Add from BDGest tops")
    page.run("""window.sent = []; const real = window.api;
        window.api = async (path, options = {}) => {
            if (path === '/api/bdgest/preview') return { title: 'A year', lists: [{ id: 'all', label: 'All', items: Array.from({ length: 170 }, (_, n) =>
                ({ album_id: String(n), url: `https://www.bedetheque.com/BD-X-${n + 1}.html`, label: 'Album ' + n, state: 'new', origin: 'Manga' })) }] };
            if (path === '/api/wishlist' && options.method === 'POST') { window.sent.push(options.body); return { added: [], messages: [], job: null }; }
            return real(path, options);
        };""")
    page.run(f"{button % 'Add from BDGest tops'}.click();")
    page.wait(button % "Look at it")
    page.run(f"{button % 'Look at it'}.click();")
    page.wait(button % "Add 170 to the wishlist")
    page.run(f"{button % 'Add 170 to the wishlist'}.click();")
    page.wait("!document.querySelector('#dialog').open")
    sent = page.run("return window.sent;")
    assert [len(Wish.model_validate(body).albums) for body in sent] == [100, 70]
    assert all(set(body["origins"]) == set(body["albums"]) for body in sent)


def test_a_request_the_server_refuses_is_said_in_words(show):  # noqa: F811
    page = show("#/wishlist")
    said = page.run("""try { await api('/api/wishlist', { method: 'POST', body: { albums: 'not a list' } }); return 'accepted'; } catch (e) { return e.message; }""")
    assert "albums" in said and "[object" not in said
