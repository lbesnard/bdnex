"""A page the first RAR program cannot read is not a damaged page until the other programs fail on it too."""

import shutil
import sys

import pytest
import rarfile

from bdnex import rartool
from bdnex.library import scan
from test_quality import rar4

PAGES = [("01.jpg", b"a" * 5000), ("02.jpg", b"b" * 7000), ("03.jpg", b"c" * 3000)]


@pytest.fixture
def cbr(tmp_path):
    path = tmp_path / "x.cbr"
    path.write_bytes(rar4(PAGES))
    return str(path)


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(rartool, "_worked", [])


def first_program_fails(monkeypatch, only="02.jpg"):
    """What `unar` does on some RAR 5 files: the stream ends early (512 KiB in life, a few bytes here)."""
    real_read, real_open = rarfile.RarFile.read, rarfile.RarFile.open

    class Cut:
        def __init__(self, inner):
            self.inner, self.left = inner, 10

        def read(self, n=-1):
            if self.left <= 0:
                raise rarfile.BadRarFile("Failed the read enough data: req=7000 got=10")
            data = self.inner.read(min(self.left, n if n and n > 0 else self.left))
            self.left -= len(data)
            return data

        def close(self):
            self.inner.close()

    def read(self, name, pwd=None):
        if getattr(name, "filename", name) == only:
            raise rarfile.BadRarFile("Failed the read enough data: req=7000 got=10")
        return real_read(self, name, pwd)

    def opened(self, name, mode="r", pwd=None):
        inner = real_open(self, name, mode, pwd)
        return Cut(inner) if getattr(name, "filename", name) == only else inner

    monkeypatch.setattr(rarfile.RarFile, "read", read)
    monkeypatch.setattr(rarfile.RarFile, "open", opened)


def fake_program(monkeypatch, data):
    code = "import sys; sys.stdout.buffer.write(%r)" % data
    monkeypatch.setattr(rartool, "_commands", lambda path, names: [("fake", [sys.executable, "-c", code])])


@pytest.mark.skipif(not any(shutil.which(p) for p in ("unrar", "bsdtar", "7z", "7zz")), reason="needs a program that reads RAR")
def test_a_page_the_first_program_cannot_read_is_read_by_another_one(cbr, monkeypatch):
    first_program_fails(monkeypatch)
    with rartool.RarFile(cbr) as rf:
        assert rf.read("02.jpg") == PAGES[1][1]
        with rf.open(rf.getinfo("02.jpg")) as page:  # a stream that stops after 10 bytes goes on where it was
            assert page.read(4) + page.read(100) + page.read(-1) == PAGES[1][1][:4 + 100] + PAGES[1][1][104:]
        assert rf.read("01.jpg") == PAGES[0][1]  # the others are read as before


def test_what_the_other_program_prints_is_checked_before_it_is_believed(cbr, monkeypatch):
    first_program_fails(monkeypatch)
    with rartool.RarFile(cbr) as rf:
        fake_program(monkeypatch, b"b" * 7000)
        assert rf.read("02.jpg") == b"b" * 7000
        fake_program(monkeypatch, b"x" * 7000)  # the right size, the wrong checksum
        with pytest.raises(rarfile.BadRarFile):
            rf.read("02.jpg")
        fake_program(monkeypatch, b"b" * 6999)  # cut short
        with pytest.raises(rarfile.BadRarFile):
            rf.read("02.jpg")
        monkeypatch.setattr(rartool, "_commands", lambda path, names: [])  # no other program: the first one's error stays
        with pytest.raises(rarfile.BadRarFile, match="read enough data"):
            rf.read("02.jpg")


def test_the_program_that_worked_is_tried_first_next_time(monkeypatch, cbr):
    first_program_fails(monkeypatch)
    fake_program(monkeypatch, b"b" * 7000)
    with rartool.RarFile(cbr) as rf:
        rf.read("02.jpg")
    assert rartool._worked == ["fake"]


@pytest.mark.skipif(not any(shutil.which(p) for p in ("unrar", "bsdtar", "7z", "7zz")), reason="needs a program that reads RAR")
def test_a_file_the_first_program_cannot_read_is_not_called_damaged(cbr, monkeypatch):
    """The web app's image reads RAR with `unar`, which cuts some pages short: the file was reported as damaged ("page 051.jpg can not be read")."""
    monkeypatch.setattr(scan, "_unrar_test", lambda path: None)  # no `unrar t` here: the pages are read one by one
    first_program_fails(monkeypatch)
    info = scan.inspect_file(cbr)
    assert not info.corrupted and info.page_count == 3


def test_a_page_every_program_fails_on_is_still_a_damaged_file(cbr, monkeypatch):
    monkeypatch.setattr(scan, "_unrar_test", lambda path: None)
    first_program_fails(monkeypatch)
    monkeypatch.setattr(rartool, "_commands", lambda path, names: [])
    info = scan.inspect_file(cbr)
    assert info.corrupted and "02.jpg" in info.problem


def test_the_program_that_worked_last_comes_first(monkeypatch):
    monkeypatch.setattr(rartool.shutil, "which", lambda program: "/bin/" + program)
    assert [p for p, _ in rartool._commands("a.cbr", ["x"])] == ["unrar", "bsdtar", "7z", "7zz"]
    monkeypatch.setattr(rartool, "_worked", ["bsdtar"])
    assert [p for p, _ in rartool._commands("a.cbr", ["x"])][0] == "bsdtar"
    assert len(rartool._commands("a.cbr", ["x", "y"])) == 8  # each name the page may go by, for each program


class Info:
    def __init__(self, size, crc=None, name="p.jpg"):
        self.file_size, self.CRC, self.filename, self.orig_filename = size, crc, name, name


def test_a_page_with_no_stored_checksum_needs_a_program_that_says_it_worked(monkeypatch):
    code = "import sys; sys.stdout.buffer.write(b'b' * 10); sys.exit(%d)"
    for exit_code, expected in ((0, b"b" * 10), (2, None)):
        monkeypatch.setattr(rartool, "_commands", lambda path, names, c=code % exit_code: [("fake", [sys.executable, "-c", c])])
        assert rartool.read_with_other_tool("a.cbr", Info(10)) == expected


def test_a_page_too_big_to_hold_a_second_time_is_not_read_again(monkeypatch):
    fake_program(monkeypatch, b"b" * 10)
    assert rartool.read_with_other_tool("a.cbr", Info(10)) == b"b" * 10
    monkeypatch.setattr(rartool, "FALLBACK_MAX", 9)
    assert rartool.read_with_other_tool("a.cbr", Info(10)) is None
