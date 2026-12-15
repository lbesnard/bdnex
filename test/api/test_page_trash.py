"""The Trash page and its count in the menu, looked at in a real browser."""

import os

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


def test_the_trash_page_shows_how_a_conversion_changed_the_size_in_a_colour(browse, env, make_cbz):
    import os
    import shutil

    from bdnex.organizer.organizer import WRITE, Organizer

    settings, book, album = env
    src = os.path.join(str(settings.collection_path), "old.cbr")
    shutil.copy(__import__("organizer.test_organizer", fromlist=["BD_CBR"]).BD_CBR, src)
    with Library.for_settings(settings) as lib:
        lib.add_file(src, album)
        settings.write.delete_original = "yes"
        Organizer(lib, settings).process(lib.get_file(src), WRITE)
        with lib.conn:
            lib.conn.execute("UPDATE trash SET size = 100")  # the original was small: the new file is much bigger
    web = client(settings)
    (item,) = [i for i in web.get("/api/trash").json()["items"] if i["reason"].startswith("converted")]
    assert item["made"]["tone"] == "bad" and item["made"]["percent"] > 100
    page = browse(create_app(settings, allow_changes=True))
    page.open(page.url + "/#/trash")
    page.wait("document.querySelector('.chg')")
    text = page.run("return document.querySelector('.chg').textContent;")
    assert "▲" in text and "%" in text
    assert page.run("return document.querySelector('.chg').classList.contains('bad') && getComputedStyle(document.querySelector('.chg')).color !== getComputedStyle(document.body).color;")
    assert page.errors == []


MIB = 2 * 1024 * 1024


def three_trashed(env, make_cbz, sizes):
    """Three files in the trash; ``sizes`` are their recorded sizes, and the first two have a converted file with a known percentage."""
    settings, book, album = env
    with Library.for_settings(settings) as lib:
        files = [book] + [make_cbz(f"extra{i}.cbz", pages=2 + i, directory=str(settings.collection_path)) for i in (1, 2)]
        for path in files[1:]:
            lib.add_file(path, album)
        for path in files:
            trash.move_to_trash(lib, settings, path, "test")
        with lib.conn:
            for entry, size in zip(lib.trash_entries(), sizes):
                lib.conn.execute("UPDATE trash SET size = ? WHERE id = ?", (size, entry["id"]))
    return settings


def test_the_trash_ticks_a_range_with_shift_and_one_with_ctrl_and_sorts_by_a_click(browse, env, make_cbz):
    page = browse(create_app(three_trashed(env, make_cbz, [3 * MIB, MIB, 2 * MIB]), allow_changes=True))
    page.open(page.url + "/#/trash")
    page.wait("document.querySelectorAll('tbody tr').length === 3")
    ticks = "return [...document.querySelectorAll('tbody input[type=checkbox]')].map(b => b.checked ? 1 : 0).join('');"
    cell = "tbody tr:nth-child(%d) td:nth-child(2)"
    page.click("tbody input[type=checkbox]", 0)  # a plain click on the box ticks it
    assert page.run(ticks) == "100"
    page.click("tbody input[type=checkbox]", 2, modifiers=page.SHIFT)  # shift on a box: everything from the last tick
    assert page.run(ticks) == "111"
    page.click(cell % 2, modifiers=page.CTRL)  # ctrl on the row unticks that one only
    assert page.run(ticks) == "101"
    page.click(cell % 3, modifiers=page.SHIFT)  # shift on a ticked row: the range from the last one touched (row 2) to it is unticked, as in the Library
    assert page.run(ticks) == "100"
    page.click(cell % 3, modifiers=page.SHIFT)  # ... and on an unticked one it is ticked (the last one touched is this row: a range of one)
    assert page.run(ticks) == "101"
    page.click("thead input[type=checkbox]")  # the box of the header: all, then none
    page.click("thead input[type=checkbox]")
    assert page.run(ticks) == "000"
    sizes = "return [...document.querySelectorAll('tbody tr td:nth-child(4)')].map(td => td.textContent.trim()).join('|');"
    page.click("thead button.sort-head", 2)  # Size
    page.wait("document.querySelector('thead th:nth-child(4) button[aria-sort=ascending]')")
    assert page.run(sizes) == "2.0 MiB|4.0 MiB|6.0 MiB"
    page.click("thead button.sort-head", 2)
    assert page.run(sizes) == "6.0 MiB|4.0 MiB|2.0 MiB"
    page.click("thead button.sort-head", 2)  # a third click: the order of trashing again
    assert page.run(sizes) == "6.0 MiB|2.0 MiB|4.0 MiB"
    assert page.errors == []


def test_size_now_sorts_by_the_percentage_not_by_the_size_and_files_without_one_come_last(browse, env, make_cbz, monkeypatch):
    settings = three_trashed(env, make_cbz, [MIB, 9 * MIB, 5 * MIB])
    with Library.for_settings(settings, readonly=True) as lib:
        first, second, _ = [e["id"] for e in lib.trash_entries()]
    # the second is the biggest file and shrank the most; the first is small and grew; the third has nothing to compare
    monkeypatch.setattr(trash, "changes_of", lambda lib, rows: {
        first: {"size": 3 * MIB, "percent": 200, "tone": "bad"}, second: {"size": 4 * MIB, "percent": -55, "tone": "good"}})
    page = browse(create_app(settings, allow_changes=True))
    page.open(page.url + "/#/trash")
    page.wait("document.querySelectorAll('tbody tr').length === 3")
    now = "return [...document.querySelectorAll('tbody tr td:nth-child(5)')].map(td => (td.textContent.match(/[+−-]\\d+%/) || ['–'])[0]).join('|');"
    assert page.run(now) == "+200%|−55%|–"  # (the order of trashing)
    page.click("thead button.sort-head", 3)  # Size now
    assert page.run(now) == "−55%|+200%|–"
    page.click("thead button.sort-head", 3)
    assert page.run(now) == "+200%|−55%|–"  # turned round: the one with nothing to compare is still last
    page.click("thead button.sort-head", 3)
    assert page.run(now) == "+200%|−55%|–"  # back to the order of trashing (which here happens to be the same)
    assert page.errors == []


def test_the_table_has_no_column_for_the_trashed_file_but_flags_a_missing_one_and_fits_the_screen(browse, env, make_cbz):
    settings = three_trashed(env, make_cbz, [MIB, MIB, MIB])
    with Library.for_settings(settings, readonly=True) as lib:
        gone = lib.trash_entries()[0]
    os.remove(gone["trash_path"])  # (a test file of the trash: deleted by hand, as the page says can happen)
    page = browse(create_app(settings, allow_changes=True))
    page.open(page.url + "/#/trash")
    page.wait("document.querySelectorAll('tbody tr').length === 3")
    heads = page.run("return [...document.querySelectorAll('thead th')].map(t => t.textContent.trim()).join('|');")
    assert "The trashed file" not in heads and heads.startswith("|Was at|Why|Size|Size now|Trashed")
    assert page.run("return document.querySelectorAll('.tag.bad').length;") == 1  # only the row whose file is missing says so
    assert page.run("return [...document.querySelectorAll('tbody tr')].filter(r => r.querySelector('.tag.bad')).map(r => [...r.querySelectorAll('button')].every(b => b.disabled)).join();") == "true"
    # nothing is cut off: the table is not wider than the box that holds it (the page was opened at the browser's own width)
    assert page.run("const b = document.querySelector('.panel.scroll'); return b.scrollWidth <= b.clientWidth + 1;")
    assert page.errors == []
