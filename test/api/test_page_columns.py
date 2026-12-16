"""The columns of the Library's table: the volume, and any other field added or removed from a header's menu."""

import pytest

pytest.importorskip("fastapi")

from api.page import demo, show  # noqa: E402,F401
from browser import browse  # noqa: E402,F401

from bdnex.library import Library, browse as library_browse  # noqa: E402

HEADS = "return [...document.querySelectorAll('.lib-table th[data-col]')].map(th => th.dataset.col).join(' ');"


def test_add_and_remove_a_column_and_the_choice_is_kept(show):  # noqa: F811
    page = show("#/library?q=series:nains")
    page.wait("document.querySelector('.lib-table tbody tr')")
    assert page.run(HEADS) == "album volume link score review dest"
    assert page.run("return [...document.querySelectorAll('.lib-table td[data-col=volume]')].every(td => /^\\d+$/.test(td.textContent));")
    page.run("document.querySelector('.lib-table th[data-col=volume] .col-pick').click();")
    page.click(".col-choice[data-field=series]")
    page.wait("document.querySelector('.lib-table td[data-col=series]')")
    assert page.run(HEADS) == "album volume series link score review dest"  # right after the column whose menu it was
    assert "Nains" in page.run("return document.querySelector('.lib-table td[data-col=series]').textContent;")
    page.click(".col-choice[data-field=score]")  # the menu stays open: a second change
    page.wait("!document.querySelector('.lib-table th[data-col=score]')")
    page.run("location.reload();")
    page.wait("document.querySelector('.lib-table td[data-col=series]') && !document.querySelector('.col-menu')")
    assert page.run(HEADS) == "album volume series link review dest"
    page.run("document.querySelector('.lib-table .col-pick').click();")
    page.click(".col-reset")
    page.wait("document.querySelector('.lib-table th[data-col=score]')")
    assert page.run(HEADS) == "album volume link score review dest"
    assert page.errors == []


@pytest.mark.parametrize("sort", library_browse.SORTABLE)
@pytest.mark.parametrize("desc", [False, True])
def test_every_column_that_says_it_sorts_can_be_sorted_by(demo, sort, desc):  # noqa: F811
    with Library.for_settings(demo, readonly=True) as lib:
        all_ids = {row.file_id for row in library_browse.rows_for_many(lib, demo, [])}
        assert {row.file_id for row in library_browse.rows_for_many(lib, demo, [], sort=sort, desc=desc)} == all_ids


def test_the_volume_sorts_as_a_number_with_no_volume_last(demo):  # noqa: F811
    with Library.for_settings(demo, readonly=True) as lib:
        volumes = [row.volume for row in library_browse.rows_for_many(lib, demo, [], sort="volume")]
    numbered = [v for v in volumes if v is not None]
    assert numbered == sorted(numbered) and volumes == numbered + [None] * (len(volumes) - len(numbered))


def test_a_row_carries_what_the_optional_columns_show(demo):  # noqa: F811
    with Library.for_settings(demo, readonly=True) as lib:
        row = next(r for r in library_browse.rows_for_many(lib, demo, []) if r.album_id is not None and r.fields.get("series"))
        album = lib.conn.execute("SELECT title FROM albums WHERE id = ?", (row.album_id,)).fetchone()
    assert row.fields["title"] == album["title"]
    assert set(row.fields) <= set(library_browse.COLUMN_FIELDS)
