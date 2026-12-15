"""bdnex relocate --find: what it says and what it changes (the matching by content is tested with the library, test/library/test_files.py)."""

import io
import os
import shutil

import pytest
import yaml

from bdnex.library import AlbumInfo, Library
from bdnex.ui import relocate_find


@pytest.fixture
def world(tmp_path, monkeypatch, make_cbz):
    comics = tmp_path / "comics"
    comics.mkdir()
    conf = tmp_path / "bdnex.yaml"
    conf.write_text(yaml.safe_dump({"config_version": 2, "collection_path": str(comics), "library": str(tmp_path / "lib.sqlite")}))
    monkeypatch.setenv("BDNEX_CONFIG", str(conf))
    original = make_cbz("a.cbz", pages=3, directory=str(comics))
    with Library(tmp_path / "lib.sqlite", root=comics) as lib:
        album = lib.add_album(AlbumInfo("bedetheque", "1", "Un"))
        lib.add_file(original, album)
    moved = comics / "elsewhere" / "renamed.cbz"
    moved.parent.mkdir()
    shutil.move(original, moved)  # moved outside bdnex
    return tmp_path, comics, original, str(moved)


def run(*argv):
    out = io.StringIO()
    return relocate_find.run(list(argv), out=out), out.getvalue()


def paths(tmp_path, comics):
    with Library(tmp_path / "lib.sqlite", root=comics, readonly=True) as lib:
        return [f["path"] for f in lib.query([], files=True)]


def test_a_moved_file_is_found_by_its_content_and_linked_again_with_its_album(world):
    tmp_path, comics, original, moved = world
    code, text = run()
    assert code == 0 and "linked" in text and "renamed.cbz" in text and "1 linked again" in text
    assert paths(tmp_path, comics) == [moved]
    with Library(tmp_path / "lib.sqlite", root=comics, readonly=True) as lib:
        assert lib.get_file(moved)["album_id"] is not None  # its album came with it


def test_a_preview_says_what_it_would_do_and_changes_nothing(world):
    tmp_path, comics, original, moved = world
    code, text = run("-n")
    assert code == 0 and "would link" in text and "1 would be linked again" in text
    assert paths(tmp_path, comics) == [original]


def test_two_copies_are_left_alone_and_named(world):
    tmp_path, comics, original, moved = world
    twin = comics / "elsewhere" / "twin.cbz"
    shutil.copy(moved, twin)
    code, text = run()
    assert code == 0 and "several copies" in text and "1 with several copies" in text and "0 linked again" in text
    assert paths(tmp_path, comics) == [original]  # which of the two is the right one is not for bdnex to guess


def test_a_file_that_is_nowhere_is_reported_as_not_found(world):
    tmp_path, comics, original, moved = world
    os.remove(moved)
    code, text = run()
    assert code == 0 and "not found" in text and "1 not found" in text
    assert paths(tmp_path, comics) == [original]


def test_a_folder_given_on_the_command_line_is_the_only_one_searched(world, tmp_path):
    other = tmp_path / "empty"
    other.mkdir()
    code, text = run(str(other))
    assert "1 not found" in text and "0 linked again" in text


def test_without_a_collection_and_no_folder_it_says_so_and_does_nothing(world, tmp_path, monkeypatch):
    conf = tmp_path / "nocollection.yaml"
    conf.write_text(yaml.safe_dump({"config_version": 2, "library": str(tmp_path / "lib.sqlite")}))
    monkeypatch.setenv("BDNEX_CONFIG", str(conf))
    code, text = run()
    assert code == 1 and "linked again" not in text  # nowhere to look: said, nothing done
    assert paths_unchecked(tmp_path) == 1


def paths_unchecked(tmp_path):
    import sqlite3

    return sqlite3.connect(tmp_path / "lib.sqlite").execute("SELECT count(*) FROM files").fetchone()[0]
