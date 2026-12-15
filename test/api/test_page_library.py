"""The Library: the folder tree, the find box, a file's card, the reader, the filters and the toolbar."""

import pytest

pytest.importorskip("fastapi")

from api.page import demo, show  # noqa: E402,F401
from browser import Page, browse  # noqa: E402,F401

ROWS = "document.querySelectorAll('.lib-table tbody tr')"
ON = "[...document.querySelectorAll('.lib-tree .node.on .name')].map(n => n.textContent)"
CARD = "document.querySelector('.lib-detail .lib-card')"
NAMES = "[...document.querySelectorAll('.lib-tree .node .name')].map(n => n.textContent)"


@pytest.fixture
def library(show):  # noqa: F811
    def open_(where="#/library", **kw):
        page = show(where, **kw)
        page.wait(f"{ROWS}.length")
        return page

    return open_


def key(page, name):
    page.run(f"document.activeElement.blur(); document.dispatchEvent(new KeyboardEvent('keydown', {{ key: '{name}', bubbles: true, cancelable: true }}));")


def node(page, text):
    """The place of a folder's name in the tree."""
    return page.run(f"return {NAMES}.indexOf('{text}');")


def open_folder(page, text):
    page.click(".lib-tree .node button.twist", page.run(
        f"return [...document.querySelectorAll('.lib-tree .node button.twist')].findIndex(b => b.parentNode.querySelector('.name').textContent === '{text}');"))


def test_a_tap_on_a_folder_shows_only_it_ctrl_click_adds_more_and_back_takes_it_off(library):
    page = library()
    every = page.run(f"return {ROWS}.length;")
    page.click(".lib-tree .node .name", node(page, "OneShot"))
    page.wait(f"{ROWS}.length === 3")
    assert page.run(f"return {ON};") == ["OneShot"]
    page.click(".lib-tree .node .name", node(page, "Series"), Page.CTRL)
    page.wait(f"{ROWS}.length === {every}")
    assert page.run(f"return {ON};") == ["OneShot", "Series"]
    page.click(".lib-tree .node .name", node(page, "OneShot"))  # a plain tap: only this one again
    page.wait(f"{ROWS}.length === 3")
    page.run("history.back();")  # each choice is a step
    page.wait(f"{ROWS}.length === {every}")
    page.run("history.back();")
    page.wait(f"{ROWS}.length === 3")
    assert page.errors == []


def test_the_tree_opens_counts_and_explains_itself(library):
    page = library()
    assert page.run("return document.querySelector('.lib-tree .node .count').title;").endswith("are confirmed (you kept their match, or linked them)")
    open_folder(page, "Series")
    page.wait(f"{NAMES}.includes('Nains') || {NAMES}.some(n => n.length === 1)")
    page.click(".legend-btn")
    page.wait("document.querySelector('#dialog[open] .legend-row')")
    assert "What the folder tree says" in page.run("return document.querySelector('#dialog').textContent;")


def test_the_find_box_keeps_only_the_folders_with_a_match_and_its_cross_brings_them_back(library):
    page = library()
    page.run("const box = document.querySelector('.lib-find'); box.value = 'nain t3'; box.dispatchEvent(new Event('input'));")
    page.wait("!document.querySelector('.find-clear').hidden && document.querySelector('.lib-found').textContent.includes('Nains')")
    page.wait(f"!{NAMES}.includes('OneShot')")
    page.click(".find-clear")
    page.wait(f"{NAMES}.includes('OneShot') && document.querySelector('.lib-find').value === ''")
    page.run("const box = document.querySelector('.lib-find'); box.value = 'zzzzqqq'; box.dispatchEvent(new Event('input'));")
    page.wait("document.querySelector('.lib-tree').textContent.includes('No folder has a file like that.')")
    assert page.errors == []


def test_a_files_card_is_one_step_whichever_file_you_look_at_and_the_keys_move_through_it(library):
    page = library()
    cell = ".lib-table tbody tr td:nth-child(3)"
    title = "document.querySelector('.lib-detail .sheet-bar').textContent"
    page.click(cell, 0)
    page.wait(CARD)
    first = page.run(f"return {title};")
    key(page, "ArrowRight")
    page.wait(f"{title} !== {first!r}")
    key(page, "ArrowLeft")
    page.wait(f"{title} === {first!r}")
    page.run("history.back();")  # two files looked at, one Back closes the card
    page.wait(f"!{CARD}")
    assert page.run("return location.hash;").startswith("#/library")
    page.click(cell, 1)
    page.wait(CARD)
    key(page, "Escape")
    page.wait(f"!{CARD}")
    assert page.errors == []


def test_on_a_big_screen_the_card_is_a_drawer_fixed_to_the_window_with_its_cross(library):
    page = library()
    page.click(".lib-table tbody tr td:nth-child(3)", 0)
    page.wait(CARD)
    assert page.run("return getComputedStyle(document.querySelector('.lib-detail')).position;") == "fixed"
    page.click(".lib-detail .sheet-close")
    page.wait(f"!{CARD}")


def test_a_file_can_be_read_from_its_card_and_from_its_cover_in_the_icons_view(library):
    page = library()
    page.click(".lib-table tbody tr td:nth-child(3)", 0)
    page.wait(CARD)
    page.click(".lib-detail .read-over")
    at = "document.querySelector('#dialog.reader input[type=range]').value"
    page.wait(f"document.querySelector('#dialog.reader[open] img') && {at} === '1'")
    key_in_reader = "document.querySelector('#reader-box').dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));"
    page.run(key_in_reader)
    page.wait(f"{at} === '2'")
    page.run("document.querySelector('#dialog').close();")
    page.click(".lib-detail .sheet-close")  # (the card's drawer covers the right of the toolbar)
    page.wait(f"!{CARD}")
    page.click(".viewmode button", 1)  # small icons
    page.wait("document.querySelector('.lib-grid.small .read-over')")
    page.run("document.querySelector('.lib-grid.small .read-over').click();")
    page.wait("document.querySelector('#dialog.reader[open]')")
    assert page.errors == []


def test_a_colour_filter_is_named_above_the_list_in_its_colour_and_unselect_all_lets_it_go(library):
    page = library("#/library?facet=Colour%3Acyan")
    chip = "document.querySelector('.lib-chips .chip.lv-cyan')"
    page.wait(chip)
    assert "Colour: cyan" in page.run(f"return {chip}.textContent;")
    unselect = "[...document.querySelectorAll('.lib-chips button')].find(b => b.textContent === 'Unselect all')"
    assert "no file is touched or deleted" in page.run(f"return {unselect}.title;")
    page.run(f"{unselect}.click();")
    page.wait(f"!{chip}")


def test_a_toolbar_that_does_not_fit_puts_the_rest_under_more_with_the_actions_inside(library):
    page = library(phone=True)
    page.wait("document.querySelector('.lib-bar .more-menu')")
    assert page.run("return document.querySelector('.lib-bar').getBoundingClientRect().right <= innerWidth + 1;")
    page.click(".lib-bar .more-menu > summary")
    inside = "(r => r.left >= 0 && r.right <= innerWidth)(document.querySelector('.lib-bar .more-menu > .menu').getBoundingClientRect())"
    page.wait(f"document.querySelector('.lib-bar .more-menu[open] .actions > summary') && {inside}")  # the whole menu on the screen
    page.click(".lib-bar .more-menu .actions > summary")
    page.wait("document.querySelector('.lib-bar .more-menu .actions[open] .menu button')")
    page.run("document.getElementById('view').click();")  # a click elsewhere closes it
    page.wait("!document.querySelector('.lib-bar .more-menu[open]')")


def test_the_toolbar_stays_on_top_of_a_long_list_and_only_then_has_its_band(library):
    page = library()
    bar = "document.querySelector('.lib-bar')"
    shadow = f"getComputedStyle({bar}).boxShadow"
    page.wait(f"{shadow} === 'none'")
    for y in range(40, 700, 40):  # little by little: the way it was missed once
        page.run(f"scrollTo(0, {y});")
        page.run("await new Promise(done => requestAnimationFrame(() => setTimeout(done, 20)));")
    page.wait(f"{bar}.classList.contains('stuck')")
    assert page.run(f"return {bar}.getBoundingClientRect().top;") < 60 and page.run(f"return {shadow};") != "none"


def test_the_address_of_a_selection_opens_it_and_an_empty_one_says_so(library, show):
    page = show("#/library?q=nothing-is-called-this")
    page.wait("document.querySelector('#view').textContent.includes('No file for this selection.')")


def test_on_a_phone_the_table_says_the_album_and_where_the_file_would_go_under_its_name(library):
    page = library(phone=True)
    assert page.run("return getComputedStyle(document.querySelector('.lib-table .sub')).display;") != "none"
    page.wait("document.querySelector('.lib-table .sub.dest-line') && document.querySelector('.lib-table .sub.dest-line').textContent.startsWith('→ ')")


def test_a_cover_has_a_read_button_that_a_touch_screen_always_shows(library):
    page = library()
    page.click(".viewmode button", 2)  # large icons
    page.wait("document.querySelector('.lib-grid.large .read-over')")
    shown = "getComputedStyle(document.querySelector('.lib-grid.large .read-over')).opacity"
    assert float(page.run(f"return {shown};")) == 0  # (it comes with the pointer)
    page._send("Emulation.setTouchEmulationEnabled", enabled=True, maxTouchPoints=5)
    assert page.run("return matchMedia('(hover: none)').matches;")
    page.wait(f"Number({shown}) > 0")
