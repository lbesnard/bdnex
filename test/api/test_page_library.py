"""The Library: the folder tree, the find box, a file's card, the reader, the filters and the toolbar."""

import pytest

pytest.importorskip("fastapi")

from api.page import crowded, demo, mixed, show  # noqa: E402,F401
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


CHECK = "document.querySelector('.lib-check-toggle')"


def test_a_folder_of_two_series_is_marked_to_check_with_its_reason_and_can_be_said_fine(mixed, show, monkeypatch):
    from bdnex.api.browse_api import CheckCache

    once = CheckCache.get  # (the server works the folders out in the background, a few seconds apart: here at once, as its own tests do)
    monkeypatch.setattr(CheckCache, "get", lambda self, settings, wait=False, refresh=True: once(self, settings, True, refresh))
    page = show("#/library")
    page.wait(f"{CHECK} && {CHECK}.textContent.includes('(1)') && !{CHECK}.textContent.includes('working out')")
    mark = "[...document.querySelectorAll('.lib-tree .node')].find(n => n.querySelector('.name').textContent === 'Mixed').querySelector('.chk')"
    assert page.run(f"return {mark}.getAttribute('aria-label').startsWith('to check: ');")
    page.click(".lib-check-toggle input")  # only the folders to check
    page.wait("[...document.querySelectorAll('.lib-tree .node .name')].map(n => n.textContent).join() === 'Mixed'")
    page.click(".lib-tree .node .name")
    page.wait("document.querySelector('.lib-checknote') && !document.querySelector('.lib-checknote').hidden")
    note = "document.querySelector('.lib-checknote').textContent"
    assert page.run(f"return {note}.includes('To check by hand:') && {note}.includes('Series:');")
    page.run("[...document.querySelectorAll('.lib-checknote button')].find(b => b.textContent === 'Edit the files of this folder…').scrollIntoView({block:'center'});")
    page.click(".lib-checknote button", 1)  # it is fine as it is
    page.wait(f"{note}.includes('You said this folder is fine') && {CHECK}.textContent.includes('(0)')")
    page.click(".lib-check-toggle input")  # (a folder said to be fine is no longer one "to check": the filter lets it go)
    page.wait(f"{mark} !== undefined")
    assert page.run(f"return {mark}.classList.contains('fine');")


def test_confirming_a_match_is_counted_in_the_tree_and_a_redraw_does_not_bring_the_old_count_back(library):
    page = library()
    counts = "return [...document.querySelectorAll('.lib-tree .node')].map(n => n.querySelector('.name').textContent + ' ' + n.querySelector('.count').textContent);"
    before = page.run(counts)
    page.click(".lib-table tbody tr", 0)
    page.wait("document.querySelector('.lib-detail .lib-card')")
    page.run("[...document.querySelectorAll('.lib-detail button')].find(b => b.textContent.trim() === 'Confirm the match').click();")
    page.wait("[...document.querySelectorAll('.lib-tree .node .count:not(.bad)')].some(c => !c.textContent.startsWith('0/'))")
    after = page.run(counts)
    assert after != before
    open_folder(page, "Series")  # a redraw of the tree: it keeps what was read, never the colours it had when the page opened
    page.wait("document.querySelectorAll('.lib-tree .node').length > 3")
    assert [c for c in page.run(counts) if c in after] == after


def test_a_letter_group_of_a_crowded_folder_can_be_chosen_by_its_name_and_opened_by_its_triangle(crowded, show):
    page = show("#/library")
    page.wait(f"{ROWS}.length")
    open_folder(page, "Many")
    page.wait("[...document.querySelectorAll('.lib-tree .node .name')].some(n => n.textContent === 'A')")
    groups = page.run(f"return {NAMES}.filter(n => n.length === 1);")
    assert groups[:3] == ["A", "B", "C"] and len(groups) == 9
    page.click(".lib-tree .node .name", node(page, "A"))  # the name chooses the group: its 10 folders' files
    page.wait("document.querySelectorAll('.lib-table tbody tr').length === 10")
    assert page.run(f"return {ON};") == ["A"]
    page.click(".lib-tree .node button.twist", page.run(
        "return [...document.querySelectorAll('.lib-tree .node button.twist')].findIndex(b => b.parentNode.querySelector('.name').textContent === 'A');"))  # the triangle opens it
    page.wait(f"{NAMES}.includes('Adir00')")
    assert page.run(f"return {ON};") == ["A"] and page.run(f"return {ROWS}.length;") == 10


def test_a_long_list_fills_itself_as_the_end_comes_near_and_never_adds_a_row_twice(crowded, show):
    page = show("#/library")
    page.wait(f"{ROWS}.length === 100")  # (a hundred at a time)
    assert page.run("return !!document.querySelector('.lib-main .more button');")  # the button stays as the fallback
    page.run("document.querySelector('.lib-main .more').scrollIntoView();")
    page.wait(f"{ROWS}.length === 115", 20)
    assert page.run("return !document.querySelector('.lib-main .more button');")
    page.run("await new Promise(r => setTimeout(r, 800));")  # (a second read at the end would add the same rows again)
    assert page.run(f"return {ROWS}.length;") == 115


def test_the_reader_shows_a_wheel_over_a_page_that_is_loading_and_the_cursor_moves_to_a_page(library):
    page = library()
    page.click(".lib-table tbody tr td:nth-child(3)", 0)
    page.wait(CARD)
    page._send("Network.enable")
    page._send("Network.emulateNetworkConditions", offline=False, latency=1500, downloadThroughput=-1, uploadThroughput=-1)  # a slow link
    page.click(".lib-detail .read-over")
    page.wait("document.querySelector('#dialog.reader .pic-frame.loading')")  # the page being drawn is dimmed under a wheel
    page.wait("document.querySelector('#dialog.reader .pic-frame') && !document.querySelector('#dialog.reader .pic-frame.loading')", 30)
    range_ = "document.querySelector('#dialog.reader input[type=range]')"
    assert page.run(f"return [{range_}.min, {range_}.max, {range_}.value];") == ["1", "2", "1"]  # the cursor: one position per page
    page._send("Network.emulateNetworkConditions", offline=False, latency=0, downloadThroughput=-1, uploadThroughput=-1)
    first = page.run("return document.querySelector('#dialog.reader .pic-frame img').src;")
    page.run(f"{range_}.value = '2'; {range_}.dispatchEvent(new Event('change', {{ bubbles: true }}));")  # (the cursor let go on page 2)
    page.wait(f"document.querySelector('#dialog.reader .pic-frame img').src !== {first!r} && !document.querySelector('#dialog.reader .pic-frame.loading')")
    assert page.errors == []


def test_ticks_are_cleared_when_the_selection_changes_so_nothing_acts_on_a_file_that_is_not_on_screen(library):
    page = library()
    page.click(".lib-table tbody tr input[type=checkbox]", 0)
    page.wait("[...document.querySelectorAll('.lib-table tbody tr input[type=checkbox]')].filter(c => c.checked).length === 1")
    page.click(".lib-tree .node .name", node(page, "OneShot"))  # another folder
    page.wait(f"{ROWS}.length === 3")
    assert page.run("return [...document.querySelectorAll('.lib-table tbody tr input[type=checkbox]')].filter(c => c.checked).length;") == 0
    assert page.run("const b = document.querySelector('.lib-table thead input.tick-all'); return !b.checked && !b.indeterminate;")


SIZE = "[...document.querySelectorAll('.lib-group')].find(d => d.querySelector('summary').textContent.startsWith('Size'))"
SIZE_CHIPS = "[...document.querySelectorAll('.lib-chips .chip')].map(c => c.textContent)"


def type_sizes(page, low, high, then):
    page.run(f"const [min, max] = {SIZE}.querySelectorAll('.lib-size input'); min.focus(); min.value = '{low}'; max.focus(); max.value = '{high}'; {then}")


@pytest.fixture
def by_size(demo, library):  # noqa: F811
    """The Library with the first file at 40 MB, the second at 300 MB and the others at 10 MB, and the group Size open."""
    from bdnex.library import Library

    with Library.for_settings(demo) as lib, lib.conn:
        lib.conn.execute("UPDATE files SET size = 10000000")
        for size, offset in ((40_000_000, 0), (300_000_000, 1)):
            lib.conn.execute("UPDATE files SET size = ? WHERE id = (SELECT id FROM files ORDER BY id LIMIT 1 OFFSET ?)", (size, offset))

    def open_(**kw):
        page = library(**kw)
        page.run(f"document.querySelectorAll('.lib-tabs .tab')[1].click(); {SIZE}.open = true;")  # (a box that is not shown takes no focus)
        return page

    return open_


def test_a_size_typed_by_hand_takes_the_place_of_the_ticked_ranges_and_back(by_size):
    page = by_size()
    page.run(f"{SIZE}.querySelectorAll('.lib-value input')[1].click();")
    page.wait(f"{ROWS}.length === 1 && {SIZE_CHIPS}.join() === 'Size: 25 to 50 MB ×'")
    type_sizes(page, "20,5", "400", f"{SIZE}.querySelector('.lib-size button').click();")
    page.wait(f"{ROWS}.length === 2 && {SIZE_CHIPS}.join() === 'Size: 20.5 to 400 MB ×'")
    assert page.run(f"return [...{SIZE}.querySelectorAll('.lib-value input')].filter(b => b.checked).length;") == 0
    type_sizes(page, "200", "", f"{SIZE}.querySelector('.lib-size button').click();")
    page.wait(f"{ROWS}.length === 1 && {SIZE_CHIPS}.join() === 'Size: 200 MB and more ×'")
    type_sizes(page, "abc", "", f"{SIZE}.querySelector('.lib-size button').click();")
    assert "in MB" in page.run(f"return {SIZE}.querySelector('.err:not([hidden])').textContent;")
    assert page.run(f"return {SIZE_CHIPS};") == ["Size: 200 MB and more ×"]  # (what cannot be read changes nothing)
    page.run(f"{SIZE}.querySelectorAll('.lib-value input')[1].click();")
    page.wait(f"{SIZE_CHIPS}.join() === 'Size: 25 to 50 MB ×'")
    assert page.run(f"return [...{SIZE}.querySelectorAll('.lib-size input')].map(b => b.value);") == ["", ""]
    assert page.errors == []


def test_on_a_phone_a_typed_size_counts_without_apply_and_comes_back_from_the_address(by_size):
    page = by_size(phone=True)
    page.click(".lib-panel-btn")
    type_sizes(page, "", "50", "max.blur(); document.querySelector('.lib-side-foot button').click();")
    page.wait(f"{SIZE_CHIPS}.join() === 'Size: under 50 MB ×'")
    page.run("window.__before = true; location.reload();")  # (the page before the reload shows the same rows and chip: it must not answer the wait)
    page.wait(f"!window.__before && {ROWS}.length && {SIZE_CHIPS}.join() === 'Size: under 50 MB ×' && {SIZE}")
    assert page.run(f"return [{SIZE}.open, ...[...{SIZE}.querySelectorAll('.lib-size input')].map(b => b.value)];") == [True, "", "50"]
    assert page.errors == []
