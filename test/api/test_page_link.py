"""Choosing the album of a file, the file's version of its album and the card's other sections, clicked through in a browser."""

import pytest

pytest.importorskip("fastapi")

from api.page import demo, listed, show, twins  # noqa: E402,F401
from browser import browse  # noqa: E402,F401

ROWS = "document.querySelectorAll('.lib-table tbody tr')"


def card(show, name="Nains - T01"):
    page = show("#/library")
    page.wait(f"{ROWS}.length")
    index = page.run(f"return [...{ROWS}].findIndex(r => r.textContent.includes({name!r}));")
    assert index >= 0
    page.click(".lib-table tbody tr", index)
    page.wait("document.querySelector('.lib-detail .lib-card')")
    return page


def press(page, text, where=".lib-detail"):
    page.run(f"[...document.querySelectorAll({where!r} + ' button')].find(b => b.textContent.trim() === {text!r}).click();")


@pytest.fixture
def dialog(listed, show):
    page = card(show)
    press(page, "Match with a different album…")
    page.wait("document.querySelector('#dialog .link-form') && document.querySelector('#dialog input[type=search]')")
    page.wait("!document.querySelector('#dialog .thinking')")  # (the likely albums come in and move what is below them)
    return page


def test_the_album_choice_shows_the_file_name_and_searches_the_album_list_with_it(dialog):
    page = dialog
    assert page.run("return document.querySelector('#dialog .file-name').textContent;").startswith("Nains - T01")
    assert page.run("return document.querySelector('#dialog input[type=search]').value;") == "Nains - T01"  # (the file name, without its extension, in the search box)


def test_each_way_of_choosing_is_a_folded_section_and_opening_one_folds_the_others(dialog):
    page = dialog
    state = "return [...document.querySelectorAll('#dialog details.link-sec')].map(d => d.open);"
    assert page.run(state) == [True, False, False, False]
    page.click("#dialog details.link-sec:nth-of-type(4) summary")
    page.wait("document.querySelector('#dialog details.link-sec:nth-of-type(4)[open]') && document.querySelectorAll('#dialog details.link-sec[open]').length === 1")
    assert page.run(state) == [False, False, False, True]
    help_ = page.wait("document.querySelector('#dialog details.link-sec[open] .hint').textContent.includes(' or ') && document.querySelector('#dialog details.link-sec[open] .hint').textContent")
    assert help_.startswith("The page of an album or a series, from Bédéthèque, Comic Vine, BnF, Grand Comics Database or bdtheque.com.") and "comicvine.api_key" in help_


def test_one_search_box_asks_the_source_that_is_picked_and_keeps_the_words(dialog):
    page = dialog
    page.run("""window.asked = []; const real = window.fetch;
        window.fetch = (u, o) => { const at = String(u.url || u); if (!at.includes('/sources/search')) return real(u, o); window.asked.push(at);
          return Promise.resolve(new Response(JSON.stringify({items: [{id: 'a', url: 'https://comicvine.gamespot.com/fell/4050-18040/', label: 'Fell', about: '2005', type: 'series'}]}),
            {status: 200, headers: {'Content-Type': 'application/json'}})); };""")
    page.click("#dialog details.link-sec:nth-of-type(2) summary")
    where, hits = "document.querySelector('#dialog select.where')", "document.querySelectorAll('#dialog details.link-sec[open] .hit')"
    page.wait(f"{where}.options.length === 4")
    assert page.run(f"return [{where}.value, ...[...{where}.options].map(o => o.textContent)];") == ["bedetheque", "Bédéthèque", "Comic Vine", "BnF", "Grand Comics Database"]  # (bdtheque.com has no search)
    page.run("document.querySelector('#dialog details.link-sec[open] input[type=search]').value = 'nains';")
    page.click("#dialog details.link-sec[open] form.row button")
    page.wait(f"{hits}.length > 1")
    shown = "getComputedStyle(document.querySelector('#dialog details.link-sec[open] .tick').parentElement).display"
    assert page.run(f"return {shown};") != "none"
    page.run(f"{where}.value = 'comicvine'; {where}.dispatchEvent(new Event('change'));")
    assert page.run(f"return [{hits}.length, {shown}, window.asked.length];") == [0, "none", 0]  # picking a source asks it nothing: a search is a request
    page.click("#dialog details.link-sec[open] form.row button")
    page.wait(f"{hits}.length === 1")
    assert "source=comicvine" in page.run("return window.asked[0];") and "q=nains" in page.run("return window.asked[0];")
    assert page.run(f"return [...{hits}[0].querySelectorAll('button')].map(b => b.textContent);") == ["Link by volume"]  # a series is not one book


def test_a_result_is_a_card_with_its_own_buttons_and_the_two_boxes_choose_series_or_albums(dialog):
    page = dialog
    page.click("#dialog details.link-sec:nth-of-type(2) summary")
    page.wait("document.querySelector('#dialog details.link-sec[open] input[type=search]')")
    page.run("document.querySelector('#dialog details.link-sec[open] input[type=search]').value = 'nains';")
    page.click("#dialog details.link-sec[open] form.row button")
    page.wait("document.querySelector('#dialog details.link-sec[open] .hit')")
    kinds = lambda: page.run("return [...document.querySelectorAll('#dialog details.link-sec[open] .hit')].map(h => h.classList.contains('is-series'));")  # noqa: E731
    assert True in kinds() and False in kinds()
    first = "document.querySelector('#dialog details.link-sec[open] .hit')"
    assert page.run(f"return !!{first}.querySelector('.hit-label strong') && !!{first}.querySelector('.hit-act button');")
    # untick "Albums": the search asks again, and only series come back (the helper that sends the request used to drop a `false`)
    page.run("[...document.querySelectorAll('#dialog details.link-sec[open] .tick input')][1].click();")
    page.wait("document.querySelectorAll('#dialog details.link-sec[open] .hit').length && "
              "[...document.querySelectorAll('#dialog details.link-sec[open] .hit')].every(h => h.classList.contains('is-series'))")


def test_a_search_in_progress_shows_a_spinning_wheel_where_the_answer_will_come(dialog):
    page = dialog
    page.run("const real = window.fetch; window.fetch = (...a) => new Promise(r => setTimeout(() => r(real(...a)), 1500));")
    page.click("#dialog details.link-sec:nth-of-type(2) summary")
    page.wait("document.querySelector('#dialog details.link-sec[open] input[type=search]')")
    page.run("document.querySelector('#dialog details.link-sec[open] input[type=search]').value = 'nains';")
    page.click("#dialog details.link-sec[open] form.row button")
    page.wait("document.querySelector('#dialog .hits .thinking .spin') && document.querySelector('#dialog .work .spin')")  # the line and the strip
    page.wait("document.querySelector('#dialog .hit') && !document.querySelector('#dialog .work')", 15)


def test_the_files_card_has_one_edit_button_and_another_version(listed, show):
    page = card(show)
    names = page.run("return [...document.querySelectorAll('.lib-detail button')].map(b => b.textContent.trim());")
    assert names.count("Edit…") == 1 and "Another version…" in names


def test_a_file_with_twins_lists_every_file_of_its_album_and_opens_the_one_you_click(twins, show):
    page = card(show)
    page.wait("document.querySelector('.lib-detail details.same-album')")
    assert "Same album: 2 files" in page.run("return document.querySelector('.lib-detail details.same-album summary').textContent;")
    before = page.run("return document.querySelector('.lib-detail .sheet-bar').textContent;")
    page.run("[...document.querySelectorAll('.lib-detail .same-album button')].find(b => /Open/.test(b.textContent)).click();")
    page.wait(f"document.querySelector('.lib-detail .sheet-bar').textContent !== {before!r}")


VERSION = "document.querySelector('#dialog select[aria-label=\"Version of the album\"]')"


def type_a_new_name(page, name):
    page.run(f"{VERSION}.value = '__other__'; {VERSION}.dispatchEvent(new Event('change', {{ bubbles: true }}));")
    page.wait("document.querySelector('#dialog input[aria-label=\"name of the version\"]') && !document.querySelector('#dialog input[aria-label=\"name of the version\"]').hidden")
    page.run(f"const n = document.querySelector('#dialog input[aria-label=\"name of the version\"]'); n.value = {name!r}; n.dispatchEvent(new Event('input', {{ bubbles: true }}));")


def test_another_version_asks_for_a_name_shows_the_title_it_gives_and_remembers_a_new_name(show):
    page = card(show, "Nains - T02")
    press(page, "Another version…")
    page.wait(VERSION)
    press(page, "Make it a version", "#dialog")
    page.wait("document.querySelector('#dialog .err').textContent === 'Choose or type the name of the version.'")
    type_a_new_name(page, "Édition du centenaire")
    page.wait("document.querySelector('#dialog .ver-preview').textContent.includes('The title will read:')")
    assert not page.run("return document.querySelector('#dialog .ver-remember').hidden;") and page.run("return document.querySelector('#dialog .ver-remember input').checked;")
    press(page, "Make it a version", "#dialog")
    page.wait("!document.querySelector('#dialog[open]')")
    # the file is now an edition of its album, and the new name is offered (with its star) to the next file
    page.wait("document.querySelector('.lib-detail').textContent.includes('Édition du centenaire')")
    page.run("document.querySelector('.lib-detail .sheet-bar [aria-label=\"next file\"]').click();")
    page.wait("document.querySelector('.lib-detail .lib-card')")
    press(page, "Another version…")
    page.wait(f"{VERSION}")
    assert "Édition du centenaire ★" in page.run(f"return [...{VERSION}.options].map(o => o.textContent);")
    assert page.errors == []


READ = """window.sent = []; const real = window.fetch;
    window.fetch = (u, o) => { const at = String(u.url || u); if (!at.includes('/cover/read')) return real(u, o); window.sent.push(JSON.parse(o.body));
      return Promise.resolve(new Response(JSON.stringify({words: 'nains', cost: 0.001, items: [], left_out: 0, fields: {
          title: {value: 'Another title', printed: 'ANOTHER TITLE', agrees: true}, people: {value: 'Jarry, Nicolas', printed: 'JARRY', agrees: false}, publisher: {value: '<b>Soleil</b>', printed: 'x', agrees: false}}}),
        {status: 200, headers: {'Content-Type': 'application/json'}})); };"""
HERE = "document.querySelector('#dialog details.link-sec:nth-of-type(3)')"


def read_cover(page):
    page.run(READ)
    page.click("#dialog details.link-sec:nth-of-type(3) summary")
    page.wait(f"{HERE}.querySelector('select').options.length === 4")
    assert page.run(f"return [{HERE}.querySelector('select').value, window.sent.length];") == ["ocr", 0]
    page.click("#dialog details.link-sec:nth-of-type(3) button.primary")
    page.wait(f"{HERE}.querySelectorAll('.cover-read tr').length === 3")


def test_what_was_read_on_the_cover_is_searched_and_nothing_is_sent_before_the_button(dialog):
    page = dialog
    read_cover(page)
    assert page.run(f"return {HERE}.querySelector('.cover-read').textContent.includes('<b>Soleil</b>');")
    page.click("#dialog details.link-sec:nth-of-type(3) form button")
    page.wait("document.querySelector('#dialog details.link-sec:nth-of-type(2)').open && document.querySelectorAll('#dialog details.link-sec:nth-of-type(2) .hit').length")
    sent = page.run("return window.sent;")
    assert len(sent) == 1 and sent[0]["service"] == "ocr" and sent[0]["with_name"] is True


def test_the_details_of_the_cover_only_fill_what_is_empty_in_the_form_and_a_name_needs_its_part(dialog):
    page = dialog
    read_cover(page)
    ticks = f"return [...{HERE}.querySelectorAll('.cover-read input[type=checkbox]')].map(b => b.checked);"
    assert page.run(ticks) == [True, False, True]  # a name whose part is not known is left out
    page.run(f"const part = {HERE}.querySelector('.cover-read select'); part.value = 'artist'; part.dispatchEvent(new Event('change'));")
    assert page.run(ticks) == [True, True, True]
    page.run(f"[...{HERE}.querySelectorAll('button')].pop().click();")
    page.wait("document.querySelector('#dialog .bulk-form')")
    form = page.run("""return Object.fromEntries([...document.querySelectorAll('#dialog .bulk-row')].map(r => [r.querySelector('label').textContent, (r.querySelector('input,textarea') || {}).value]));""")
    assert form["Publisher"] == "<b>Soleil</b>" and "Jarry, Nicolas" in form["Artist(s)"] and not form["Title"]  # (its album has a title: it stays)


def test_a_book_found_on_the_web_shows_its_pages_and_the_same_book_in_the_list(dialog):
    page = dialog
    page.run(READ.replace("printed: 'ANOTHER TITLE', agrees: true", "source: 'https://www.shop.test/a?b=1', agrees: false").replace("printed: 'x', agrees: false", "source: 'javascript:alert(1)', agrees: false")
             .replace("words: 'nains'", "note: 'Found: <i>it agrees</i>', words: 'nains'"))
    page.click("#dialog details.link-sec:nth-of-type(3) summary")
    page.wait(f"{HERE}.querySelector('select').options.length === 4")
    page.click("#dialog details.link-sec:nth-of-type(3) button.primary")
    page.wait(f"{HERE}.querySelectorAll('.hits .hit').length")  # Bédéthèque's list, searched with the words it gave
    links = page.run(f"return [...{HERE}.querySelectorAll('.cover-read a')].map(a => [a.textContent, a.href]);")
    assert links == [["shop.test", "https://www.shop.test/a?b=1"]]  # (an address that is not one is only text)
    text = page.run(f"return {HERE}.textContent;")
    assert "Found: <i>it agrees</i>" in text and "The nearest in Bédéthèque's list:" in text and page.errors == []
