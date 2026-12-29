"""The album's popup (its own address, the form's Clear and Restore), and the buttons at the top right, clicked through in a browser."""

import pytest

pytest.importorskip("fastapi")

from api.page import demo, show  # noqa: E402,F401
from browser import browse  # noqa: E402,F401

OPEN = "document.querySelector('#dialog[open] h2')"
FORM = "document.querySelector('#dialog input[aria-label=\"Title\"]')"


def press(page, text, where="#dialog"):
    page.run(f"[...document.querySelectorAll({where!r} + ' button')].find(b => b.textContent.trim() === {text!r}).click();")


def test_a_pasted_album_address_opens_its_popup_and_closing_it_leaves_the_library_behind(show):
    page = show("#/albums/1")
    page.wait(OPEN)
    page.click("#dialog .d-close")
    page.wait("!document.querySelector('#dialog[open]') && location.hash === '#/library'")


def test_back_closes_the_popup_and_the_address_goes_back_to_the_page_it_was_opened_from(show):
    page = show("#/series")
    page.wait("document.querySelector('#view h1, #view h2')")
    page.run("location.hash = '#/albums/2';")  # (what a click on an album does: one more step of the history)
    page.wait(OPEN)
    assert page.run("return location.hash;") == "#/albums/2"
    page.run("history.back();")
    page.wait("!document.querySelector('#dialog[open]')")
    assert page.run("return location.hash;") == "#/series"
    assert page.errors == []


def test_addressback_waits_for_the_address_to_leave_the_album_and_never_longer_than_a_second(show):
    """A page that redraws after the popup closed waits for the browser's own `hashchange`, not for a polled clock."""
    page = show("#/series")
    page.wait("document.querySelector('#view h1, #view h2')")
    page.run("location.hash = '#/albums/2';")
    page.wait(OPEN)
    page.run("window.__waited = null; const t = performance.now(); skipRoute = true; history.back(); addressBack().then(() => { window.__waited = [location.hash, performance.now() - t]; });")
    page.wait("window.__waited !== null")
    assert page.run("return window.__waited;")[0] == "#/series" and page.run("return window.__waited;")[1] < 900  # (the event, not the limit)
    page.run("window.__waited = null; const t = performance.now(); addressBack().then(() => { window.__waited = performance.now() - t; });")  # (already elsewhere: at once)
    page.wait("window.__waited !== null && window.__waited < 50")


def test_the_form_clears_a_field_and_a_second_press_keeps_it(show):
    page = show("#/albums/1")
    page.wait(OPEN)
    press(page, "Edit")
    page.wait(FORM)
    original = page.run(f"return {FORM}.value;")
    tools = lambda: page.run(f"return [...{FORM}.closest('label').querySelectorAll('button.tool')].map(b => b.textContent);")  # noqa: E731
    page.run(f"{FORM}.closest('label').querySelector('button.tool').click();")
    assert page.run(f"return {FORM}.value;") == "" and "emptied" in page.run(f"return {FORM}.className;")
    assert tools()[0] == "Keep"
    page.run(f"{FORM}.closest('label').querySelector('button.tool').click();")  # the second press keeps what it had
    assert page.run(f"return {FORM}.value;") == original and tools()[0] == "Clear"


def test_undo_and_redo_are_always_in_the_top_right_bar_and_follow_the_last_change(show):
    page = show("#/albums/1")
    page.wait(OPEN)
    assert page.run("return getComputedStyle(document.querySelector('.topright')).position;") == "fixed"
    undo = "document.querySelector('#undo-top')"
    assert page.run(f"return [{undo}.disabled, {undo}.title];") == [True, "Nothing to undo"]
    press(page, "Edit")
    page.wait(FORM)
    page.run(f"{FORM}.value = 'Autre titre'; {FORM}.dispatchEvent(new Event('input', {{ bubbles: true }}));")
    press(page, "Save")
    page.wait(f"!{undo}.disabled")  # redrawn when a step appears
    page.click("#dialog .d-close")
    page.wait("!document.querySelector('#dialog[open]')")
    assert page.run(f"return {undo}.title;").startswith("Undo: ")
    page.click("#undo-top")
    page.wait(f"{undo}.disabled && !document.querySelector('#redo-top').disabled")
    assert page.run("return document.querySelector('#redo-top').title;").startswith("Redo: ")
    assert page.run("return !!document.querySelector('#toast');")


def test_the_files_card_says_the_size_of_the_file(show):
    page = show("#/library")
    page.wait("document.querySelectorAll('.lib-table tbody tr').length")
    page.click(".lib-table tbody tr", 0)
    page.wait("document.querySelector('.lib-detail .lib-card')")
    page.wait("[...document.querySelectorAll('.lib-detail tr')].some(r => r.textContent.startsWith('Size'))", 20)  # (the table is filled when the file's details come)
    rows = page.run("return [...document.querySelectorAll('.lib-detail tr')].map(r => r.textContent);")
    assert any(r.startswith("Size") and ("KiB" in r or "MiB" in r) for r in rows)


def test_the_popup_title_has_a_copy_button_that_copies_the_title(show):
    page = show("#/albums/1")
    page.wait(OPEN)
    page.run("window.__said = null; navigator.clipboard.writeText = async t => { window.__said = t; };")
    title = page.run(f"return {OPEN}.firstChild.textContent;")
    page.click("#dialog h2 .copy-title")
    page.wait("window.__said !== null")
    assert page.run("return window.__said;") == title and title
    assert page.errors == []


COVER = "#dialog .d-cover"


def test_the_popup_of_an_album_you_have_reads_it_and_puts_the_heart_on_it(show, demo):
    from bdnex.library import Library

    page = show("#/albums/1", phone=True)
    page.wait(f"document.querySelector('{COVER} img') && document.querySelector('{COVER} img').naturalWidth")
    assert page.run(f"return document.querySelector('{COVER} figcaption').textContent;") == ""  # the site's cover: nothing to say
    assert page.run(f"return document.querySelector('{COVER} .heart').getAttribute('aria-pressed');") == "false"
    page.click(f"{COVER} .heart")
    page.wait(f"document.querySelector('{COVER} .heart.on')")
    with Library.for_settings(demo, readonly=True) as lib:
        assert [lib.attrs_of("file", f["id"]).get("favorite") for f in lib.files_for_album(1)] == ["yes"]
    page.click(f"{COVER} .read-over")
    page.wait("document.querySelector('#dialog.reader .reader-page').naturalWidth")
    assert page.errors == []


def test_without_the_site_s_cover_the_popup_shows_your_file_s_first_page_and_a_wished_album_has_no_buttons(show, demo):
    from bdnex.library import Library

    with Library.for_settings(demo) as lib:
        lib.set_cover_file(1, None)
        for file in lib.files_for_album(2):
            lib.set_file_album(file["path"], None)
        lib.set_attr("album", 2, "wanted", "2026-01-01")
    page = show("#/albums/1")
    page.wait(f"document.querySelector('{COVER} figcaption')?.textContent.includes('first page') && document.querySelector('{COVER} img').naturalWidth")
    page.run("location.hash = '#/albums/2';")
    page.wait("document.querySelector('#dialog[open] .setup')")
    assert page.run("return document.querySelectorAll('#dialog .heart, #dialog .read-over').length;") == 0


def test_the_popup_falls_back_on_the_full_cover_and_prefers_the_edition_of_the_file(show):
    page = show("#/library")
    page.run("""window.__asked = []; const real = picture;
      picture = (img, path) => { window.__asked.push(path); if (/editions|width=400/.test(path)) setTimeout(() => img.dispatchEvent(new Event('error')), 0); else real(img, path); };
      window.__box = albumPicture({ id: 1, title: 'x', files: [{ id: 2, path: '/c/spare.cbz', spare: 1 }, { id: 1, path: '/c/main.cbz', edition: '900', marks: { favorite: 'yes' } }] });
      document.body.append(window.__box);""")
    page.wait("window.__box.querySelector('img') && window.__box.querySelector('img').naturalWidth")
    assert page.run("return window.__asked;") == ["/api/albums/1/editions/900/cover", "/api/albums/1/cover?width=400", "/api/albums/1/cover"]
    assert page.run("return window.__box.querySelector('figcaption').textContent;") == ""
    assert page.run("return window.__box.querySelector('.read-over').getAttribute('aria-label');") == "Read main.cbz"
    assert page.run("return !!window.__box.querySelector('.heart.on');")
