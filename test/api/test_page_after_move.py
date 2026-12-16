"""The Library's second view, "After the move", used in a browser."""

import os
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from api.page import demo, show  # noqa: E402,F401
from browser import browse  # noqa: E402,F401

from bdnex.api import browse_api  # noqa: E402
from bdnex.library import AlbumInfo, Library, SeriesInfo, browse as planning  # noqa: E402


@pytest.fixture
def waiting(demo, make_cbz):  # noqa: F811
    """The demo library plus a volume of a new series that waits in an inbox, and a file with no album."""
    inbox = Path(demo.collection_path) / "inbox"
    inbox.mkdir()
    with Library.for_settings(demo) as lib:
        album = lib.add_album(AlbumInfo("bedetheque", "99901", "Adios Carlotta", series=SeriesInfo("bedetheque", "99900", "Charlotte"), volume=3, language="fr"))
        first = str(inbox / "charlotte 03 scan.cbz")
        os.rename(make_cbz("c3.cbz"), first)
        lib.add_file(first, album)
        stray = str(inbox / "no idea what this is.cbz")
        os.rename(make_cbz("stray.cbz", pages=4), stray)
        lib.add_file(stray, None)
    return demo


def folder(page, name):
    page.wait(f"[...document.querySelectorAll('.after-folder')].some(b => b.querySelector('.after-name').textContent === {name!r})", 30)
    return page.run(f"return [...document.querySelectorAll('.after-folder')].find(b => b.querySelector('.after-name').textContent === {name!r}).textContent;")


def open_folder(page, name):
    folder(page, name)
    page.run(f"[...document.querySelectorAll('.after-folder')].find(b => b.querySelector('.after-name').textContent === {name!r}).click();")


def test_the_folders_as_they_will_be_opened_one_by_one_and_nothing_is_changed(show, waiting):  # noqa: F811
    before = sorted(str(p) for p in Path(waiting.collection_path).rglob("*"))
    page = show("#/library")
    page.wait("document.querySelector('.lib-mode button') && document.querySelector('.lib-table')")
    assert page.run("return document.querySelector('.lib-after').hidden;")
    page.click(".lib-mode button", 1)
    page.wait("document.querySelector('.after-summary') && document.querySelector('.after-summary').textContent.includes('will move')", 30)
    assert page.run("return document.querySelector('.lib-table').closest('.panel').hidden && location.hash.includes('show=after');")
    assert not page.run("return document.body.textContent.includes('charlotte 03 scan.cbz') && !!document.querySelector('.after-file.moving');")  # nothing below a closed folder is drawn
    assert "new folder" not in folder(page, "Series/")
    open_folder(page, "Series/")
    said = folder(page, "Charlotte/")
    assert "1 file" in said and "1 to move" in said and "new folder" in said
    open_folder(page, "Charlotte/")
    page.wait("document.querySelector('.after-file.moving .after-from')")
    assert page.run("return document.querySelector('.after-file.moving .after-from').textContent;") == "← inbox/"
    assert "no idea what this is.cbz" in page.run("return document.querySelector('.after-unplaced').textContent;")
    assert "no album yet" in page.run("return document.querySelector('.after-unplaced').textContent;")
    page.run("document.querySelector('.after-file.moving').click();")  # a file opens its card, as in the table
    page.wait("document.querySelector('.lib-card') && document.querySelector('.lib-card').textContent.includes('charlotte 03 scan.cbz')")
    page.click(".lib-mode button", 0)
    page.wait("!document.querySelector('.lib-table').closest('.panel').hidden && document.querySelector('.lib-after').hidden")
    assert sorted(str(p) for p in Path(waiting.collection_path).rglob("*")) == before
    assert page.errors == []


def test_the_ticked_files_are_the_selection_when_there_are_some(show, waiting):  # noqa: F811
    page = show("#/library?q=" + "series:charlotte")
    page.wait("document.querySelectorAll('.lib-table tbody tr').length === 1")
    page.click(".lib-mode button", 1)
    page.wait("document.querySelector('.after-summary') && document.querySelector('.after-summary').textContent.startsWith('1 file:')", 30)  # the search is the selection


def test_the_plan_is_worked_out_once_and_again_only_when_something_changed(waiting, monkeypatch):
    calls = []
    real = planning.plan
    monkeypatch.setattr(planning, "plan", lambda *a, **k: calls.append(1) or real(*a, **k))
    monkeypatch.setattr(browse_api.StampCache, "SETTLED", -1)
    browse_api.ANSWERS.items.clear()
    with Library.for_settings(waiting, readonly=True) as lib:
        first = browse_api.whole_plan(lib, waiting)
        assert browse_api.whole_plan(lib, waiting) is first and calls == [1]
        waiting.paths.series = "Elsewhere/$series/$series $volume"  # another template: every destination may change
        assert browse_api.whole_plan(lib, waiting) is not first and calls == [1, 1]
