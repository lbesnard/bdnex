"""The Review page: a card per doubtful match, with the Library's own dialogs on top of it."""

import pytest

pytest.importorskip("fastapi")

from api.page import demo, listed, show  # noqa: E402,F401
from browser import browse  # noqa: E402,F401


def review(show):
    page = show("#/review")
    page.wait("document.querySelector('#view .review button')")
    return page


def press(page, text):
    page.run(f"[...document.querySelectorAll('#view .review button')].find(b => b.textContent.trim() === {text!r}).click();")


def test_the_card_opens_the_librarys_dialogs_for_another_album_and_for_the_form(listed, show):
    page = review(show)
    press(page, "Match with a different album…")
    page.wait("document.querySelector('#dialog .link-form')")  # the Library's own window, on top of this page
    assert page.run("return document.querySelector('#dialog .file-name').textContent.length > 0;")
    page.wait("!document.querySelector('#dialog .thinking')")  # (the likely albums arrive: the window grows, and its cross moves away from under a click)
    page.click("#dialog .d-close")
    page.wait("!document.querySelector('#dialog[open]')")
    assert page.run("return location.hash;") == "#/review" and page.run("return !!document.querySelector('#view .review');")
    press(page, "Edit…")
    page.wait("document.querySelector('#dialog') && document.querySelector('#dialog').textContent.includes('Version of the album')")
    assert page.errors == []


def test_the_albums_details_open_over_the_card_and_keeping_the_match_takes_the_card_away_and_the_count_down(show):
    page = review(show)
    badge = "document.querySelector('#nav a[href=\"#/review\"] .count')"
    assert page.run(f"return {badge}.textContent;") == "1"
    press(page, "The album's details")
    page.wait("document.querySelector('#dialog[open] h2')")
    page.click("#dialog .d-close")
    page.wait("!document.querySelector('#dialog[open]')")
    press(page, "Keep the match")
    page.wait("!document.querySelector('#view .review button')")
    page.wait(f"!{badge}")
