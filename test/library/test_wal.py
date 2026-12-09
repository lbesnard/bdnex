"""The library file in write-ahead-log mode: the web page's reads and an import's writes do not wait for each other."""

import sqlite3
import time

import pytest

from bdnex.library import AlbumInfo, Library
from bdnex.library.database import sqlite_has_wal_reset_bug as real_check  # (the real one: the fixture of the tests replaces the module's)


def test_a_library_file_is_in_wal_mode_and_memory_is_left_alone(tmp_path):
    with Library(tmp_path / "l.sqlite") as library:
        assert library.journal_mode == "wal"
        assert library.conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    with Library(":memory:") as memory:
        assert not hasattr(memory, "journal_mode")  # nothing to switch


def test_a_reader_is_not_stopped_by_a_writer_in_the_middle_of_a_change(tmp_path):
    """The failure of a busy library: the overview's `SELECT COUNT(*)` raised "database is locked" while something was writing."""
    path = tmp_path / "l.sqlite"
    with Library(path) as writer:
        writer.conn.execute("BEGIN IMMEDIATE")
        writer.conn.execute("INSERT INTO meta(key, value) VALUES ('audit', '1')")  # not committed yet
        reader = Library(path, readonly=True)
        reader.conn.execute("PRAGMA busy_timeout = 200")  # it must not need to wait at all
        began = time.monotonic()
        assert reader.conn.execute("SELECT COUNT(*) FROM meta WHERE key = 'audit'").fetchone()[0] == 0  # the last committed state
        assert time.monotonic() - began < 0.15
        writer.conn.commit()
        assert reader.conn.execute("SELECT COUNT(*) FROM meta WHERE key = 'audit'").fetchone()[0] == 1
        reader.close()


def test_without_wal_the_same_reader_waits_and_fails_which_is_what_the_switch_is_for(tmp_path):
    path = tmp_path / "l.sqlite"
    with Library(path, wal=False) as writer:
        assert writer.journal_mode == "delete"
        writer.add_album(AlbumInfo("b", "1", "Un"))
        other = sqlite3.connect(path, timeout=0.2)  # a reader that holds the file while the writer wants to commit
        other.execute("BEGIN")
        other.execute("SELECT COUNT(*) FROM albums").fetchone()
        writer.conn.execute("BEGIN IMMEDIATE")
        writer.conn.execute("INSERT INTO meta(key, value) VALUES ('audit', '1')")
        writer.conn.execute("PRAGMA busy_timeout = 200")  # (30 s is what bdnex waits: the same failure, sooner)
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            writer.conn.commit()
        other.close()


def test_a_library_can_be_switched_back_and_a_clean_close_leaves_one_file(tmp_path):
    path = tmp_path / "l.sqlite"
    with Library(path) as library:
        library.add_album(AlbumInfo("b", "1", "Un"))
    assert not (tmp_path / "l.sqlite-wal").exists()  # the last connection to close folds the log into the file: a copy of it is whole
    with Library(path, wal=False) as library:
        assert library.journal_mode == "delete" and library.conn.execute("SELECT COUNT(*) FROM albums").fetchone()[0] == 1


def test_a_read_only_connection_opens_a_wal_library_that_nobody_else_holds(tmp_path):
    path = tmp_path / "l.sqlite"
    with Library(path) as library:
        library.add_album(AlbumInfo("b", "1", "Un"))
    with Library(path, readonly=True) as reader:  # the web page's way in, with no writer around
        assert reader.conn.execute("SELECT COUNT(*) FROM albums").fetchone()[0] == 1


def test_the_upgrade_copy_of_a_wal_library_is_whole(tmp_path):
    path = tmp_path / "l.sqlite"
    with Library(path) as library:
        library.add_album(AlbumInfo("b", "1", "Un"))
        copy = library.backup_to(tmp_path / "copy.sqlite")  # the log's content is in it too
    with sqlite3.connect(copy) as check:
        assert check.execute("SELECT COUNT(*) FROM albums").fetchone()[0] == 1


def test_the_setting_decides_the_mode_when_the_library_is_opened_from_a_configuration(tmp_path):
    from bdnex.config import build_settings

    def settings(wal):
        return build_settings({"config_version": 2, "collection_path": str(tmp_path / "c"), "library": str(tmp_path / "l.sqlite"), "library_wal": wal})[0]

    with Library.for_settings(settings(True)) as library:
        assert library.journal_mode == "wal"
    with Library.for_settings(settings(False)) as library:  # a network share: the file is switched back at the next open
        assert library.journal_mode == "delete"
    with Library.for_settings(settings(True)):
        pass  # back to WAL, which a read-only connection then finds already in the file
    with Library.for_settings(settings(False), readonly=True) as reader:  # a reader never changes the mode, whatever the setting says
        assert reader.conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


@pytest.mark.parametrize("version, affected", [
    ((3, 46, 1), True), ((3, 51, 2), True), ((3, 50, 6), True), ((3, 44, 5), True), ((3, 7, 0), True),
    ((3, 51, 3), False), ((3, 53, 0), False), ((3, 55, 0), False), ((3, 50, 7), False), ((3, 44, 6), False), ((3, 6, 0), False),
])
def test_which_sqlite_versions_have_the_wal_reset_bug(version, affected):
    """From 3.7.0 to 3.51.2, fixed in 3.51.3 and later and backported to 3.50.7 and 3.44.6 (https://sqlite.org/news.html)."""
    assert real_check(version) is affected


def test_a_sqlite_with_the_bug_keeps_the_library_in_the_rollback_journal_and_says_so_once(tmp_path, monkeypatch, capsys):
    from bdnex.library import database

    monkeypatch.setattr(database, "sqlite_has_wal_reset_bug", lambda version=None: True)
    monkeypatch.setattr(database, "_WAL_BUG_SAID", False)
    with Library(tmp_path / "l.sqlite") as library:  # wal=True is the default
        assert library.journal_mode == "delete" and library.conn.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    with Library(tmp_path / "other.sqlite") as library:
        assert library.journal_mode == "delete"
    said = capsys.readouterr().err
    assert said.count("has a bug that can corrupt a library in write-ahead-log mode") == 1  # once per process, not per library


def test_a_library_already_in_wal_mode_is_switched_back_when_the_sqlite_has_the_bug(tmp_path, monkeypatch):
    from bdnex.library import database

    with Library(tmp_path / "l.sqlite") as library:
        assert library.journal_mode == "wal"
    monkeypatch.setattr(database, "sqlite_has_wal_reset_bug", lambda version=None: True)
    monkeypatch.setattr(database, "_WAL_BUG_SAID", True)
    with Library(tmp_path / "l.sqlite") as library:
        assert library.journal_mode == "delete"  # the bug is in WAL mode only
