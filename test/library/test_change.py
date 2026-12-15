"""``Library.change()``: writes that belong together are saved together or not at all. And only the library writes to its database."""

import ast
import os
import re
import sqlite3
from pathlib import Path

import pytest

import bdnex
from bdnex import trash
from bdnex.config import build_settings
from bdnex.library import AlbumInfo, Library, dupes
from bdnex.organizer.organizer import FAILED, MOVE, Organizer


@pytest.fixture
def library(tmp_path):
    with Library(tmp_path / "library.sqlite") as opened:
        yield opened


def saved(library, sql="SELECT COUNT(*) FROM albums"):
    """What another program sees: only what is committed."""
    other = sqlite3.connect(library.path)
    try:
        return other.execute(sql).fetchone()[0]
    finally:
        other.close()


def album(library, number):
    return library.add_album(AlbumInfo("bedetheque", str(number), f"Album {number}"))


def test_nothing_is_saved_before_the_end(library):
    with library.change():
        album(library, 1)  # (a method with its own `with conn:`, which would have committed)
        album(library, 2)
        assert saved(library) == 0
    assert saved(library) == 2 and not library.in_change


def test_an_error_takes_all_of_it_back(library):
    album(library, 0)
    with pytest.raises(KeyboardInterrupt):
        with library.change():
            album(library, 1)
            album(library, 2)
            raise KeyboardInterrupt
    assert saved(library) == 1 and not library.in_change
    album(library, 3)  # and the library goes on as before
    assert saved(library) == 2


def test_a_part_that_fails_and_is_caught_takes_only_itself_back(library):
    with library.change():
        album(library, 1)
        with pytest.raises(sqlite3.IntegrityError):
            with library.change():
                album(library, 2)
                library.conn.execute("INSERT INTO meta(key, value) VALUES ('a', '1')")
                library.conn.execute("INSERT INTO meta(key, value) VALUES ('a', '2')")
        album(library, 3)
    assert saved(library) == 2


def test_outside_a_change_each_write_is_saved_at_once(library):
    album(library, 1)
    assert saved(library) == 1


def files_of_one_album(library, make_cbz, count=2):
    number = album(library, 1)
    paths = [make_cbz(f"{n}.cbz", pages=n + 1) for n in range(count)]
    for n, path in enumerate(paths):
        library.add_file(path, number)
        library.set_file_fields(path, spare=int(n > 0))
    return paths


def test_the_main_file_is_never_changed_half_way(library, make_cbz, monkeypatch):
    first, second = files_of_one_album(library, make_cbz)
    real, calls = Library.set_file_fields, []

    def dies_at_the_second(self, *args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise sqlite3.OperationalError("disk full")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Library, "set_file_fields", dies_at_the_second)
    rows = [library.file_by_id(library.get_file(path)["id"]) for path in (first, second)]
    choices = {rows[0]["id"]: {"action": "spare"}, rows[1]["id"]: {"action": "keep"}}
    with pytest.raises(sqlite3.OperationalError):
        dupes.apply(library, build_settings({"config_version": 2, "collection_path": str(Path(library.path).parent)})[0], rows, choices, dupes.key_of(rows))
    assert saved(library, "SELECT COUNT(*) FROM files WHERE spare = 0") == 1
    assert not library.get_file(first)["spare"]  # still the one


def test_a_move_whose_record_fails_leaves_no_half_record(library, tmp_path, make_cbz, monkeypatch):
    """The path was saved, then the undo journal could not be: a file moved that `undo` knew nothing of."""
    settings = build_settings({"config_version": 2, "collection_path": str(tmp_path / "comics")})[0]
    path = make_cbz("a.cbz")
    library.add_file(path, album(library, 1))
    monkeypatch.setattr(Library, "record_move", lambda *a: (_ for _ in ()).throw(sqlite3.OperationalError("disk full")))
    result, = Organizer(library, settings, force=True).run(library.query([], files=True), MOVE)
    assert result.outcome == FAILED and "disk full" in result.note
    assert library.get_file(path) is not None  # not half updated: the record is as it was


def test_the_trash_refuses_to_run_inside_a_change(library, tmp_path, make_cbz):
    """It writes its record before it moves the file; inside a change the record would not be saved yet."""
    settings = build_settings({"config_version": 2, "collection_path": str(tmp_path / "comics")})[0]
    path = make_cbz("a.cbz")
    library.add_file(path)
    with pytest.raises(RuntimeError, match="inside `library.change"):
        with library.change():
            trash.move_to_trash(library, settings, path, "x")
    assert os.path.exists(path) and library.trash_entries() == []


# ---------------------------------------------------- only the library writes
WRITES = re.compile(r"^\s*(INSERT(\s+OR\s+\w+)?\s+INTO|REPLACE\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM|(CREATE|DROP|ALTER)\s+(TABLE|INDEX|TRIGGER))\b")  # (as SQL is written here: in capitals)


def _breaks_the_rule(source: str) -> list[int]:
    """The lines that hold SQL that writes, open a database, or commit by hand."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and WRITES.match(node.value):
            found.append(node.lineno)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            owner = node.func.value
            if node.func.attr == "connect" and isinstance(owner, ast.Name) and owner.id == "sqlite3":
                found.append(node.lineno)
            if node.func.attr in ("commit", "executescript"):
                found.append(node.lineno)
    return found


def test_only_the_library_writes_to_the_database():
    package = Path(bdnex.__file__).parent
    found = {path.relative_to(package).as_posix(): lines for path in package.rglob("*.py")
             if path.relative_to(package).parts[0] != "library" and (lines := _breaks_the_rule(path.read_text(encoding="utf-8")))}
    assert not found, f"SQL that writes belongs in a method of `bdnex/library/` (module: line numbers): {found}"


@pytest.mark.parametrize("code", ["c.execute('UPDATE files SET path = ?')", "c.execute(' DELETE FROM x')", "c.execute(f'INSERT OR REPLACE INTO {t}')",
                                  "c.execute('INSERT INTO x VALUES (1)')", "sqlite3.connect(p)", "library.conn.commit()"])
def test_the_check_sees_each_way_of_doing_it(code):
    assert _breaks_the_rule(code)


@pytest.mark.parametrize("code", ["c.execute('SELECT * FROM files')", "print('Update the settings')", "help = 'delete from the trash'.title"])
def test_the_check_leaves_reading_and_prose_alone(code):
    assert not _breaks_the_rule(code)
