"""`tools/salvage_library.py`: what can still be read of a library with damaged pages goes into a clean file (checked on a library damaged on purpose)."""
import importlib.util
import io
import sqlite3
from pathlib import Path

from bdnex.library import AlbumInfo, Library, SeriesInfo

TOOL = Path(__file__).resolve().parents[1] / "tools" / "salvage_library.py"


def load():
    spec = importlib.util.spec_from_file_location("salvage_library", TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def damaged_library(tmp_path, make_cbz, where="middle"):
    """A real bdnex library with 20 files and 20,000 marks, then two leaf pages of the marks table and one of its index zeroed (what `quick_check`
    calls ``btreeInitPage() returns error code 11``). Returns (path, how many marks the zeroed table pages held)."""
    path = tmp_path / "bdnex.sqlite"
    with Library(path, wal=False) as library:
        album = library.add_album(AlbumInfo("bedetheque", "1", "Un", series=SeriesInfo("bedetheque", "9", "Serie"), volume=1))
        for n in range(20):
            library.add_file(make_cbz(f"f{n}.cbz", pages=2), album)
        ids = [r[0] for r in library.conn.execute("SELECT id FROM files")]
        library.conn.executemany("INSERT INTO file_attrs(file_id, key, value) VALUES (?, ?, 'x')", [(i, f"mark{n:04d}") for i in ids for n in range(1000)])
        library.conn.execute("INSERT INTO meta(key, value) VALUES ('keep', 'me')")
        library.conn.commit()
    import shutil

    shutil.copy(path, tmp_path / "backup.sqlite")  # what a backup made before the damage would hold
    conn = sqlite3.connect(path)
    size = conn.execute("PRAGMA page_size").fetchone()[0]
    table = [(r[0], r[1]) for r in conn.execute("SELECT pageno, ncell FROM dbstat WHERE name = 'file_attrs' AND pagetype = 'leaf' ORDER BY pageno")]
    index = [r[0] for r in conn.execute("SELECT pageno FROM dbstat WHERE name = 'sqlite_autoindex_file_attrs_1' AND pagetype = 'leaf' ORDER BY pageno")]
    conn.close()
    hit = {"middle": [table[len(table) // 3], table[2 * len(table) // 3]], "end": table[-2:], "start": table[:2]}[where]
    with open(path, "r+b") as file:
        for pageno in [hit[0][0], hit[1][0], index[len(index) // 2]]:
            file.seek((pageno - 1) * size)
            file.write(b"\x00" * size)
    return path, sum(ncell for _, ncell in hit)


def test_a_library_with_damaged_pages_is_copied_whole_but_for_what_the_damage_took(tmp_path, make_cbz):
    path, lost = damaged_library(tmp_path, make_cbz)
    check = sqlite3.connect(path).execute("PRAGMA quick_check").fetchone()[0]
    assert check != "ok"  # the damage is real
    out = io.StringIO()
    new = tmp_path / "clean.sqlite"
    assert load().salvage(str(path), str(new), set(), out=out) == 0
    conn = sqlite3.connect(new)
    assert conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    assert conn.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 20 and conn.execute("SELECT COUNT(*) FROM albums").fetchone()[0] == 1
    assert conn.execute("SELECT value FROM meta WHERE key = 'keep'").fetchone()[0] == "me"
    ids = [r[0] for r in conn.execute("SELECT id FROM files ORDER BY id")]
    have = set(conn.execute("SELECT file_id, key FROM file_attrs"))
    gone = [i * 1000 + n for i, fid in enumerate(ids) for n in range(1000) if (fid, f"mark{n:04d}") not in have]
    runs = 1 + sum(1 for a, b in zip(gone, gone[1:]) if b != a + 1)
    assert runs == 2 and lost <= len(gone) <= lost + 4  # exactly the rows of the two zeroed pages are gone, in two stretches: nothing next to them
    assert conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE name = 'idx_file_attrs_key'").fetchone()[0] == 1  # the damaged indexes are rebuilt
    assert conn.execute("PRAGMA user_version").fetchone()[0] == sqlite3.connect(path).execute("PRAGMA user_version").fetchone()[0]
    assert "file_attrs: damaged" in out.getvalue() and " lost" in out.getvalue() and "quick_check" in out.getvalue() and out.getvalue().rstrip().endswith("s")
    Library(new, wal=False).close()  # and bdnex opens it (no upgrade: the schema is the same)


def test_a_table_named_in_skip_is_not_copied_and_a_healthy_library_is_copied_as_it_is(tmp_path, make_cbz):
    path = tmp_path / "bdnex.sqlite"
    with Library(path, wal=False) as library:
        library.conn.execute("INSERT INTO meta(key, value) VALUES ('a', '1')")
        library.conn.commit()
    new = tmp_path / "clean.sqlite"
    assert load().salvage(str(path), str(new), {"undo_log"}, out=io.StringIO()) == 0
    conn = sqlite3.connect(new)
    assert conn.execute("SELECT value FROM meta WHERE key = 'a'").fetchone()[0] == "1" and conn.execute("SELECT COUNT(*) FROM undo_log").fetchone()[0] == 0


def test_the_damaged_file_is_never_changed_and_an_existing_target_is_refused(tmp_path, make_cbz):
    path, _ = damaged_library(tmp_path, make_cbz)
    before = path.read_bytes()
    new = tmp_path / "clean.sqlite"
    assert load().salvage(str(path), str(new), set(), out=io.StringIO()) == 0
    assert path.read_bytes() == before
    assert load().salvage(str(path), str(new), set(), out=io.StringIO()) == 2  # NEW exists: nothing is overwritten


def test_damage_at_the_end_or_at_the_start_of_a_table_is_crossed_at_once(tmp_path, make_cbz):
    """The newest rows are the last ones of a table, and the pages written last are the ones that are damaged: the walk must know it has reached the end
    (it once stepped through a range of 2**40 row numbers one failing read at a time)."""
    import time

    for where in ("end", "start"):
        folder = tmp_path / where
        folder.mkdir()
        path, lost = damaged_library(folder, make_cbz, where)
        began = time.monotonic()
        assert load().salvage(str(path), str(folder / "clean.sqlite"), set(), out=io.StringIO()) == 0
        assert time.monotonic() - began < 10, where
        conn = sqlite3.connect(folder / "clean.sqlite")
        count = conn.execute("SELECT COUNT(*) FROM file_attrs").fetchone()[0]
        assert 20000 - lost - 4 <= count <= 20000 - lost, (where, count, lost)  # what the two damaged pages held, and nothing else


def test_the_rows_a_backup_has_are_added_to_the_damaged_tables_and_never_replace_the_copys(tmp_path, make_cbz):
    import gzip
    import shutil

    path, lost = damaged_library(tmp_path, make_cbz, "end")  # the newest marks are the ones gone
    with open(tmp_path / "backup.sqlite", "rb") as plain, gzip.open(tmp_path / "backup.sqlite.gz", "wb") as packed:
        shutil.copyfileobj(plain, packed)
    out = io.StringIO()
    new = tmp_path / "clean.sqlite"
    assert load().salvage(str(path), str(new), set(), out=out, fill=str(tmp_path / "backup.sqlite.gz")) == 0  # (a .gz is unpacked, and the unpacked copy removed)
    assert not list(tmp_path.glob("*.fill.tmp"))
    conn = sqlite3.connect(new)
    assert conn.execute("SELECT COUNT(*) FROM file_attrs").fetchone()[0] == 20000  # every mark is back: the backup had them all
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == [] and conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    assert "file_attrs: " in out.getvalue() and "rows added from the backup" in out.getvalue() and "EVERYTHING ABOVE ROWID" in out.getvalue()
    # a mark the copy has, with another value than the backup's, stays as the copy has it
    new2 = tmp_path / "clean2.sqlite"
    other = sqlite3.connect(tmp_path / "backup.sqlite")
    other.execute("UPDATE file_attrs SET value = 'old'")
    other.commit()
    other.close()
    assert load().salvage(str(path), str(new2), set(), out=io.StringIO(), fill=str(tmp_path / "backup.sqlite")) == 0
    values = {r[0] for r in sqlite3.connect(new2).execute("SELECT value FROM file_attrs")}
    assert values == {"x", "old"}  # the salvaged rows keep their value, the added ones come with the backup's
