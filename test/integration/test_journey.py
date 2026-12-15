"""The real ``bdnex`` command, run as a program on a generated library of CBZ, CBR and PDF files: preview, write, move, again.

Unit tests call functions with fakes. This one starts the program, the way a person does, and then checks what is left on the disk and
in the database: nothing lost, nothing half written, every file where the library says, previews that change nothing.
"""

import hashlib
import os
import sqlite3
import subprocess
import sys
import zipfile

import pytest
import world as worlds

from bdnex.library.hashing import file_md5
from bdnex.organizer import comicinfo

N_FILES = sum(worlds.SERIES.values()) + len(worlds.ONE_SHOTS)


def run(world, *args):
    return subprocess.run([sys.executable, "-m", "bdnex", *args], env=world.env, capture_output=True, text=True, timeout=300, cwd=world.root)


def tree(world):
    """Every file under the collection: its path (relative) and a hash of its bytes."""
    found = {}
    for folder, _, names in os.walk(world.comics):
        for name in names:
            path = os.path.join(folder, name)
            with open(path, "rb") as fh:
                found[os.path.relpath(path, world.comics)] = hashlib.md5(fh.read()).hexdigest()
    return found


def rows(world, sql):
    con = sqlite3.connect(f"file:{world.library}?mode=ro", uri=True)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def library_files(world):
    """``[(path on disk, format, md5 in the library, album)]``"""
    out = []
    for path, fmt, md5, series, volume, title, year in rows(
            world, "SELECT f.path, f.format, f.md5, s.name, a.volume, a.title, a.year FROM files f JOIN albums a ON a.id = f.album_id "
                   "LEFT JOIN series s ON s.id = a.series_id"):
        out.append((path if os.path.isabs(path) else os.path.join(world.comics, path), fmt, md5, series, volume, title, year))
    return out


@pytest.fixture(scope="module")
def journey(tmp_path_factory):
    world = worlds.build(tmp_path_factory.mktemp("world"))
    seen = {"world": world, "start": tree(world), "run": {}, "tree": {}}
    for name, args in (("stats", ("stats",)), ("check_first", ("check",)),
                       ("write_preview", ("write", "-n")), ("move_preview", ("move", "-n")),
                       ("repair_preview", ("repair", "-n")), ("convert_preview", ("convert", "-n")),
                       ("write", ("write", "--force")), ("move", ("move", "--force")),
                       ("write_again", ("write", "--force")), ("move_again", ("move", "--force")),
                       ("check_last", ("check",)), ("ls", ("ls", "--json"))):
        seen["run"][name] = run(world, *args)
        seen["tree"][name] = tree(world)
    return seen


def test_no_command_crashes(journey):
    for name, done in journey["run"].items():
        text = done.stdout + done.stderr
        assert "Traceback" not in text, f"{name}: {text[-800:]}"
        assert done.returncode in ((0, 1) if name.startswith("check") else (0,)), f"{name} exited {done.returncode}: {text[-800:]}"


def test_a_preview_changes_nothing_on_the_disk(journey):
    for name in ("stats", "check_first", "write_preview", "move_preview", "repair_preview", "convert_preview"):
        assert journey["tree"][name] == journey["start"], f"`{name}` changed a file"


def test_the_library_was_built_with_the_three_formats_and_keeps_every_file(journey):
    world = journey["world"]
    assert sorted(set(world.files.values())) == ["cbr", "cbz", "pdf"]  # the library was built with all three
    assert len(library_files(world)) == N_FILES


def test_write_gives_every_file_the_data_of_its_album(journey):
    world = journey["world"]
    assert "17 written" in journey["run"]["write"].stdout
    for path, fmt, md5, series, volume, title, year in library_files(world):
        assert os.path.exists(path), path
        if fmt == "pdf":  # a PDF is converted too: its pages are the CBZ's
            raise AssertionError(f"{path} is still a PDF in the library after a conversion")
        with zipfile.ZipFile(path) as archive:
            fields = comicinfo.parse_xml(archive.read("ComicInfo.xml"))
            assert len([n for n in archive.namelist() if n.endswith(".png")]) == 3  # no page lost in the conversion
        assert fields.get("Title") == title and fields.get("Year") == str(year), path
        if series:
            assert fields.get("Series") == series and fields.get("Number") == str(volume), path
        assert file_md5(path) == md5, f"the library's checksum of {path} is not the file's"


def test_move_puts_every_file_where_the_template_says_and_the_library_follows(journey):
    world = journey["world"]
    assert "17 moved" in journey["run"]["move"].stdout
    paths = [p for p, *_ in library_files(world)]
    assert len(set(paths)) == N_FILES and all(os.path.exists(p) for p in paths)
    for path, _, _, series, *_ in library_files(world):
        relative = os.path.relpath(path, world.comics)
        assert relative.startswith(os.path.join("Series", series) if series else "OneShot"), relative
        assert "_to sort" not in relative


def test_the_originals_of_converted_files_are_kept_untouched(journey):
    """`--force` never deletes unless asked: the CBR and PDF originals stay where they were, byte for byte."""
    world = journey["world"]
    left = {p: h for p, h in journey["tree"]["move_again"].items() if p.startswith("_to sort")}
    assert len(left) == sum(1 for f in world.files.values() if f != "cbz")
    assert all(journey["start"][p] == h for p, h in left.items())


def test_doing_it_again_changes_nothing(journey):
    assert journey["tree"]["write_again"] == journey["tree"]["move"]
    assert journey["tree"]["move_again"] == journey["tree"]["move"]
    assert "17 unchanged" in journey["run"]["write_again"].stdout


def test_the_database_is_whole_and_no_half_written_file_is_left(journey):
    world = journey["world"]
    assert rows(world, "PRAGMA integrity_check") == [("ok",)] and rows(world, "PRAGMA foreign_key_check") == []
    assert rows(world, "SELECT COUNT(*) FROM files") == [(N_FILES,)] and rows(world, "SELECT COUNT(*) FROM albums") == [(N_FILES,)]
    for path in journey["tree"]["move_again"]:
        assert os.path.splitext(path)[1] in (".cbz", ".cbr", ".pdf") and not os.path.basename(path).startswith("."), path


def test_check_after_the_run_only_has_the_known_notes(journey):
    """The notes of a library nobody backed up, whose originals were kept, and whose undo journal points at files that `move` moved since
    (it is the same on the released 0.40.0). Anything else would be new."""
    headings = [line for line in journey["run"]["check_last"].stdout.splitlines() if line.startswith("●")]
    assert len(headings) == 3, headings
    assert any("no backup" in h for h in headings) and any("not in the library" in h for h in headings) and any("undo journal" in h for h in headings)


def test_ls_lists_every_album_once(journey):
    import json

    albums = json.loads(journey["run"]["ls"].stdout)
    assert len(albums) == N_FILES and len({a["title"] for a in albums}) == N_FILES
