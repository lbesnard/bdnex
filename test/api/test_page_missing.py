"""The Missing page, clicked through in a browser (the demo library lacks volume 4 of three series and volume 8 of one)."""

import pytest

pytest.importorskip("fastapi")

from api.page import demo, show  # noqa: E402,F401
from browser import browse  # noqa: E402,F401

GROUPS = "[...document.querySelectorAll('.missing-group')]"


def test_the_missing_volumes_by_series_and_a_search(show):  # noqa: F811
    page = show("#/missing")
    page.wait(f"{GROUPS}.length === 4")
    assert page.run(f"return {GROUPS}.map(g => [g.querySelector('strong').textContent, g.querySelectorAll('li').length]);") == [
        ["Achille Talon", 1], ["Lanfeust de Troy", 1], ["Les Tuniques Bleues", 2], ["Nains", 1]]
    assert page.run("return document.querySelector('#nav a[aria-current=page]').textContent;").endswith("Missing")
    page.run("const box = document.querySelector('#view input[type=search]'); box.value = 'nains'; box.dispatchEvent(new Event('input'));")
    page.wait(f"{GROUPS}.length === 1")
    assert "T04" in page.run(f"return {GROUPS}[0].textContent;")
    assert page.errors == []


def test_the_list_is_copied(show):  # noqa: F811
    page = show("#/missing")
    page.wait(f"{GROUPS}.length === 4")
    page.run("window.copied = null; Object.defineProperty(navigator, 'clipboard', { value: { writeText: async t => { window.copied = t; } } });")
    page.run("[...document.querySelectorAll('#view button')].find(b => b.textContent === 'Copy the list').click();")
    page.wait("window.copied")
    assert len(page.run("return window.copied;").splitlines()) == 5
    assert page.errors == []


def test_a_read_only_server_shows_the_list_and_no_live_heart(show):  # noqa: F811
    page = show("#/missing", allow_changes=False)
    page.wait(f"{GROUPS}.length === 4")
    assert page.run("return [...document.querySelectorAll('.missing-list .heart')].every(h => h.disabled);")


@pytest.mark.parametrize("phone", [False, True])
def test_the_trash_button_of_the_ticked_files_is_on_the_bar(show, phone):  # noqa: F811
    page = show("#/library", phone=phone)
    page.wait("document.querySelector('.tick-all')")
    page.run("document.querySelector('.tick-all').click();")
    button = "[...document.querySelectorAll('.lib-bar button')].find(b => /Trash the \\d+ ticked/.test(b.textContent))"
    page.wait(button)
    assert page.run(f"const b = {button}; return !b.closest('.more-menu') && b.getBoundingClientRect().right <= innerWidth;")
    assert page.errors == []
