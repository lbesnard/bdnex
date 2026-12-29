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


@pytest.fixture
def mixed(env, make_cbz):
    """Three entries: a file of *Nains 1*, a PDF of *Elfes 3 (2014)*, and a file that never had an album. A file of the library has the id of the last entry."""
    from bdnex.library import AlbumInfo, SeriesInfo

    settings, book, album = env
    root = str(settings.collection_path)
    with Library.for_settings(settings) as lib:
        elves = lib.add_album(AlbumInfo("bedetheque", "11", "Elfe blanc", series=SeriesInfo("bedetheque", "2", "Elfes"), volume=3, year=2014))
        second, never = make_cbz("scan 100% b.cbz", pages=2, directory=root), make_cbz("Été-inconnu.cbz", pages=4, directory=root)
        lib.add_file(second, elves), lib.add_file(never, None)
        ids = {name: trash.move_to_trash(lib, settings, path, "test") for name, path in (("nains", book), ("elfes", second), ("never", never))}
        lib.add_file(make_cbz("still here.cbz", pages=5, directory=root), elves)
        lib.conn.execute("UPDATE trash SET format = 'pdf', size = 5000000 WHERE id = ?", (ids["elfes"],))
        lib.conn.execute("UPDATE files SET id = ?", (ids["never"],))
        lib.conn.execute("INSERT INTO file_attrs (file_id, key, value) VALUES (?, 'checked', 'keep')", (ids["never"],))
        lib.conn.commit()
    return settings, ids


@pytest.mark.parametrize("query, found", [
    ("nains", ["nains"]), ("one.cbz", ["nains"]), ("series:elfes year:2010..2015", ["elfes"]), ("blanc", ["elfes"]),
    ("ete inconnu", ["never"]), ("inconnu", ["never"]), ("tagged:false", ["never"]),  # (no album: by its name, without the accents)
    ("inconnu nains", []), ("nains , inconnu", ["nains", "never"]), ("^nains", ["elfes", "never"]),
    ("format:pdf", ["elfes"]), ("size:4000000..", ["elfes"]), ("100%", ["elfes"]), ("path:comics", []),  # (paths are read below the collection, as in the Library)
    ("still", []), ("attr:checked", []),  # a file of the library is not in the trash, and its marks are not those of the entry with the same number
    ("year- ", ["elfes", "nains", "never"]), ("", ["nains", "elfes", "never"]),
])
def test_the_trash_is_searched_as_the_library_is_and_a_file_with_no_album_by_its_name(mixed, query, found):
    settings, ids = mixed
    assert client(settings).get("/api/trash/search", params={"q": query}).json()["ids"] == [ids[name] for name in found]


@pytest.mark.parametrize("query, said", [("colour:red", "not kept"), ("^dpi:300", "not kept"), ("dpi-", "not kept"), ("year:soon", "not a number"), ('"open', "bad query")])
def test_a_search_the_trash_cannot_answer_says_so(mixed, query, said):
    got = client(mixed[0]).get("/api/trash/search", params={"q": query})
    assert got.status_code == 400 and said in got.json()["detail"]


def test_the_search_box_filters_the_list_drops_hidden_ticks_and_stays_after_a_delete(browse, mixed):
    page = browse(create_app(mixed[0], allow_changes=True))
    names = "[...document.querySelectorAll('.trash-table tbody .trash-path b')].map(b => b.textContent).join('|')"
    search = lambda q: page.run(f"const i = document.querySelector('.trash-search input'); i.value = {q!r}; i.form.requestSubmit();")  # noqa: E731
    page.open(page.url + "/#/trash")
    page.wait("document.querySelectorAll('tbody tr').length === 3")
    page.click("thead input[type=checkbox]")  # the three are ticked
    search("elfes")
    page.wait(f"{names} === 'scan 100% b.cbz'")
    assert "1 of 3 file(s)" in page.run("return document.querySelector('.trash-search').textContent;") and page.run("return location.hash;") == "#/trash?q=elfes"
    assert "Delete the 1 ticked" in page.run("return document.body.textContent;")  # what the search hides is not deleted
    search("colour:red")
    page.wait("document.querySelector('.trash-search').textContent.includes('not kept')")
    search("nothing like it")
    page.wait("document.body.textContent.includes('Nothing in the trash matches this search.')")
    search("inconnu")
    page.wait(f"{names} === 'Été-inconnu.cbz'")
    page.click("thead input[type=checkbox]")
    page.click("button.danger", 1)
    page.click("dialog[open] button.danger")
    page.wait("document.querySelector('.tiles b').textContent === '2' && document.body.textContent.includes('Nothing in the trash matches this search.')")
    page.run("const i = document.querySelector('.trash-search input'); i.value = ''; i.dispatchEvent(new Event('input'));")
    page.wait(f"{names} === 'one.cbz|scan 100% b.cbz'")
    assert page.run("return location.hash;") == "#/trash"
    page.screenshot("/shots/trash.png") if os.path.isdir("/shots") else None
    assert page.errors in ([], [e for e in page.errors if "400" in str(e)])


def test_the_suggestions_are_what_is_in_the_trash_and_choosing_one_searches_it(browse, mixed, make_cbz):
    settings, _ = mixed
    web = client(settings)
    def labels(q, **scope):  # noqa: E306
        return {kind: [x["label"] for x in found] for kind, found in web.get("/api/suggest", params={"q": q, **scope}).json().items() if found}
    assert labels("elfes", scope="trash") == {"series": ["Elfes"]} and labels("inconnu", scope="trash") == {"files": ["Été-inconnu.cbz"]}
    assert labels("still", scope="trash") == {}  # a file of the library is not in the trash
    page = browse(create_app(settings, allow_changes=True))
    page.open(page.url + "/#/trash")
    page.wait("document.querySelectorAll('tbody tr').length === 3")
    typed = lambda q: page.run(f"const i = document.querySelector('.trash-search input'); i.focus(); i.value = {q!r}; i.dispatchEvent(new Event('input'));")  # noqa: E731
    typed("inconnu")
    page.wait("document.querySelector('.trash-search .s-row') && document.querySelector('.trash-search .suggest').textContent === 'FilesÉté-inconnu.cbz'")
    page.screenshot("/shots/trash-suggest.png") if os.path.isdir("/shots") else None
    page.click(".trash-search .s-row")
    page.wait("[...document.querySelectorAll('.trash-table tbody .trash-path b')].map(b => b.textContent).join('|') === 'Été-inconnu.cbz'")
    assert page.run("return location.hash;").startswith("#/trash?q=filename")  # (it stays on this page)
    assert page.errors == []
