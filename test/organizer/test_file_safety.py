"""Filesystem failures must leave the original comic and its library record intact."""

import errno
import hashlib
import os
import signal
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from bdnex import fileops
from bdnex.library import Library
from bdnex.organizer.organizer import FAILED, WRITE, WRITTEN, Organizer
from organizer.test_organizer import add_oneshot, registered, settings_for


@pytest.fixture
def lib():
    with Library(":memory:") as library:
        yield library


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def assert_preserved(lib, row, digest, root, *, temporary=()):
    assert sha256(row["path"]) == digest
    assert lib.get_file(row["path"]) == row
    assert [file["path"] for file in lib.query([], files=True)] == [row["path"]]
    assert lib.batches() == []
    assert lib.trash_entries() == []
    assert not any(path.is_file() for path in settings_for(root).trash_path.rglob("*"))
    assert set(root.rglob(f"*{fileops.TMP_SUFFIX}")) == set(temporary)


def test_full_disk_while_flushing_a_verified_cbz_leaves_the_original(lib, make_cbz, tmp_path, monkeypatch):
    path = make_cbz()
    digest = sha256(path)
    row = registered(lib, path, add_oneshot(lib))
    fsync = os.fsync
    faults = []

    def disk_full(fd):
        opened = os.fstat(fd)
        for temp in tmp_path.glob(f"*{fileops.TMP_SUFFIX}"):
            if os.path.samestat(opened, temp.stat()):
                with zipfile.ZipFile(temp) as archive:
                    assert archive.testzip() is None
                    assert "ComicInfo.xml" in archive.namelist()
                faults.append(temp)
                raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
        return fsync(fd)

    monkeypatch.setattr(os, "fsync", disk_full)
    (result,) = Organizer(lib, settings_for(tmp_path)).run([row], WRITE)

    assert len(faults) == 1
    assert_preserved(lib, row, digest, tmp_path)
    assert result.outcome == FAILED and "disk is full" in result.note


def fail_zip_write(monkeypatch, member=None):
    """Leave a partial member in the temporary ZIP before reporting a full disk."""
    write = zipfile._ZipWriteFile.write
    faults = []

    def disk_full(handle, data):
        path = Path(handle._fileobj.name)
        if not faults and path.name.endswith(fileops.TMP_SUFFIX) and (member is None or handle._zinfo.filename == member):
            write(handle, data[:len(data) // 2])
            faults.append(path)
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC), path)
        return write(handle, data)

    monkeypatch.setattr(zipfile._ZipWriteFile, "write", disk_full)
    return faults


@pytest.mark.parametrize("stage", ["write", "replace"])
def test_full_disk_while_writing_cbz_tags(lib, make_cbz, tmp_path, monkeypatch, stage):
    path = make_cbz()
    digest = sha256(path)
    row = registered(lib, path, add_oneshot(lib))

    if stage == "write":
        faults = fail_zip_write(monkeypatch, "ComicInfo.xml")
    else:
        faults = []
        replace = os.replace

        def disk_full(src, dest, **kwargs):
            if dest == path and src.endswith(fileops.TMP_SUFFIX):
                with zipfile.ZipFile(src) as archive:
                    assert archive.testzip() is None
                    assert "ComicInfo.xml" in archive.namelist()
                faults.append(Path(src))
                raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC), dest)
            return replace(src, dest, **kwargs)

        monkeypatch.setattr(os, "replace", disk_full)

    (result,) = Organizer(lib, settings_for(tmp_path)).run([row], WRITE)

    assert len(faults) == 1
    assert result.outcome == FAILED and "disk is full" in result.note
    assert_preserved(lib, row, digest, tmp_path)


def test_full_disk_while_rebuilding_a_cbz_during_repair(lib, make_damaged_cbz, tmp_path, monkeypatch):
    path, _ = make_damaged_cbz()
    digest = sha256(path)
    row = registered(lib, path, add_oneshot(lib))
    assert row["corrupted"]
    faults = fail_zip_write(monkeypatch)

    (result,) = Organizer(lib, settings_for(tmp_path)).run([row], WRITE, repair=True)

    assert len(faults) == 1
    assert result.outcome == FAILED and os.strerror(errno.ENOSPC) in result.note
    assert_preserved(lib, row, digest, tmp_path)


def test_write_detects_a_cbz_truncated_after_registration(lib, make_cbz, tmp_path):
    path = Path(make_cbz())
    row = registered(lib, str(path), add_oneshot(lib))
    assert not row["corrupted"]
    path.write_bytes(path.read_bytes()[:-22])
    digest = sha256(path)

    (result,) = Organizer(lib, settings_for(tmp_path)).run([row], WRITE)

    assert result.outcome == FAILED and result.damaged
    assert_preserved(lib, {**row, "corrupted": 1}, digest, tmp_path)


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX process signals")
@pytest.mark.parametrize("signal_name", ["SIGINT", "SIGKILL"])
def test_process_interrupted_before_cbz_replace(tmp_path, make_cbz, signal_name):
    signum = getattr(signal, signal_name)
    path = make_cbz()
    digest = sha256(path)
    db = tmp_path / "test.sqlite"
    with Library(str(db)) as library:
        row = registered(library, path, add_oneshot(library))

    child = subprocess.run(
        [sys.executable, "-c", """
import os
import sys
import zipfile

from bdnex.config import build_settings
from bdnex.fileops import TMP_SUFFIX
from bdnex.library import Library
from bdnex.organizer.organizer import WRITE, Organizer

db, path, signum = sys.argv[1:]
replace = os.replace

def interrupt(src, dest, **kwargs):
    if dest == path and src.endswith(TMP_SUFFIX):
        with zipfile.ZipFile(src) as archive:
            assert archive.testzip() is None and "ComicInfo.xml" in archive.namelist()
        print(src, flush=True)
        os.kill(os.getpid(), int(signum))
    return replace(src, dest, **kwargs)

os.replace = interrupt
with Library(db) as library:
    Organizer(library, build_settings({})[0]).run([library.get_file(path)], WRITE)
""", str(db), path, str(signum)],
        capture_output=True, text=True, timeout=30,
    )
    assert child.returncode == -signum, child.stderr
    temp = Path(child.stdout.strip())
    assert temp.parent == Path(path).parent and temp.name.endswith(fileops.TMP_SUFFIX)
    with Library(str(db)) as library:
        # SIGKILL prevents the cleanup handler from running.
        assert_preserved(library, row, digest, tmp_path, temporary=[temp] if signum == signal.SIGKILL else [])


def test_writing_tags_replaces_only_the_named_hard_link(lib, make_cbz, tmp_path):
    path = Path(make_cbz())
    alias = path.with_name("second-link.cbz")
    alias.hardlink_to(path)
    inode = path.stat().st_ino
    digest = sha256(path)
    row = registered(lib, str(path), add_oneshot(lib))

    (result,) = Organizer(lib, settings_for(tmp_path)).run([row], WRITE)

    assert result.outcome == WRITTEN
    assert path.stat().st_ino != inode == alias.stat().st_ino
    assert sha256(alias) == digest
    with zipfile.ZipFile(alias) as old, zipfile.ZipFile(path) as new:
        assert set(new.namelist()) == set(old.namelist()) | {"ComicInfo.xml"}
        assert all(new.read(name) == old.read(name) for name in old.namelist())
    updated = lib.get_file(str(path))
    assert updated["has_metadata"] and updated["written_at"]
    assert not list(tmp_path.rglob(f"*{fileops.TMP_SUFFIX}"))
