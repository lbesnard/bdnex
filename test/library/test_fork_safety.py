"""A forked process never uses or closes a connection of its parent."""

import multiprocessing
import sqlite3

import pytest

from bdnex.library import AlbumInfo, Library

pytestmark = pytest.mark.skipif("fork" not in multiprocessing.get_all_start_methods(), reason="needs fork")


def _child(library, path, queue):
    try:
        library.conn.execute("SELECT 1")
        used = "used"
    except sqlite3.ProgrammingError as err:
        used = f"refused: {err}"
    library.close()  # a `with` block leaving in the child: nothing happens
    with Library(path) as own:  # its own connection works
        own.add_album(AlbumInfo("bedetheque", "child", "Made in the child", language="fr"))
    queue.put(used)


def test_a_child_cannot_use_nor_close_the_connection_of_its_parent(tmp_path):
    path = tmp_path / "lib.sqlite"
    with Library(path) as library:
        context = multiprocessing.get_context("fork")
        queue = context.Queue()
        child = context.Process(target=_child, args=(library, path, queue))
        child.start()
        said = queue.get(timeout=30)
        child.join(30)
        assert said.startswith("refused") and "opened before the process was forked" in said
        assert library.conn.execute("SELECT 1").fetchone()[0] == 1  # the parent's own connection is untouched
        assert library.conn.execute("SELECT COUNT(*) FROM albums WHERE title = 'Made in the child'").fetchone()[0] == 1
        assert library.conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
