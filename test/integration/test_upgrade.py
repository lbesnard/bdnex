"""A library written by an older bdnex opens with this one: upgraded in place, a copy kept first, and nothing it held is lost.

The database is the one thing that cannot be made again. For several older schema versions this builds the file the way that bdnex
left it (the migrations up to that version, rows in the tables that version had), then opens it as a person does by starting bdnex.
"""

import os
import sqlite3

import pytest

from bdnex.config import build_settings
from bdnex.library import Library
from bdnex.library.database import PAGES_COMPRESSED_IN, SCHEMA_VERSION, SchemaTooNewError
from bdnex.library.schema import MIGRATIONS

PAGE = "<html><body>La page de l'album, saved as plain text by an old bdnex.</body></html>"


def old_library(path, version):
    con = sqlite3.connect(path)
    for step in range(version):
        con.executescript("BEGIN;" + MIGRATIONS[step])
        con.execute(f"PRAGMA user_version = {step + 1}")
    con.commit()
    con.execute("PRAGMA foreign_keys = ON")
    with con:
        con.execute("INSERT INTO series(id, source, source_id, name) VALUES (1, 'bedetheque', 's1', 'Les Nains du Nord')")
        con.execute("INSERT INTO albums(id, kind, series_id, title, volume, year, source, source_id) VALUES (1, 'series', 1, 'Redwin', 1, 2007, 'bedetheque', 'a1')")
        con.execute("INSERT INTO albums(id, kind, title, year, source, source_id) VALUES (2, 'oneshot', 'La Grande Traversée', 2011, 'bedetheque', 'a2')")
        con.execute("INSERT INTO people(id, name) VALUES (1, 'Jarry, Nicolas')")
        con.execute("INSERT INTO album_credits(album_id, person_id, role) VALUES (1, 1, 'Writer')")
        con.execute("INSERT INTO files(path, album_id, md5, size, format) VALUES ('/elsewhere/one.cbz', 1, 'a' || '1' || substr('0000000000000000000000000000000', 1, 30), 10, 'cbz')")
        con.execute("INSERT INTO files(path, album_id, md5, size, format) VALUES ('/elsewhere/two.cbr', 2, 'b' || '2' || substr('0000000000000000000000000000000', 1, 30), 20, 'cbr')")
        con.execute("INSERT INTO source_cache(source, kind, url, content) VALUES ('bedetheque', 'album', 'https://example.org/a1', ?)", (PAGE if version < PAGES_COMPRESSED_IN else PAGE.encode(),))
    con.close()


@pytest.mark.parametrize("version", sorted({1, 4, 9, 14, 19, 24, SCHEMA_VERSION - 1}))
def test_an_older_library_is_upgraded_with_a_copy_kept_and_nothing_lost(tmp_path, version):
    path = str(tmp_path / "lib.sqlite")
    old_library(path, version)
    settings = build_settings({"config_version": 2, "collection_path": str(tmp_path / "comics"), "library": path})[0]

    with pytest.raises(SchemaTooNewError, match="never upgrade"):  # `ls` and `stats` read, they do not upgrade
        Library.for_settings(settings, readonly=True)
    assert sqlite3.connect(path).execute("PRAGMA user_version").fetchone()[0] == version  # and the file is as it was

    with Library.for_settings(settings) as lib:
        assert lib.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert lib.conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok" and lib.conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert [tuple(r) for r in lib.conn.execute("SELECT title, volume, year FROM albums ORDER BY id")] == [("Redwin", 1, 2007), ("La Grande Traversée", None, 2011)]
        assert lib.conn.execute("SELECT name FROM series").fetchone()[0] == "Les Nains du Nord"
        assert lib.conn.execute("SELECT p.name, c.role FROM album_credits c JOIN people p ON p.id = c.person_id").fetchall()[0][:2] == ("Jarry, Nicolas", "Writer")
        assert lib.get_file("/elsewhere/one.cbz")["album_id"] == 1 and lib.get_file("/elsewhere/two.cbr")["format"] == "cbr"
        page = lib.cache_get("bedetheque", "album", "https://example.org/a1")
        assert (page.decode() if isinstance(page, bytes) else page) == PAGE  # the upgrade compresses stored pages; they read the same

    kept = f"{path}.bak-v{version}"
    assert os.path.exists(kept) and sqlite3.connect(kept).execute("PRAGMA user_version").fetchone()[0] == version  # the way back, as it was
    with Library.for_settings(settings, readonly=True) as lib:  # now `ls` and `stats` can read it
        assert lib.conn.execute("SELECT COUNT(*) FROM albums").fetchone()[0] == 2


def test_a_library_from_a_newer_bdnex_is_refused_and_left_alone(tmp_path):
    path = str(tmp_path / "lib.sqlite")
    old_library(path, SCHEMA_VERSION)
    con = sqlite3.connect(path)
    con.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    con.close()
    before = open(path, "rb").read()
    with pytest.raises(SchemaTooNewError, match="only knows"):
        Library(path)
    assert open(path, "rb").read() == before
