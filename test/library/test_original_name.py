"""``files.original_name``: what a file was called when bdnex first saw it."""

import os
import shutil
import sqlite3

from bdnex import trash
from bdnex.config import build_settings
from bdnex.library import Library
from bdnex.library.schema import MIGRATIONS


def name_of(library, path):
    return library.get_file(path)["original_name"]


def test_a_move_a_rewrite_and_a_new_read_keep_the_first_name(tmp_path, make_cbz):
    path = make_cbz("Nains_T1@scan.cbz")
    tidy = str(tmp_path / "Nains - T01.cbz")
    with Library(":memory:") as library:
        library.add_file(path)
        os.rename(path, tidy)
        library.move_file(path, tidy)
        library.add_file(tidy)
        assert name_of(library, tidy) == "Nains_T1@scan.cbz"


def test_a_file_registered_without_being_read_has_it_too(tmp_path, make_cbz):
    path = make_cbz("a b c.cbz")
    with Library(":memory:") as library:
        library.add_unread_file(path)
        library.add_file(path)
        assert name_of(library, path) == "a b c.cbz"


def test_out_of_the_trash_it_does_not_pass_a_tidy_name_for_the_first_one(tmp_path, make_cbz):
    settings = build_settings({"config_version": 2, "collection_path": str(tmp_path / "library")})[0]
    first = str(tmp_path / "library" / "in" / "scan@junk.cbz")
    tidy = str(tmp_path / "library" / "Tidy.cbz")
    os.makedirs(os.path.dirname(first))
    shutil.copy(make_cbz("x.cbz"), first)
    with Library(":memory:", root=tmp_path / "library") as library:
        library.add_file(first)
        library.log_import(first, "tagged", 99.0)
        os.rename(first, tidy)
        library.move_file(first, tidy)
        library.record_move("run", first, tidy)
        back = trash.restore(library, trash.move_to_trash(library, settings, tidy, "test"), settings)
        assert name_of(library, back) == "scan@junk.cbz"


def old_library(path):
    """A library as the version before made it."""
    conn = sqlite3.connect(path)
    for version, script in enumerate(MIGRATIONS[:27], 1):
        conn.executescript(script)
        conn.execute(f"PRAGMA user_version = {version}")
    conn.commit()
    return conn


def test_the_upgrade_finds_the_names_the_records_still_have(tmp_path):
    db = str(tmp_path / "library.sqlite")
    conn = old_library(db)

    def file(file_id, path, *imported):
        conn.execute("INSERT INTO files(id, path, md5, size, format, mtime) VALUES (?, ?, ?, 1, 'cbz', 0)", (file_id, path, str(file_id)))
        for name in imported:
            conn.execute("INSERT INTO import_log(path, outcome) VALUES (?, 'tagged')", (name,))

    def moved(old, new, undone=0):
        conn.execute("INSERT INTO operations(batch, old_path, new_path, undone) VALUES ('b', ?, ?, ?)", (old, new, undone))

    file(1, "/in/never moved.cbz", "/in/never moved.cbz")
    file(2, "/c/Tidy 2.cbz", "/in/first 2.cbr", "/c/Tidy 2.cbz")  # moved twice, and matched again under its tidy name
    moved("/in/first 2.cbr", "/c/between.cbz")
    moved("/c/between.cbz", "/c/Tidy 2.cbz")
    file(3, "/c/Tidy 3.cbz", "/nas/first 3.cbz")  # copied from a source
    conn.execute("INSERT INTO origins(file_id, origin) VALUES (3, '/nas/first 3.cbz')")
    file(4, "/c/_unsorted/first 4.cbz", "/in/first 4.cbz")  # waiting in the holding folder
    conn.execute("INSERT INTO staged_files(file_id, origin) VALUES (4, '/in/first 4.cbz')")
    file(5, "/c/Tidy 5.cbz", "/in/first 5.cbz")  # moved with nothing to say from where
    file(6, "/in/first 6.cbz", "/in/first 6.cbz")  # a move that was undone
    moved("/in/first 6.cbz", "/c/Tidy 6.cbz", undone=1)
    file(7, "/c/Swap.cbz", "/in/first 7.cbz")  # an earlier file left this name for another before this one came to it
    moved("/c/Swap.cbz", "/c/elsewhere.cbz")
    moved("/in/first 7.cbz", "/c/Swap.cbz")
    conn.commit()
    conn.close()
    with Library(db) as library:
        found = dict(library.conn.execute("SELECT id, original_name FROM files"))
    assert found == {1: "never moved.cbz", 2: "first 2.cbr", 3: "first 3.cbz", 4: "first 4.cbz", 5: None, 6: "first 6.cbz", 7: "first 7.cbz"}
