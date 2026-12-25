"""Going back to a copy of the library: only a good, listed copy; the library as it was is copied first; nothing changes when anything is wrong."""
import gzip
import io
import sqlite3

import pytest

from bdnex.config import build_settings
from bdnex.library import Library, backup
from bdnex.ui import backup_cmd


@pytest.fixture
def env(tmp_path, monkeypatch):
    settings = build_settings({"config_version": 2, "library": str(tmp_path / "lib.sqlite"), "collection_path": str(tmp_path)})[0]
    Library.for_settings(settings).close()
    _mark(settings, "then")
    clock = iter(f"20261201-0000{n:02d}" for n in range(60))
    real = backup.time.strftime
    monkeypatch.setattr(backup.time, "strftime", lambda f, *a: next(clock) if f == "%Y%m%d-%H%M%S" else real(f, *a))  # (two copies in a second share a name)
    first = backup.make(settings)
    assert first.ok, first.message
    _mark(settings, "now")
    return settings, backup.folder_of(settings), "bdnex-20261201-000000.sqlite.gz"


def _mark(settings, value):
    conn = sqlite3.connect(str(settings.library_path))
    with conn:
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('test.mark', ?)", (value,))
    conn.close()


def _read(path):
    conn = sqlite3.connect(str(path))
    try:
        return conn.execute("SELECT value FROM meta WHERE key = 'test.mark'").fetchone()[0]
    finally:
        conn.close()


def test_the_library_comes_back_as_the_copy_has_it_and_what_it_held_is_copied_first(env, tmp_path):
    settings, folder, name = env
    reader = sqlite3.connect(str(settings.library_path))  # someone has the library open (the web page)
    result = backup.restore(settings, name)
    assert result.ok, result.message
    assert _read(settings.library_path) == "then"
    assert reader.execute("SELECT value FROM meta WHERE key = 'test.mark'").fetchone()[0] == "then"  # and sees it: the file was not swapped under it
    reader.close()
    safety = tmp_path / "safety.sqlite"
    safety.write_bytes(gzip.decompress(open(result.path, "rb").read()))
    assert _read(safety) == "now" and name in result.message and result.path.split("/")[-1] in result.message
    assert not list(folder.glob("*.tmp*"))


@pytest.mark.parametrize("content, why", [
    (b"not a gzip file", "cannot be read"),
    (gzip.compress(b"not a database" * 100, mtime=0), "cannot be read"),
    (gzip.compress(b"", mtime=0), "not a bdnex library"),
], ids=["not gzip", "not a database", "empty"])  # (gzip writes the time in its header: without both, parallel workers name the tests differently)
def test_a_copy_that_is_no_good_changes_nothing(env, content, why):
    settings, folder, _ = env
    (folder / "bdnex-20260101-000000.sqlite.gz").write_bytes(content)
    before = len(backup.copies(folder))
    result = backup.restore(settings, "bdnex-20260101-000000.sqlite.gz")
    assert not result.ok and why in result.message and "as it was" in result.message
    assert _read(settings.library_path) == "now" and len(backup.copies(folder)) == before and not list(folder.glob("*.tmp*"))


def test_a_copy_from_a_newer_bdnex_is_refused(env, tmp_path):
    settings, folder, name = env
    raw = tmp_path / "newer.sqlite"
    raw.write_bytes(gzip.decompress((folder / name).read_bytes()))
    conn = sqlite3.connect(str(raw))
    conn.execute("PRAGMA user_version = 9999")
    conn.close()
    (folder / name).write_bytes(gzip.compress(raw.read_bytes()))
    result = backup.restore(settings, name)
    assert not result.ok and "newer bdnex" in result.message and _read(settings.library_path) == "now"


def test_when_the_library_cannot_be_copied_first_it_is_not_touched(env, monkeypatch):
    settings, folder, name = env
    monkeypatch.setattr(backup, "make", lambda s, reason="": backup.Result(False, "no room"))
    result = backup.restore(settings, name)
    assert not result.ok and "no room" in result.message and _read(settings.library_path) == "now"


@pytest.mark.parametrize("name", ["nothing.sqlite.gz", "../lib.sqlite", ""])
def test_only_a_listed_copy_can_be_restored(env, name):
    settings, _, _ = env
    result = backup.restore(settings, name)
    assert not result.ok and "no backup named" in result.message and _read(settings.library_path) == "now"


@pytest.mark.parametrize("answer, expected", [(False, "now"), (True, "then")])
def test_the_command_asks_before_it_restores(env, monkeypatch, answer, expected):
    settings, _, name = env
    monkeypatch.setattr(backup_cmd.context, "settings", lambda *a, **k: settings)
    monkeypatch.setattr("bdnex.ui.prompts.InquirerPrompter.confirm", lambda self, message, default=False: answer)
    assert backup_cmd.run(["--restore", name], out=io.StringIO()) == 0
    assert _read(settings.library_path) == expected


# ------------------------------------------------------------------ found by mutation testing: a backup that runs meanwhile
def test_nothing_is_restored_while_a_backup_runs(env, monkeypatch):
    settings, folder, name = env
    real = backup.make

    def then_another_starts(*args, **kwargs):  # the safety copy is made, then a backup of another process takes the lock
        result = real(*args, **kwargs)
        held.append(backup._single_flight(folder))
        assert held[0].__enter__() is True
        return result

    held = []
    monkeypatch.setattr(backup, "make", then_another_starts)
    try:
        result = backup.restore(settings, name)
    finally:
        held[0].__exit__(None, None, None)
    assert not result.ok and "a backup is running" in result.message
    assert _read(settings.library_path) == "now"  # the library is as it was
