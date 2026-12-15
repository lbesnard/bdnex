"""Ticking files in the Library, with real clicks in a real browser."""

import os

import pytest

pytest.importorskip("fastapi")

from api.test_web_features import env  # noqa: E402,F401
from bdnex.api.app import create_app  # noqa: E402
from bdnex.library import Library  # noqa: E402
from browser import Page, browse  # noqa: E402,F401

SHIFT, CTRL = Page.SHIFT, Page.CTRL
# the tick boxes of the files (not the header's "tick all"), in each view
BOXES = {"details": ".lib-table tbody input[type=checkbox]", "small": ".lib-grid.small input.tk",
         "large": ".lib-grid.large input.tk", "compare": ".lib-grid.compare input.tk"}


@pytest.fixture
def six(env, make_cbz):
    settings, book, album = env
    with Library.for_settings(settings) as lib:
        for n in range(2, 7):
            lib.add_file(make_cbz(f"two{n}.cbz", pages=2, directory=os.path.dirname(book)), album)
    return settings


def library(browse, settings, view):
    page = browse(create_app(settings, allow_changes=True))
    page.open(page.url + "/")
    page.wait("document.readyState === 'complete'")
    page.run(f"localStorage.setItem('bdnex.libview', {view!r}); location.hash = '#/library';")
    page.wait(f"document.querySelectorAll({BOXES[view]!r}).length === 6")
    return page


def ticked(page, view):
    return page.run(f"return [...document.querySelectorAll({BOXES[view]!r})].map(b => b.checked ? 1 : 0).join('');")


@pytest.mark.parametrize("view", list(BOXES))
def test_shift_click_on_a_box_ticks_the_whole_range_the_clicked_box_included(browse, six, view):
    page = library(browse, six, view)
    boxes = BOXES[view]
    page.click(boxes, 1)
    page.click(boxes, 4, SHIFT)
    assert ticked(page, view) == "011110"
    page.click(boxes, 2, SHIFT)  # back over part of the range: unticks it, the clicked one too
    assert ticked(page, view) == "010000"
    assert page.errors == []


@pytest.mark.parametrize("view", list(BOXES))
def test_ctrl_click_on_a_box_ticks_it_once(browse, six, view):
    page = library(browse, six, view)
    page.click(BOXES[view], 3, CTRL)
    assert ticked(page, view) == "000100"
    page.click(BOXES[view], 3, CTRL)
    assert ticked(page, view) == "000000"
    assert page.errors == []


def test_the_ticks_stay_after_the_ticked_files_are_edited(browse, six):
    from api.test_page_forms import DIALOG, FIELD

    page = library(browse, six, "details")
    for n in (1, 2, 3):
        page.click(BOXES["details"], n)
    assert ticked(page, "details") == "011100"
    page.run("[...document.querySelectorAll('button')].find(b => b.textContent.trim() === 'Edit the 3 ticked…').click();")
    page.wait(f"{DIALOG} && {FIELD}('Publisher')")
    publisher = f"{FIELD}('Publisher')"
    page.run(f"{publisher}.value = 'Dargaud'; {publisher}.dispatchEvent(new Event('input', {{ bubbles: true }}));")
    page.run("[...document.querySelectorAll('#dialog button')].find(b => b.textContent.trim() === 'Save').click();")
    page.wait("!document.querySelector('#dialog[open]')")
    page.wait(f"document.querySelectorAll({BOXES['details']!r}).length === 6")
    assert ticked(page, "details") == "011100"  # the same three files, still ticked: an edit does not untick them
    assert "3 ticked" in page.run("return document.body.textContent;")
    assert page.errors == []
