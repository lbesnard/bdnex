"""Copies of the library file: made while others write, checked before they are kept, pruned by age, never at the cost of a good one."""

import gzip
import os
import sqlite3
import time

import pytest

from bdnex.api.backup_keeper import BackupKeeper
from bdnex.config import build_settings
from bdnex.library import AlbumInfo, Library, backup


@pytest.fixture(autouse=True)
def backups_on(monkeypatch):
    monkeypatch.delenv(backup.DISABLE_ENV, raising=False)
    monkeypatch.setattr(backup, "MIN_SIZE", 1)  # a test library is small


@pytest.fixture
def settings(tmp_path):
    return build_settings({"config_version": 2, "library": str(tmp_path / "lib" / "bdnex.sqlite"), "collection_path": str(tmp_path / "comics")})[0]


@pytest.fixture
def library(settings, monkeypatch):
    monkeypatch.setenv(backup.DISABLE_ENV, "1")  # making the library must not make its first backup
    with Library.for_settings(settings) as lib:
        for n in range(30):
            lib.add_album(AlbumInfo("bedetheque", str(n), f"Album {n}", language="fr"))
    monkeypatch.delenv(backup.DISABLE_ENV)
    return str(settings.library_path)


def age(path, hours):
    old = time.time() - hours * 3600
    os.utime(path, (old, old))


def rows(copy):
    plain = copy.with_suffix("")
    plain.write_bytes(gzip.open(copy).read())
    try:
        db = sqlite3.connect(plain)
        return db.execute("SELECT count(*) FROM albums").fetchone()[0], db.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        plain.unlink()


def test_a_copy_is_a_gzip_of_a_library_that_checks_out(settings, library):
    result = backup.make(settings)
    assert result.ok and result.path.endswith(".sqlite.gz")
    copy = backup.copies(backup.folder_of(settings))[0]
    assert rows(copy) == (30, "ok")
    assert os.path.dirname(result.path) == str(backup.folder_of(settings)) and str(backup.folder_of(settings)).endswith("lib/backups")
    assert sorted(p.name for p in backup.folder_of(settings).iterdir() if p.name.startswith(".") is False)[0].startswith("bdnex-")  # no `.tmp` / `.part` left


def test_a_copy_is_made_while_the_library_is_being_written(settings, library):
    writer = sqlite3.connect(library)
    writer.execute("BEGIN IMMEDIATE")  # a writer holds the library open
    writer.execute("UPDATE albums SET title = 'changed' WHERE id = 1")
    try:
        assert backup.make(settings).ok
    finally:
        writer.rollback()
        writer.close()


def test_a_library_that_cannot_be_read_whole_is_said_and_no_good_copy_is_touched(settings, library):
    good = backup.make(settings)
    assert good.ok
    time.sleep(1.1)
    with open(library, "r+b") as file:  # damage: garbage over a page in the middle of the file
        size = os.path.getsize(library)
        file.seek(size // 2)
        file.write(b"\xff" * 8192)
    bad = backup.make(settings)
    assert not bad.ok and "may be damaged" in bad.message
    assert "quick_check" in bad.message or "malformed" in bad.message  # the copy is weighed, not only made
    folder = backup.folder_of(settings)
    assert [p.name for p in backup.copies(folder)] == [os.path.basename(good.path)]  # the good one stays, nothing partial beside it
    assert not [p for p in folder.iterdir() if p.name.endswith((".tmp", ".part")) and p.name != backup.STATE + ".tmp"]
    assert "may be damaged" in backup.read_state(folder)["error"]


def test_old_copies_go_but_the_newest_two_always_stay(settings, library):
    folder = backup.folder_of(settings)
    folder.mkdir(parents=True)
    for index, hours in enumerate((10, 30, 60, 100, 150, 200)):
        path = folder / f"{backup.PREFIX}2026010{index}-000000{backup.SUFFIX}"
        path.write_bytes(b"x")
        age(path, hours)
    gone = backup.prune(folder, keep_days=4)
    assert sorted(p.name[len(backup.PREFIX):][:8] for p in gone) == ["20260103", "20260104", "20260105"]  # older than 4 days (96 h) and not among the newest two
    assert len(backup.copies(folder)) == 3
    for path in backup.copies(folder):
        age(path, 24 * 30)  # a month away: still the newest two stay
    backup.prune(folder, keep_days=4)
    assert len(backup.copies(folder)) == backup.MIN_KEPT


def test_not_enough_room_makes_no_copy_and_says_why(settings, library, monkeypatch):
    monkeypatch.setattr(backup.shutil, "disk_usage", lambda p: type("U", (), {"free": 1024})())
    result = backup.make(settings)
    assert not result.ok and "not enough room" in result.message
    assert backup.copies(backup.folder_of(settings)) == []


def test_it_is_due_when_there_is_none_then_only_after_the_period_and_a_change(settings, library):
    assert backup.due(settings) == "no backup yet"
    assert backup.make(settings).ok
    assert backup.due(settings) is None                                   # just made
    folder = backup.folder_of(settings)
    for path in backup.copies(folder):
        age(path, 9)
    state = backup.read_state(folder)
    state["attempt"] -= 9 * 3600
    backup._write_state(folder, state)
    assert backup.due(settings) is None                                   # 9 hours old but the library did not change
    with sqlite3.connect(library) as db:
        db.execute("UPDATE albums SET title = 'edited' WHERE id = 1")
    assert backup.due(settings) == "the library changed since the last backup"
    settings.backup.enabled = False
    assert backup.due(settings) is None


def test_a_failed_try_is_not_repeated_before_the_period_is_over(settings, library, monkeypatch):
    monkeypatch.setattr(backup.shutil, "disk_usage", lambda p: type("U", (), {"free": 1024})())
    assert not backup.make(settings).ok
    assert backup.due(settings) is None  # a full disk must not be tried every ten minutes
    state = backup.read_state(backup.folder_of(settings))
    state["attempt"] -= 9 * 3600
    backup._write_state(backup.folder_of(settings), state)
    assert backup.due(settings) == "no backup yet"


def test_only_one_copy_runs_at_a_time(settings, library):
    folder = backup.folder_of(settings)
    with backup._single_flight(folder) as first:
        assert first
        other = backup.make(settings)
        assert other.ok and other.skipped and "another backup" in other.message
    assert backup.copies(folder) == []


def test_a_command_makes_the_first_backup_and_only_the_first(settings, library):
    said = []
    first = backup.ensure_first(settings, said.append)
    assert first and first.ok and len(backup.copies(backup.folder_of(settings))) == 1
    assert said and "no backup of your library yet" in said[0]
    assert backup.ensure_first(settings, said.append) is None  # there is one now
    settings.backup.enabled = False
    for path in backup.copies(backup.folder_of(settings)):
        path.unlink()
    assert backup.ensure_first(settings) is None


def test_opening_the_library_for_a_command_makes_the_first_backup(settings, library):
    Library.for_settings(settings).close()
    assert len(backup.copies(backup.folder_of(settings))) == 1
    Library.for_settings(settings, readonly=True).close()
    Library.for_settings(settings).close()
    assert len(backup.copies(backup.folder_of(settings))) == 1  # not again; a read-only open never starts one


def test_a_new_small_library_is_not_backed_up(settings, library, monkeypatch):
    monkeypatch.setattr(backup, "MIN_SIZE", 10 ** 9)
    assert backup.due(settings) is None and backup.ensure_first(settings) is None


def test_the_server_keeper_makes_a_copy_when_one_is_due_and_survives_a_failure(settings, library, monkeypatch):
    keeper = BackupKeeper(settings, wait=lambda seconds: False)
    assert keeper.look().ok and len(backup.copies(backup.folder_of(settings))) == 1
    assert keeper.look() is None  # nothing due now
    monkeypatch.setattr(backup, "due", lambda s: (_ for _ in ()).throw(RuntimeError("boom")))
    calls = iter([False, False, True])
    BackupKeeper(settings, wait=lambda seconds: next(calls)).run()  # two failing looks, then asked to stop: it did not die


def test_the_backup_command_makes_and_lists(settings, library, monkeypatch, tmp_path):
    import io

    from bdnex.ui import backup_cmd

    conf = tmp_path / "bdnex.yaml"
    conf.write_text(f"config_version: 2\nlibrary: {settings.library_path}\ncollection_path: {tmp_path / 'comics'}\n")
    monkeypatch.setenv("BDNEX_CONFIG", str(conf))
    out = io.StringIO()
    assert backup_cmd.run([], out=out) == 0 and "bdnex-" in out.getvalue()
    out = io.StringIO()
    assert backup_cmd.run(["--list"], out=out) == 0 and "1 copy(ies)" in out.getvalue() and ".sqlite.gz" in out.getvalue()


def test_check_says_when_there_is_no_backup_or_the_last_try_failed(settings, library):
    from bdnex.library.health import check

    with Library.for_settings(settings, readonly=True) as lib:
        assert [f.problem for f in check(lib, settings) if f.key == "backup"] == ["the library has no backup"]
    assert backup.make(settings).ok
    with Library.for_settings(settings, readonly=True) as lib:
        assert not [f for f in check(lib, settings) if f.key == "backup"]
    state = backup.read_state(backup.folder_of(settings))
    state["error"] = "the library cannot be copied whole (x): it may be damaged"
    backup._write_state(backup.folder_of(settings), state)
    with Library.for_settings(settings, readonly=True) as lib:
        found = [f for f in check(lib, settings) if f.key == "backup"]
    assert found and "failed" in found[0].problem and "damaged" in found[0].items[0]


def test_the_folder_can_be_chosen_and_leftovers_of_an_interrupted_copy_go(settings, library, tmp_path):
    settings.backup.folder = str(tmp_path / "elsewhere")
    folder = backup.folder_of(settings)
    assert folder == tmp_path / "elsewhere"
    folder.mkdir()
    stale, fresh = folder / "bdnex-old.sqlite.gz.part", folder / "bdnex-new.sqlite.tmp"
    stale.write_bytes(b"x")
    fresh.write_bytes(b"x")
    age(stale, 5)
    assert backup.make(settings).ok
    assert not stale.exists() and fresh.exists()  # an hour old and more is a leftover; a copy in the making is left alone
    assert len(backup.copies(folder)) == 1 and not backup.folder_of(settings).parent.joinpath("backups").exists()


def test_a_command_does_not_retry_a_failed_first_backup_at_every_start(settings, library, monkeypatch):
    monkeypatch.setattr(backup.shutil, "disk_usage", lambda p: type("U", (), {"free": 1024})())
    said = []
    assert backup.ensure_first(settings, said.append).ok is False and any("BACKUP FAILED" in line for line in said)
    said.clear()
    assert backup.ensure_first(settings, said.append) is None and said == []  # said once; the period must pass first


def test_no_library_no_backup(settings):
    result = backup.make(settings)
    assert result.skipped and "no library" in result.message


def test_a_recent_copy_is_enough_even_when_the_library_changed_and_the_last_try_is_not_known(settings, library):
    """The state file can be lost (a copy made by hand, a folder brought back): the age of the newest copy is what counts. Found by mutation testing."""
    assert backup.make(settings).ok
    folder = backup.folder_of(settings)
    (folder / backup.STATE).unlink()
    with Library.for_settings(settings) as lib:
        lib.add_album(AlbumInfo("bedetheque", "new", "A new one"))
    assert backup.due(settings) is None
    age(backup.copies(folder)[0], settings.backup.every_hours + 1)
    assert backup.due(settings) == "the library changed since the last backup"
