"""The form that edits the albums of the ticked files, opened from a file's card in the Library."""

import pytest

pytest.importorskip("fastapi")

from api.page import demo, show  # noqa: E402,F401
from browser import browse  # noqa: E402,F401

DIALOG = "document.querySelector('#dialog[open]')"
# the control of the row labelled `name`
FIELD = "((name) => { const row = [...document.querySelectorAll('#dialog .bulk-row')].find(r => r.querySelector('label').textContent.replace('⇆', '').trim().startsWith(name)); return row && row.querySelector('input, select, textarea'); })"


def edit_form(show, row=0):
    page = show("#/library")
    page.wait("document.querySelector('.lib-table tbody tr')")
    page.click(".lib-table tbody tr td:nth-child(3)", row)
    page.wait("document.querySelector('.lib-detail .lib-card')")
    page.run("[...document.querySelectorAll('.lib-detail .lib-card button')].find(b => b.textContent.trim() === 'Edit…').click();")
    page.wait(f"{DIALOG} && {FIELD}('Title')")
    return page


def reopen(page, row):
    """The next file's card (the arrow of the open card, the drawer covers the list), and its form."""
    page.wait("!document.querySelector('#dialog[open]')")
    before = page.run("return document.querySelector('.lib-detail .sheet-bar').textContent;")
    # (the page redraws the card once the saved form has closed: a click just before that lands on the old arrow, so press again until it moves)
    for _ in range(20):
        page.run("const next = document.querySelector('.lib-detail .sheet-bar [aria-label=\"next file\"]'); if (next) next.click();")
        try:
            page.wait(f"document.querySelector('.lib-detail .sheet-bar').textContent !== {before!r}", 1.5)
            break
        except AssertionError:
            continue
    else:
        raise AssertionError("the next file never opened")
    page.run("[...document.querySelectorAll('.lib-detail .lib-card button')].find(b => b.textContent.trim() === 'Edit…').click();")
    page.wait(f"{DIALOG} && {FIELD}('Title')")


def test_the_kind_comes_first_and_greys_the_series_name_for_a_one_shot(show):
    page = edit_form(show)
    kind, series = f"{FIELD}('Kind')", f"{FIELD}('Series')"
    assert page.run(f"return [{kind}.value, {series}.disabled];") == ["oneshot", True]
    page.run(f"{kind}.value = 'series'; {kind}.dispatchEvent(new Event('change', {{ bubbles: true }}));")
    assert page.run(f"return [{series}.disabled, {series}.value];") == [False, "OneShot"]  # the folder's name is suggested
    page.run(f"{series}.value = ''; {series}.dispatchEvent(new Event('input', {{ bubbles: true }}));")
    page.click("#dialog button.primary")  # Save, with no series name
    page.wait("document.querySelector('#dialog').textContent.includes('Type the name of the series, or choose another kind.')")
    page.run(f"{kind}.value = 'oneshot'; {kind}.dispatchEvent(new Event('change', {{ bubbles: true }}));")
    assert page.run(f"return {series}.disabled;") is True
    assert page.errors == []


def test_the_fields_that_decide_where_a_file_goes_are_coloured_and_the_form_says_so_at_the_top(show):
    page = edit_form(show)
    assert "Coloured fields are used by your path templates" in page.run("return document.querySelector('#dialog').textContent;")
    coloured = page.run("return [...document.querySelectorAll('#dialog .bulk-row.in-paths label')].map(l => l.textContent.replace('⇆', '').trim());")
    assert {"Kind", "Series", "Title", "Language"} <= set(coloured) and "Publisher" not in coloured and "ISBN" not in coloured


def test_save_and_cancel_stay_at_the_bottom_of_the_window_while_the_form_scrolls(show):
    page = edit_form(show)
    save = "document.querySelector('#dialog .d-actions').getBoundingClientRect()"
    assert page.run(f"return {save}.bottom <= innerHeight;")
    page.run("document.querySelector('#dialog').scrollTop = 99999;")
    assert page.run(f"return {save}.bottom <= innerHeight && {save}.top > 0;")


def test_a_name_field_suggests_the_people_of_the_library_and_a_click_takes_one(show):
    page = edit_form(show)
    writer = f"{FIELD}('Writer')"
    page.run(f"{writer}.focus(); {writer}.value = 'Jar'; {writer}.dispatchEvent(new Event('input', {{ bubbles: true }}));")
    page.wait("[...document.querySelectorAll('#dialog .combo-list li')].some(li => li.textContent.includes('Jarry, Nicolas'))")
    page.click("#dialog .combo-list li")
    assert page.run(f"return {writer}.value;").startswith("Jarry, Nicolas")  # (and "; " for the next name)
    assert page.errors == []


def test_a_category_is_picked_from_the_ones_in_use_and_a_different_spelling_is_pointed_out(show):
    page = edit_form(show, 0)
    category = f"{FIELD}('Category')"
    page.run(f"{category}.value = 'Manga'; {category}.dispatchEvent(new Event('input', {{ bubbles: true }}));")
    page.wait("[...document.querySelectorAll('#dialog .combo-list li')].some(li => li.textContent.includes('Add “Manga”'))")
    page.click("#dialog button.primary")
    reopen(page, 1)
    page.run(f"{category}.focus(); {category}.value = 'manga'; {category}.dispatchEvent(new Event('input', {{ bubbles: true }}));")
    page.wait("document.querySelector('#dialog .combo .warn:not([hidden])') && document.querySelector('#dialog .combo .warn').textContent.includes('“Manga” already exists')")
    page.click("#dialog .combo .warn button")
    assert page.run(f"return {category}.value;") == "Manga"


def test_a_name_with_a_comma_that_is_two_people_of_the_library_is_asked_about_before_saving(show):
    page = edit_form(show, 0)
    writer = f"{FIELD}('Writer')"
    page.run(f"{writer}.value = 'Moebius; Giraud'; {writer}.dispatchEvent(new Event('input', {{ bubbles: true }}));")
    page.click("#dialog button.primary")
    reopen(page, 1)
    page.run(f"{writer}.value = 'Moebius, Giraud'; {writer}.dispatchEvent(new Event('input', {{ bubbles: true }}));")
    page.click("#dialog button.primary")
    page.wait("document.querySelector('dialog.ask[open] .ask-text') && document.querySelector('dialog.ask .ask-text').textContent.includes('“Moebius, Giraud” is nobody yet')", 20)
    page.click("dialog.ask[open] button.primary")  # two people
    page.wait("!document.querySelector('#dialog[open]')", 20)
    page.open(page.url + "/#/people")
    page.wait("document.querySelector('#view').textContent.includes('Giraud')", 20)
    assert "Moebius, Giraud" not in page.run("return document.querySelector('#view').textContent;")
    assert page.errors == []


def test_the_form_has_a_version_of_the_album_row_to_name_a_version_and_remember_the_name(show):
    page = edit_form(show)
    assert page.run("return document.querySelector('#dialog').textContent.includes('Version of the album');")
    select = "[...document.querySelectorAll('#dialog select')].find(s => s.getAttribute('aria-label') === 'Version of the album')"
    options = page.run(f"return [...{select}.options].map(o => o.textContent);")
    assert len(options) >= 2  # the main file, and names to choose
