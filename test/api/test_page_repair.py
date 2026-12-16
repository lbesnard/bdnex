"""The card of a damaged file: a button that opens the repair window for that one file (preview first, then for real)."""

import pytest

pytest.importorskip("fastapi")

from api.page import demo, show, twins  # noqa: E402,F401
from bdnex.library import Library  # noqa: E402
from browser import browse  # noqa: E402,F401


def test_the_card_of_a_damaged_file_offers_to_repair_it_and_the_window_is_for_that_one_file(demo, show):
    with Library.for_settings(demo) as lib:
        first = lib.query(["series:nains", "volume:1"], files=True)[0]
        lib.conn.execute("UPDATE files SET corrupted = 1 WHERE path = ?", (lib._store(first["path"]),))
        lib.conn.commit()
    page = show("#/library")
    page.wait("document.querySelectorAll('.lib-table tbody tr').length > 0")
    page.run("[...document.querySelectorAll('.lib-table tbody tr')].find(r => r.querySelector('.broken-mark')).click();")
    page.wait("document.querySelector('.lib-detail .broken-note button')")
    text = page.run("return document.querySelector('.lib-detail .broken-note').textContent;")
    assert "never leaves a page out" in text
    page.click(".lib-detail .broken-note button")
    page.wait("document.querySelector('#dialog[open]')")
    shown = page.run("return document.querySelector('#dialog').textContent;")
    assert "Repair the damaged files" in shown and "For this file." in shown and "never leaves a page out" in shown
    assert page.run("return [...document.querySelectorAll('#dialog button')].some(b => b.textContent.trim() === 'Preview');")
    assert page.errors == []


def test_a_file_the_path_template_refuses_says_why_in_the_would_go_to_column_and_on_its_card(twins, show):
    import json

    with Library.for_settings(twins) as lib:
        first, copy = [f for f in lib.query(["series:nains", "volume:1"], files=True)][:2]
        lib.conn.execute("UPDATE albums SET extra = ? WHERE id = ?",
                         (json.dumps({"editions": [{"id": "1", "label": "Tome 1", "badge": "EO"}, {"id": "2", "label": "Tome 1 b", "badge": "X"}]}), first["id"]))
        for row, edition in ((first, "1"), (copy, "2")):
            lib.conn.execute("UPDATE files SET edition = ?, spare = 0 WHERE path = ?", (edition, lib._store(row["path"])))
        lib.conn.commit()
    twins.paths.series = "Series/$series/$series - T$volume:02 - $title"  # (no $edition: the two editions would get one name)
    page = show("#/library")
    page.wait("document.querySelectorAll('.lib-table tbody tr').length > 0")
    page.wait("document.querySelector('.lib-table td.dest .warn')")
    said = page.run("return document.querySelector('.lib-table td.dest .warn').textContent;")
    assert said.startswith("can not be placed: another edition of this album") and "same name" in said
    assert "same name" in page.run("return document.querySelector('.lib-table td.dest .warn').title;")
    page.run("document.querySelector('.lib-table td.dest .warn').closest('tr').click();")
    page.wait("document.querySelector('.lib-detail .hint.warn')")
    assert "A move can not place it" in page.run("return document.querySelector('.lib-detail').textContent;")
    assert page.errors == []
