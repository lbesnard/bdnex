"""bdnex update: read the files again after something else changed them."""

import io
import os
import zipfile

import pytest
import yaml

from bdnex.library import AlbumInfo, Library
from bdnex.ui import update_cmd


@pytest.fixture
def lib_path(tmp_path, monkeypatch, make_cbz):
    db = tmp_path / "lib.sqlite"
    conf = tmp_path / "bdnex.yaml"
    conf.write_text(yaml.safe_dump({"config_version": 2, "library": str(db)}))
    monkeypatch.setenv("BDNEX_CONFIG", str(conf))
    with Library(db) as lib:
        album = lib.add_album(AlbumInfo("bedetheque", "1", "Alpha", language="fr"))
        lib.add_file(make_cbz("alpha.cbz", pages=3), album)
        lib.add_file(make_cbz("bravo.cbz", pages=4), album)
    return db


def run(*argv):
    out = io.StringIO()
    return update_cmd.run(list(argv), out=out), out.getvalue()


def test_nothing_changed_reads_nothing(lib_path):
    code, text = run()
    assert code == 0 and "0 read" in text


def test_a_changed_file_is_read_again_and_keeps_its_album(lib_path, tmp_path):
    path = str(tmp_path / "alpha.cbz")
    with zipfile.ZipFile(path, "a") as archive:  # another tool added a page
        archive.writestr("page-99.jpg", b"x" * 50)
    code, text = run("-n")
    assert code == 0 and "would read" in text and "alpha.cbz" in text and "bravo.cbz" not in text
    with Library(lib_path) as lib:
        before = lib.get_file(path)
    code, text = run()
    assert code == 0 and "content changed" in text and "pages 3 -> 4" in text
    with Library(lib_path) as lib:
        after = lib.get_file(path)
    assert after["md5"] != before["md5"] and after["page_count"] == 4 and after["album_id"] == before["album_id"]


def test_all_reads_every_file_and_a_missing_file_is_listed(lib_path, tmp_path):
    os.remove(tmp_path / "bravo.cbz")
    code, text = run("--all")
    assert code == 0 and "1 missing" in text and "bravo.cbz" in text and "bdnex relocate --find" in text
    assert "1 read" in text  # alpha only


def test_it_says_how_many_are_valid_and_which_are_damaged(lib_path, tmp_path, capsys):
    """`4 read, 0 different` said nothing about the archives: a damaged one is named with its reason, and the counts split valid from damaged."""
    path = tmp_path / "bravo.cbz"
    data = bytearray(path.read_bytes())
    data[60] ^= 0xFF  # inside the first page's data: its checksum no longer matches
    path.write_bytes(bytes(data))
    code, text = run("--all")
    assert code == 0
    assert "1 valid" in text and "1 damaged" in text and "bravo.cbz" in text and "page" in text.split("damaged", 1)[1]
    assert "Reading 2 file(s)" in text
    assert "Reading" in capsys.readouterr().err  # the bar goes to the terminal, not to the report
    code, text = run("--all", "-n")
    assert "valid" not in text  # a preview reads nothing, so it counts nothing


def test_the_bar_stays_on_the_screen_when_it_is_done(lib_path, monkeypatch, capsys):
    """A short run drew the bar and wiped it at once: on a terminal the finished bar is kept, with the time it took."""
    from bdnex.ui import output

    monkeypatch.setattr(output.Bar, "__init__", (lambda orig: lambda self, *a, **k: orig(self, *a, **{**k, "tty": True}))(output.Bar.__init__))
    run("--all")
    err = capsys.readouterr().err
    assert "100%" in err.rsplit("\r", 1)[-1] and "done in" in err.rsplit("\r", 1)[-1]


def test_not_read_for_skips_what_was_read_lately_so_a_stopped_run_can_go_on(lib_path, tmp_path):
    """`--all` on thousands of files takes hours: what it already read (recorded one by one) is not read again after a Ctrl-C."""
    with Library(lib_path) as lib:
        lib.conn.execute("UPDATE files SET checked = datetime('now', '-11 hours') WHERE path LIKE '%alpha.cbz'")
        lib.conn.execute("UPDATE files SET checked = datetime('now', '-2 hours') WHERE path LIKE '%bravo.cbz'")
        lib.conn.commit()
    code, text = run("--all", "--not-read-for", "10h", "-n")
    assert code == 0 and "1 file(s) not read in the last 10h" in text and "alpha.cbz" in text and "bravo.cbz" not in text
    code, text = run("--all", "--not-read-for", "1h")
    assert "2 file(s) not read" in text and "2 read" in text
    code, text = run("--all", "--not-read-for", "1h")  # both were just read
    assert "0 file(s) not read" in text and "0 read" in text
    with pytest.raises(SystemExit):
        run("--not-read-for", "yesterday")


def test_a_long_list_is_looked_at_with_a_bar_before_the_reading(lib_path, tmp_path, monkeypatch, capsys):
    """With thousands of files on a slow disk the stat of each took a minute in silence: it says so and shows how far it is, results unchanged."""
    monkeypatch.setattr(update_cmd, "BAR_FROM", 2)
    os.remove(tmp_path / "bravo.cbz")
    code, text = run("--all")
    assert code == 0 and "Looking at 2 file(s)" in text and "1 missing" in text and "1 read" in text
    assert "Looking" in capsys.readouterr().err


def test_the_workers_are_started_with_the_library_closed(lib_path, monkeypatch):
    """A forked process must not inherit an open SQLite connection: the library is closed when the reading starts and open again to record it."""
    opened = []
    real_init, real_close = Library.__init__, Library.close

    def init(self, *a, **k):
        real_init(self, *a, **k)
        opened.append(self)

    def close(self):
        real_close(self)
        opened.remove(self)

    monkeypatch.setattr(Library, "__init__", init)
    monkeypatch.setattr(Library, "close", close)
    open_when_started = []
    real_analyse = update_cmd.analyse_many

    def analyse(paths, workers):
        for item in real_analyse(paths, workers):
            if not open_when_started:
                open_when_started.append(len(opened))  # the first result is there: the workers exist
            yield item

    monkeypatch.setattr(update_cmd, "analyse_many", analyse)
    code, text = run("--all", "--workers", "2")
    assert code == 0 and "2 read" in text and open_when_started == [0] and opened == []
    with Library(lib_path) as lib:  # and what was read is recorded
        assert lib.conn.execute("SELECT COUNT(*) FROM files WHERE checked IS NOT NULL").fetchone()[0] == 2


def test_a_comma_between_formats_is_or_so_the_task_can_check_cbz_and_cbr_together(lib_path):
    code, text = run("-n", "--all", "format:cbr", ",", "format:cbz")  # what the Tasks page builds for "CBZ and CBR files"
    assert code == 0 and "alpha.cbz" in text and "bravo.cbz" in text
    code, text = run("-n", "--all", "format:cbr")
    assert code == 0 and "alpha.cbz" not in text
