"""The little cross in the search box at the top: there when there is text, clears it (and the Library's search), and stays small on a phone."""

import pytest

pytest.importorskip("fastapi")

from api.page import demo, show  # noqa: E402,F401
from browser import browse  # noqa: E402,F401

BOX = "document.querySelector('#global-q')"
CROSS = "document.querySelector('#global-clear')"


def type_in(page, text):
    page.run(f"{BOX}.value = {text!r}; {BOX}.dispatchEvent(new Event('input', {{ bubbles: true }}));")


def test_the_cross_shows_only_with_text_and_clears_the_box_and_the_librarys_search(show):
    page = show("#/library?q=nains")
    page.wait(f"{BOX}.value === 'nains' && !{CROSS}.hidden")
    page.click("#global-clear")
    page.wait(f"{BOX}.value === '' && {CROSS}.hidden && location.hash === '#/library'")
    assert page.run(f"return document.activeElement === {BOX};")
    type_in(page, "tun")  # (typed, not searched yet: the cross clears the box and leaves the page as it is)
    page.wait(f"!{CROSS}.hidden")
    page.click("#global-clear")
    page.wait(f"{BOX}.value === '' && {CROSS}.hidden")
    assert page.run("return location.hash;") == "#/library" and page.errors == []


def test_the_cross_is_small_and_inside_the_box(show):
    page = show("#/library?q=nains")
    page.wait(f"!{CROSS}.hidden")
    box, cross = page.run(f"const b = {BOX}.getBoundingClientRect(), c = {CROSS}.getBoundingClientRect(); return [[b.left, b.right, b.top, b.bottom], [c.left, c.right, c.top, c.bottom, c.width]];")
    assert box[0] < cross[0] and cross[1] <= box[1] and box[2] <= cross[2] and cross[3] <= box[3] and cross[4] <= 22
