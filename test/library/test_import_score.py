"""``import_log.file_id``: the score an import gave a file follows it wherever the file goes, and stops counting once you choose another album."""

import os
import shutil
import sqlite3

import pytest

from bdnex import trash
from bdnex.config import build_settings
from bdnex.importer import unsorted
from bdnex.library import AlbumInfo, browse, Library
from bdnex.library.schema import MIGRATIONS


@pytest.fixture
def env(tmp_path, make_cbz):
    inbox = tmp_path / "in"
    (inbox / "sub").mkdir(parents=True)
    (tmp_path / "comics").mkdir()
    settings = build_settings({"config_version": 2, "collection_path": str(tmp_path / "comics"), "library": str(tmp_path / "lib.sqlite"),
                               "import": {"unsorted": "_unsorted", "sources": [{"path": str(inbox), "mode": "move", "name": "inbox"}]}})[0]
    path = str(inbox / "sub" / "Maus v1.cbz")
    shutil.copy(make_cbz("x.cbz"), path)
    with Library.for_settings(settings) as lib:
        lib.sync_sources([("inbox", str(inbox))])
        yield settings, lib, path


def link_of(settings, lib, path):
    row = browse.rows_of(lib, settings, [lib.get_file(path)["id"]])[0]
    assert browse.import_score(lib, row.file_id) == row.score
    return row.score, row.link


def imported(lib, path, score=71.0):
    album = lib.add_album(AlbumInfo("b", "1", "Maus"))
    lib.add_file(path, album)
    lib.log_import(path, "tagged", score, album)
    return album


def test_the_score_follows_a_file_from_the_import_folder_to_its_place_and_through_the_trash(env):
    settings, lib, path = env
    imported(lib, path)
    waiting = unsorted.stage(lib, settings, path)["path"]
    assert waiting != path and link_of(settings, lib, waiting) == (71.0, "medium match")
    home = os.path.join(lib.root, "Maus.cbz")
    os.rename(waiting, home)
    lib.move_file(waiting, home)  # accepted, under a name of bdnex's
    assert link_of(settings, lib, home) == (71.0, "medium match")
    entry = trash.move_to_trash(lib, settings, home, "test")
    assert lib.last_import(path)["score"] == 71.0  # (the log still says what became of it)
    back = trash.restore(lib, entry, settings)
    assert link_of(settings, lib, back) == (71.0, "medium match")
    assert lib.conn.execute("SELECT COUNT(*) FROM import_log").fetchone()[0] == 1


def test_another_file_that_comes_to_the_same_path_does_not_get_the_score_of_the_first(env, make_cbz):
    settings, lib, path = env
    imported(lib, path)
    unsorted.stage(lib, settings, path)
    os.makedirs(os.path.dirname(path), exist_ok=True)  # (the folder it left empty is gone)
    shutil.copy(make_cbz("other.cbz", pages=3), path)
    lib.add_file(path, lib.add_album(AlbumInfo("b", "2", "Another")))
    assert link_of(settings, lib, path) == (None, "manual")


def test_an_album_you_chose_is_manual_whatever_an_import_said_before(env):
    settings, lib, path = env
    first, other = imported(lib, path), lib.add_album(AlbumInfo("b", "2", "Another"))
    lib.set_file_album(path, other)
    assert link_of(settings, lib, path) == (None, "manual")
    lib.set_file_album(path, first)
    assert link_of(settings, lib, path) == (71.0, "medium match")
    lib.log_import(path, "tagged", None, first)  # imported again with the album you gave
    assert link_of(settings, lib, path) == (None, "manual")


def test_a_skip_logged_before_the_file_is_recorded_is_its_own(env):
    settings, lib, path = env
    lib.log_import(path, "skipped", 55.0)
    assert lib.newest_import_of(path) is None
    lib.add_unread_file(path)
    assert link_of(settings, lib, path) == (55.0, "no album")
    assert lib.files_since(0) == [lib.get_file(path)["id"]]


def test_the_upgrade_finds_the_score_of_the_files_that_moved_since(tmp_path):
    db = str(tmp_path / "library.sqlite")
    conn = sqlite3.connect(db)
    for version, script in enumerate(MIGRATIONS[:29], 1):
        conn.executescript(script)
        conn.execute(f"PRAGMA user_version = {version}")
    conn.execute("INSERT INTO roots(alias, path) VALUES ('inbox', '/in')")
    for album in (1, 2):
        conn.execute("INSERT INTO albums(id, kind, title, source, source_id) VALUES (?, 'oneshot', 'x', 'b', ?)", (album, str(album)))
    expected = {}

    def file(path, log, score=None, album=1, logged=1, name=None, origin=None, copied=None, finds=True):
        number = conn.execute("INSERT INTO files(path, album_id, md5, size, format, original_name) VALUES (?, ?, 'z', 1, 'cbz', ?)", (path, album, name)).lastrowid
        score = score or 50.0 + number
        if log:
            conn.execute("INSERT INTO import_log(path, outcome, score, album_id) VALUES (?, 'tagged', ?, ?)", (log, score, logged))
        if origin:
            conn.execute("INSERT INTO staged_files(file_id, origin) VALUES (?, ?)", (number, origin))
        if copied:
            conn.execute("INSERT INTO origins(file_id, origin) VALUES (?, ?)", (number, copied))
        expected[number] = score if finds else None
        return number

    file("here.cbz", "here.cbz")
    file("_unsorted/a.cbz", "@inbox/sub/a.cbz", origin="/in/sub/a.cbz")
    file("_unsorted/b.cbz", "@inbox/sub/b.cbz", copied="@inbox/sub/b.cbz")
    file("Tidy.cbz", "first.cbz")  # moved twice
    conn.execute("INSERT INTO operations(batch, old_path, new_path) VALUES ('b', 'first.cbz', 'between.cbz'), ('b', 'between.cbz', 'Tidy.cbz')")
    file("Named.cbz", "@inbox/named.cbz", name="named.cbz")
    file("Yours.cbz", "@inbox/yours.cbz", name="yours.cbz", album=2, finds=False)  # the import linked another album
    file("Inside.cbz", "@inbox/sub/i.cbz", origin="/inside/sub/i.cbz", finds=False)  # another folder whose name starts the same
    file("Twin 1.cbz", "@inbox/twin.cbz", name="twin.cbz", finds=False)  # two files of one name: no telling which it was
    file("Twin 2.cbz", None, name="twin.cbz", finds=False)
    file("_unsorted/c.cbz", "@inbox/c.cbz", origin="/in/c.cbz")  # the record of where it came from wins over another file's name
    file("Same name.cbz", None, name="c.cbz", finds=False)
    conn.commit()
    conn.close()
    with Library(db, root="/library") as lib:
        assert {number: browse.import_score(lib, number) for number in expected} == expected
        assert lib.conn.execute("PRAGMA foreign_key_check").fetchall() == []
