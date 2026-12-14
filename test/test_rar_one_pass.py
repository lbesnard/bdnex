"""A RAR is read in one run of `unrar p`, not one process per page (in a solid RAR each page-by-page run unpacks everything before it again)."""
import shutil
import subprocess

import pytest

from bdnex import rartool
from bdnex.organizer import archive
from helpers import rar4

pytestmark = pytest.mark.skipif(shutil.which("unrar") is None, reason="needs the unrar program")

PAGES = [("01.jpg", b"a" * 5000), ("02.jpg", b"b" * 7000), ("03.jpg", b"c" * 3000)]


def make(tmp_path, blob=None, name="book.cbr"):
    path = tmp_path / name
    path.write_bytes(blob if blob is not None else rar4(PAGES))
    return str(path)


def test_every_page_comes_out_of_one_process_and_is_the_same_as_page_by_page(tmp_path, monkeypatch):
    path = make(tmp_path)
    slow = archive._read_rar(path)  # (the way it was: rarfile, a process per page)
    runs = []
    real = subprocess.Popen
    monkeypatch.setattr(rartool.subprocess, "Popen", lambda *a, **k: runs.append(a[0]) or real(*a, **k))
    opened = []
    real_open = rartool._Reader.open
    monkeypatch.setattr(rartool._Reader, "open", lambda self, *a, **k: opened.append(a) or real_open(self, *a, **k))
    fast = archive._read_rar(path)
    assert [(e.name, e.data) for e in fast[0]] == [(n, d) for n, d in PAGES] == [(e.name, e.data) for e in slow[0]]
    assert len(runs) == 1 and runs[0][1] == "p"  # one `unrar p`
    assert opened == []  # no page was asked for one by one


def test_a_page_whose_checksum_differs_switches_it_off_and_the_rest_is_left_to_the_old_way(tmp_path):
    whole = rar4(PAGES)
    flipped = bytearray(whole)
    flipped[len(whole) - 3000 - 7 - 500] ^= 0xFF  # inside the second page
    with rartool.RarFile(make(tmp_path, bytes(flipped))) as rf, rartool.OnePass(rf.filename, rf.infolist()) as stream:
        infos = [i for i in rf.infolist() if not i.is_dir()]
        assert stream.take(infos[0]) == PAGES[0][1]
        assert stream.take(infos[1]) is None  # never a wrong page
        assert stream.take(infos[2]) is None  # and the stream is not trusted again


def test_pages_asked_out_of_order_are_not_taken_from_the_stream(tmp_path):
    with rartool.RarFile(make(tmp_path)) as rf, rartool.OnePass(rf.filename, rf.infolist()) as stream:
        infos = [i for i in rf.infolist() if not i.is_dir()]
        assert stream.take(infos[1]) is None
        assert stream.take(infos[0]) is None  # (the stream was dropped: it cannot be rewound)


def test_a_header_with_no_checksum_is_not_trusted(tmp_path):
    with rartool.RarFile(make(tmp_path)) as rf:
        infos = rf.infolist()
        for info in infos:
            info.CRC = None
        with rartool.OnePass(rf.filename, infos) as stream:
            assert stream.take(infos[0]) is None


def test_closing_early_stops_the_process(tmp_path):
    with rartool.RarFile(make(tmp_path)) as rf:
        stream = rartool.OnePass(rf.filename, rf.infolist())
        process = stream._process
        assert process is not None
        stream.take(rf.infolist()[0])
        stream.close()
        assert process.poll() is not None
