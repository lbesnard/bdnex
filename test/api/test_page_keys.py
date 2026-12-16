"""The Library's keyboard shortcuts, pressed in a real browser: each key does what its button does, and none runs a change by itself."""

import json
import os

import pytest

pytest.importorskip("fastapi")

from api.test_web_features import env  # noqa: E402,F401
from bdnex.api.app import create_app  # noqa: E402
from bdnex.library import Library  # noqa: E402
from browser import browse  # noqa: E402,F401

BOXES = ".lib-table tbody input[type=checkbox]"


@pytest.fixture
def six(env, make_cbz):
    settings, book, album = env
    with Library.for_settings(settings) as lib:
        for n in range(2, 7):
            lib.add_file(make_cbz(f"two{n}.cbz", pages=2, directory=os.path.dirname(book)), album)
    return settings


def library(browse, settings, changes=True):
    page = browse(create_app(settings, allow_changes=changes))
    page.open(page.url + "/")
    page.wait("document.readyState === 'complete'")
    page.run("localStorage.setItem('bdnex.libview', 'details'); location.hash = '#/library';")
    page.wait(f"document.querySelectorAll({BOXES!r}).length === 6")
    # every request the page sends from now on, to say what a key asked for
    page.run("window.__calls = []; const f = window.fetch; window.fetch = (url, opts) => { window.__calls.push([String(url), (opts && opts.method) || 'GET', (opts && opts.body) || '']); return f(url, opts); };")
    return page


def press(page, key, **extra):
    page.run(f"document.dispatchEvent(new KeyboardEvent('keydown', {{ key: {key!r}, bubbles: true, cancelable: true, ...{json.dumps(extra)} }}));")


def ticks(page):
    return page.run(f"return [...document.querySelectorAll({BOXES!r})].map(b => b.checked ? 1 : 0).join('');")


def posts(page):
    return page.run("return window.__calls.filter(c => c[1] !== 'GET').map(c => [new URL(c[0], location.href).pathname, c[2]]);")


def test_j_k_and_space_move_through_the_list_and_tick(browse, six):
    page = library(browse, six)
    press(page, "j")  # nothing is open: the first file opens
    page.wait("document.querySelector('.sheet-bar')")
    press(page, " ")
    assert ticks(page) == "100000"
    press(page, "j")
    press(page, " ")
    page.wait(f"[...document.querySelectorAll({BOXES!r})].filter(b => b.checked).length === 2")
    assert ticks(page).count("1") == 2
    press(page, "n")
    assert ticks(page) == "000000"
    press(page, "a")
    page.wait(f"[...document.querySelectorAll({BOXES!r})].every(b => b.checked)")
    assert ticks(page) == "111111"


def test_c_confirms_the_ticked_files_and_f_puts_the_heart_on_them(browse, six):
    page = library(browse, six)
    page.click(BOXES, 0)
    page.click(BOXES, 2)
    press(page, "c")
    page.wait("window.__calls.some(c => c[0].includes('/api/browse/decide'))")
    (call,) = [c for c in posts(page) if c[0] == "/api/browse/decide"]
    body = json.loads(call[1])
    assert body["action"] == "keep" and len(body["file_ids"]) == 2
    page.wait(f"![...document.querySelectorAll({BOXES!r})].some(b => b.checked)")  # (they are unticked when the server has answered)
    page.click(BOXES, 1)
    press(page, "f")
    page.wait("window.__calls.some(c => c[0].includes('/api/favorites'))")
    (heart,) = [c for c in posts(page) if c[0] == "/api/favorites"]
    assert json.loads(heart[1])["favorite"] is True and len(json.loads(heart[1])["file_ids"]) == 1
    assert page.errors == []


@pytest.mark.parametrize("key, text", [("w", "Write the tags"), ("v", "Convert"), ("m", "Write, convert and move")])
def test_w_v_m_open_the_preview_window_and_run_nothing(browse, six, key, text):
    page = library(browse, six)
    press(page, key)
    page.wait("document.querySelector('dialog[open]') === null")  # (nothing ticked, nothing open: it says so and stays out of the way)
    assert not any("/api/jobs" in c[0] for c in page.run("return window.__calls;"))
    page.click(BOXES, 0)
    press(page, key)
    page.wait("document.querySelector('dialog[open]')")
    assert text in page.run("return document.querySelector('dialog[open]').textContent;")
    assert page.run("return [...document.querySelectorAll('dialog[open] button')].some(b => b.textContent === 'Preview');")
    assert posts(page) == []  # (a window to look at: the preview is a click away, a real run two)


def test_a_key_is_not_taken_while_typing_or_with_a_window_open_and_a_read_only_page_changes_nothing(browse, six):
    page = library(browse, six)
    page.click(BOXES, 0)
    page.run("const box = document.querySelector('input[type=search], input[type=text]'); box.focus();")
    press(page, "w")
    assert page.run("return document.querySelector('dialog[open]') === null;")  # (typing a w into the search)
    page.run("document.activeElement.blur();")
    press(page, "?")
    page.wait("document.querySelector('dialog[open]')")
    assert "Keyboard shortcuts" in page.run("return document.querySelector('dialog[open]').textContent;")
    press(page, "m")
    assert "Keyboard shortcuts" in page.run("return document.querySelector('dialog[open]').textContent;")  # (still the list: a window has its own keys)
    page.run("document.querySelector('dialog[open]').close();")
    readonly = library(browse, six, changes=False)
    readonly.click(BOXES, 0)
    press(readonly, "m")
    readonly.run("return 1;")
    assert readonly.run("return document.querySelector('dialog[open]') === null;")
    press(readonly, "c")
    assert posts(readonly) == []


def test_delete_and_u_ask_before_anything_is_done(browse, six):
    page = library(browse, six)
    page.click(BOXES, 0)
    press(page, "Delete")
    page.wait("document.querySelector('dialog[open]')")
    assert posts(page) == []  # (the question is up, nothing moved to the trash yet)
