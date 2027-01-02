"""The order of the Imports page: by folder as always, or the newest files first, chosen on the line that counts them."""

import json

import pytest

pytest.importorskip("fastapi")

from api.page import demo, show  # noqa: E402,F401
from browser import browse  # noqa: E402,F401

from bdnex.library import Library, browse as library_browse  # noqa: E402

BOX = "document.querySelector('select[aria-label=\"order of the files\"]')"
TICKS = "[...document.querySelectorAll('.lib-main [aria-label^=\"tick \"]')].map(box => box.getAttribute('aria-label').slice(5)).filter(name => name.includes('.'))"
ROWS = "document.querySelectorAll('.lib-table tbody tr').length > 2"


@pytest.fixture
def dated(demo):  # noqa: F811
    """Every file of the library came in on a day of its own, and not in the order of the folders. The names, newest first."""
    with Library.for_settings(demo) as lib:
        ids = [row[0] for row in lib.conn.execute("SELECT id FROM files ORDER BY path")]
        days = [(place * 7) % 29 for place in range(len(ids))]
        assert len(set(days)) == len(ids)
        with lib.conn:
            lib.conn.executemany("UPDATE files SET added = ? WHERE id = ?", [(f"2026-03-{day + 1:02d} 10:00:00", i) for day, i in zip(days, ids)])
        return [row[0].split("/")[-1] for row in lib.conn.execute("SELECT path FROM files ORDER BY added DESC")]


def choose(page, value):
    page.run(f"const box = {BOX}; box.value = {value!r}; box.dispatchEvent(new Event('change'));")


def test_the_files_sort_by_the_day_they_were_added(dated, demo):  # noqa: F811
    with Library.for_settings(demo, readonly=True) as lib:
        rows = library_browse.rows_for_many(lib, demo, [], sort="added", desc=True)
        assert [row.path.split("/")[-1] for row in rows] == dated
        assert [row.path.split("/")[-1] for row in library_browse.rows_for_many(lib, demo, [], sort="added")] == dated[::-1]
    assert rows[0].fields["added"].startswith("2026-03-")


def test_newest_first_is_chosen_beside_the_count_and_lasts_the_visit(dated, show):  # noqa: F811
    page = show("#/imports?scope=any+time")
    page.wait(ROWS)
    usual = page.run(f"return {TICKS};")
    assert usual != dated and page.run(f"return {BOX}.value;") == ""
    assert not page.run("return !!document.querySelector('.lib-table th[data-col=added]');")
    choose(page, "newest")
    page.wait("document.querySelector('.lib-table td[data-col=added]')")
    assert page.run(f"return {TICKS};") == dated
    assert "2026" in page.run("return document.querySelector('.lib-table td[data-col=added]').textContent;")
    page.reload()  # (the page also draws itself again when an import ends)
    page.wait("document.querySelector('.lib-table td[data-col=added]')")
    assert page.run(f"return {BOX}.value;") == "newest" and page.run(f"return {TICKS};") == dated
    page.run("[...document.querySelectorAll('.lib-table th[data-col=volume] .sort-head')][0].click();")  # an order of a header is named in the box
    page.wait(f"{BOX}.selectedOptions[0].textContent === 'By volume' && !document.querySelector('.lib-table th[data-col=added]')")
    choose(page, "")
    page.wait(f"{BOX}.options.length === 2 && JSON.stringify({TICKS}) === {json.dumps(json.dumps(usual, ensure_ascii=False, separators=(',', ':')))}")
    assert page.errors == []


def test_on_a_phone_the_box_shares_the_line_of_the_count(dated, show):  # noqa: F811
    page = show("#/imports?scope=any+time", phone=True)
    page.wait(ROWS)
    choose(page, "newest")
    page.wait("document.querySelector('.lib-table .added-line')")
    top, bottom, middle = page.run(f"const line = document.querySelector('.lib-status > p').getBoundingClientRect(), box = {BOX}.getBoundingClientRect(); return [box.top, box.bottom, (line.top + line.bottom) / 2];")
    assert top < middle < bottom
    assert page.run("return document.querySelector('.lib-table .added-line').getBoundingClientRect().height;") > 0
    assert page.errors == []


def test_the_library_page_has_no_such_box(show):  # noqa: F811
    page = show("#/library")
    page.wait(ROWS)
    assert page.run(f"return {BOX};") is None
