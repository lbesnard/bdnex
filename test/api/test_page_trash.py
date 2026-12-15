"""The Trash page and its count in the menu, looked at in a real browser."""

import pytest

pytest.importorskip("fastapi")

from api.test_web_features import client, env  # noqa: E402,F401
from bdnex import trash  # noqa: E402
from bdnex.api.app import create_app  # noqa: E402
from bdnex.library import Library  # noqa: E402
from browser import browse  # noqa: E402,F401

COUNT = "document.querySelector('#nav a[href=\\'#/trash\\'] .count')"


def trashed(env, make_cbz):
    settings, book, album = env
    with Library.for_settings(settings) as lib:
        other = make_cbz("two.cbz", pages=2, directory=str(settings.collection_path))
        lib.add_file(other, album)
        trash.move_to_trash(lib, settings, book, "test")
        trash.move_to_trash(lib, settings, other, "test")
    return settings


def test_the_trash_says_how_many_files_the_room_they_take_and_the_room_left(env, make_cbz):
    settings = env[0]
    web = client(settings)
    empty = web.get("/api/trash").json()
    assert empty["count"] == 0 and empty["size"] == 0 and empty["free"] > 0  # (the folder is not made yet)
    assert web.get("/api/overview").json()["trash"] == 0
    trashed(env, make_cbz)
    got = web.get("/api/trash").json()
    assert got["count"] == 2 and got["size"] == sum(row["size"] for row in got["items"]) > 0 and got["free"] > 0
    assert web.get("/api/overview").json()["trash"] == 2


def test_the_menu_shows_the_number_in_red_and_it_goes_when_the_trash_is_emptied(browse, env, make_cbz):
    page = browse(create_app(trashed(env, make_cbz), allow_changes=True))
    page.open(page.url + "/#/trash")
    page.wait(f"{COUNT} && {COUNT}.textContent === '2'")
    assert page.run(f"return getComputedStyle({COUNT}).backgroundColor !== 'rgba(0, 0, 0, 0)';")
    tiles = page.wait("[...document.querySelectorAll('.tiles .tile')].map(t => t.textContent).join(' | ')")
    assert "2files in the trash" in tiles and "taken by the trash" in tiles and "free on its disk" in tiles
    page.click("table thead input[type=checkbox]")
    page.click("button.danger", 1)  # "Delete the 2 ticked for good…"
    page.click("dialog[open] button.danger")
    page.wait(f"!{COUNT} && document.body.textContent.includes('The trash is empty.')")
    assert page.errors == []
