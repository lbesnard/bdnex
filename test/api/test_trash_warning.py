"""A red triangle by Trash when its disk is nearly full and the trash holds something."""

import shutil
from collections import namedtuple
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from api.page import demo, show  # noqa: E402,F401
from browser import browse  # noqa: E402,F401

from bdnex.api.status_api import low_disk  # noqa: E402
from bdnex.library import Library  # noqa: E402

GB = 1024 ** 3
Usage = namedtuple("Usage", "total used free")


@pytest.mark.parametrize("free, total, low", [
    (19 * GB, 12000 * GB, True), (21 * GB, 12000 * GB, False), (500 * GB, 12000 * GB, False),  # a big disk: 20 GB is the line, not a percentage
    (4 * GB, 100 * GB, True), (6 * GB, 100 * GB, False),  # a small disk: 5% of it
])
def test_when_a_disk_counts_as_nearly_full(free, total, low):
    assert low_disk(free, total) is low


def room(monkeypatch, free):
    monkeypatch.setattr(shutil, "disk_usage", lambda path: Usage(12000 * GB, 12000 * GB - free, free))


def throw_away(settings):
    from bdnex import trash

    with Library.for_settings(settings) as lib:
        row = lib.query(["series:nains", "volume:1"], files=True)[0]
        trash.move_to_trash(lib, settings, row["path"], "a test")


def test_the_triangle_is_there_only_when_the_disk_is_nearly_full(show, demo, monkeypatch):  # noqa: F811
    throw_away(demo)
    room(monkeypatch, 500 * GB)
    page = show("#/trash")
    page.wait("document.querySelector('table.trash-table')")
    assert page.run("return !document.querySelector('.disk-low, .disk-low-note');")
    room(monkeypatch, 12 * GB)
    page.run("await refreshBadge();")
    page.wait("document.querySelector('#nav a[href=\"#/trash\"] .disk-low')")
    assert "12" in page.run("return document.querySelector('#nav .disk-low').title;")
    page.run("await VIEWS.trash.draw();")
    page.wait("document.querySelector('.disk-low-note') && document.querySelector('.disk-low-note').textContent.includes('nearly full')")
    room(monkeypatch, 500 * GB)
    page.run("await refreshBadge();")
    page.wait("!document.querySelector('#nav .disk-low')")
    assert page.errors == []


def test_no_triangle_when_the_trash_is_empty(show, demo, monkeypatch):  # noqa: F811
    Path(demo.trash_path).mkdir(parents=True, exist_ok=True)
    room(monkeypatch, 1 * GB)
    page = show("#/trash")
    page.wait("document.body.textContent.includes('The trash is empty.') && app.overview")
    assert page.run("return !document.querySelector('.disk-low, .disk-low-note');")
