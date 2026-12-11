"""``bdnex/fileops.py``: the rules it keeps, and that nothing else moves or deletes files on its own."""

import ast
import errno
import os
from pathlib import Path

import pytest

import bdnex
from bdnex import fileops
from bdnex.config import build_settings

# ------------------------------------------------------- nothing goes around it
RISKY = {"os": {"remove", "unlink", "rename", "renames", "replace", "rmdir", "removedirs", "truncate", "link"},
         "shutil": {"move", "copy", "copy2", "copyfile", "copytree", "rmtree"}}
RISKY_METHODS = {"unlink", "rmdir", "rename", "write_bytes"}  # of a `Path`; `.replace(x)` with one argument is `Path.replace` too

# The other places that do it, each only with files bdnex made for itself, and how many such calls they have. A comic is never
# one of them. A new call fails this test: if it can touch a user's file, use `bdnex.fileops`; if not, count it here.
OWN_FILES = {
    "config.py": (2, "the configuration file"),
    "api/auth.py": (1, "the login sessions"),
    "api/jobs.py": (1, "the list of past tasks"),
    "api/bdgest_api.py": (1, "a downloaded cover"),
    "importer/covers.py": (8, "the cover cache"),
    "library/filecovers.py": (3, "the thumbnails of the files"),
    "importer/session_covers.py": (1, "a cover that was fetched and is not wanted"),
    "importer/pipeline.py": (4, "the worker processes' own notes"),
    "importer/textmodel.py": (2, "the download of the language model"),
    "library/backup.py": (6, "the backups of the library"),
    "library/database.py": (3, "the copy of the library made before an upgrade"),
    "ui/edit_cmd.py": (1, "the temporary file of the editor"),
}


def _risky_calls(source: str) -> list[int]:
    """The lines of ``source`` that move, delete or write over a file by hand."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.module in RISKY:
            found.extend(node.lineno for name in node.names if name.name in RISKY[node.module])
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        name, owner = node.func.attr, node.func.value
        module = owner.id if isinstance(owner, ast.Name) else None
        if module in RISKY:
            if name in RISKY[module]:
                found.append(node.lineno)
        elif module != "fileops" and (name in RISKY_METHODS or (name == "replace" and len(node.args) == 1 and not node.keywords)):
            found.append(node.lineno)
    return found


def test_only_fileops_moves_or_deletes_files():
    package = Path(bdnex.__file__).parent
    found = {}
    for path in package.rglob("*.py"):
        name = path.relative_to(package).as_posix()
        if name != "fileops.py" and (lines := _risky_calls(path.read_text(encoding="utf-8"))):
            found[name] = lines
    unexpected = {name: lines for name, lines in found.items() if len(lines) != OWN_FILES.get(name, (0,))[0]}
    assert not unexpected, ("these move, delete or write over files without `bdnex.fileops` (module: line numbers). A user's file goes through "
                            f"fileops; a file bdnex made for itself is counted in OWN_FILES: {unexpected}")
    assert set(OWN_FILES) <= set(found), f"no longer needed in OWN_FILES: {set(OWN_FILES) - set(found)}"


@pytest.mark.parametrize("code", ["import os\nos.remove(p)", "import os\nos.replace(a, b)", "import shutil\nshutil.move(a, b)",
                                  "from os import unlink", "p.unlink()", "p.rename(q)", "p.replace(q)", "p.write_bytes(b'')"])
def test_the_check_sees_each_way_of_doing_it(code):
    assert _risky_calls(code)


@pytest.mark.parametrize("code", ["text.replace('a', 'b')", "when.replace(tzinfo=None)", "fileops.move(a, b)", "os.stat(p)", "items.remove(x)"])
def test_the_check_leaves_the_rest_alone(code):
    assert not _risky_calls(code)


# ------------------------------------------------------------------ its rules
def file(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def settings_with_a_copy_source(tmp_path):
    (tmp_path / "nas").mkdir()
    return build_settings({"config_version": 2, "collection_path": str(tmp_path / "library"),
                           "import": {"sources": [{"path": str(tmp_path / "nas"), "mode": "copy"}]}})[0]


def written(text):
    return lambda tmp: Path(tmp).write_text(text)


@pytest.mark.parametrize("operation", ["move", "copy", "build"])
def test_nothing_is_written_over_unless_asked(tmp_path, operation):
    source, there = file(tmp_path / "a.cbz", "new"), file(tmp_path / "b.cbz", "precious")
    call = {"move": lambda **kw: fileops.move(source, there, **kw), "copy": lambda **kw: fileops.copy(source, there, **kw),
            "build": lambda **kw: fileops.build(there, written("new"), **kw)}[operation]
    with pytest.raises(FileExistsError):
        call()
    assert there.read_text() == "precious" and source.read_text() == "new"
    call(replace=True)
    assert there.read_text() == "new"
    assert source.exists() == (operation != "move")


@pytest.mark.parametrize("operation", ["move", "copy", "build"])
def test_a_name_taken_at_the_last_moment_is_not_written_over(tmp_path, monkeypatch, operation):
    """Another process puts a file there between the look and the write."""
    source, there = file(tmp_path / "a.cbz", "new"), tmp_path / "b.cbz"
    real = fileops._into_place

    def someone_else_first(ready, dest, replace):
        there.write_text("theirs")
        return real(ready, dest, replace)

    monkeypatch.setattr(fileops, "_into_place", someone_else_first)
    with pytest.raises(FileExistsError):
        if operation == "build":
            fileops.build(there, written("new"))
        else:
            getattr(fileops, operation)(source, there)
    assert there.read_text() == "theirs" and source.read_text() == "new"
    assert sorted(os.listdir(tmp_path)) == ["a.cbz", "b.cbz"]  # no temporary file left


def test_a_taken_name_gets_the_next_number(tmp_path):
    file(tmp_path / "out" / "a.cbz", "one")
    assert fileops.copy_to_free_name(file(tmp_path / "x.cbz", "two"), tmp_path / "out" / "a.cbz").name == "a (2).cbz"
    assert fileops.move_to_free_name(file(tmp_path / "y.cbz", "three"), tmp_path / "out" / "a.cbz").name == "a (3).cbz"
    assert fileops.claim(tmp_path / "out" / "a.cbz").name == "a (4).cbz"
    assert (tmp_path / "out" / "a.cbz").read_text() == "one"


@pytest.mark.parametrize("operation", [
    lambda inside, outside, s: fileops.move(inside, outside, settings=s),
    lambda inside, outside, s: fileops.move(outside, inside.with_name("new.cbz"), settings=s),
    lambda inside, outside, s: fileops.copy(outside, inside.with_name("new.cbz"), settings=s),
    lambda inside, outside, s: fileops.build(inside, written("x"), settings=s, replace=True),
    lambda inside, outside, s: fileops.delete(inside, settings=s)], ids=["move out", "move in", "copy in", "rewrite", "delete"])
def test_a_read_only_source_is_never_changed(tmp_path, operation):
    settings = settings_with_a_copy_source(tmp_path)
    inside, outside = file(tmp_path / "nas" / "a.cbz", "original"), file(tmp_path / "b.cbz", "other")
    with pytest.raises(fileops.ReadOnlyError):
        operation(inside, outside, settings)
    assert inside.read_text() == "original" and os.listdir(tmp_path / "nas") == ["a.cbz"] and outside.exists()


def test_a_read_only_source_can_be_copied_from_and_cleared_when_asked_by_name(tmp_path):
    settings = settings_with_a_copy_source(tmp_path)
    inside = file(tmp_path / "nas" / "a.cbz", "original")
    fileops.copy(inside, tmp_path / "library" / "a.cbz", settings=settings)
    fileops.move(inside, tmp_path / "trash" / "a.cbz", settings=settings, in_source=True)
    assert not inside.exists() and (tmp_path / "library" / "a.cbz").read_text() == "original"


@pytest.mark.parametrize("operation", ["copy", "move"])
def test_a_copy_needs_room(tmp_path, monkeypatch, operation):
    settings = build_settings({"config_version": 2, "collection_path": str(tmp_path)})[0]
    source = file(tmp_path / "a.cbz", "x")
    monkeypatch.setattr(fileops, "free_space", lambda path: 1024)
    monkeypatch.setattr(fileops, "_same_device", lambda a, b: False)
    with pytest.raises(OSError) as err:
        getattr(fileops, operation)(source, tmp_path / "out" / "a.cbz", settings=settings)
    assert err.value.errno == errno.ENOSPC and source.exists() and not os.listdir(tmp_path / "out")


def test_a_rename_on_one_disk_needs_none(tmp_path, monkeypatch):
    settings = build_settings({"config_version": 2, "collection_path": str(tmp_path)})[0]
    monkeypatch.setattr(fileops, "free_space", lambda path: 0)
    fileops.move(file(tmp_path / "a.cbz", "x"), tmp_path / "out" / "a.cbz", settings=settings)
    assert (tmp_path / "out" / "a.cbz").read_text() == "x"


def test_a_build_that_fails_leaves_the_file_that_was_there(tmp_path):
    there = file(tmp_path / "a.cbz", "good")

    def breaks(tmp):
        Path(tmp).write_text("half")
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        fileops.build(there, breaks, replace=True)
    assert there.read_text() == "good" and os.listdir(tmp_path) == ["a.cbz"]


def test_a_move_that_fails_gives_the_name_back(tmp_path, monkeypatch):
    source = file(tmp_path / "a.cbz", "x")

    def fails(a, b):
        raise PermissionError("no")

    monkeypatch.setattr(os, "replace", fails)
    with pytest.raises(PermissionError):
        fileops.move(source, tmp_path / "b.cbz")
    assert os.listdir(tmp_path) == ["a.cbz"]


def test_only_empty_folders_go_and_never_the_one_to_stop_at(tmp_path):
    deep = tmp_path / "root" / "a" / "b"
    deep.mkdir(parents=True)
    file(deep / ".DS_Store", "")
    assert fileops.remove_empty_folders(deep, stop=tmp_path / "root") == [str(deep), str(deep.parent)]
    assert (tmp_path / "root").is_dir()
    kept = file(tmp_path / "root" / "c" / "comic.cbz", "x")
    assert fileops.remove_empty_folders(kept.parent, stop=tmp_path / "root") == [] and kept.exists()


@pytest.mark.parametrize("spare_bytes, fits", [(0, True), (-1, False)])
def test_the_room_asked_for_is_the_file_and_the_margin_in_mebibytes(tmp_path, monkeypatch, spare_bytes, fits):
    settings = build_settings({"config_version": 2, "collection_path": str(tmp_path), "write": {"min_free_space": 3}})[0]
    source = file(tmp_path / "a.cbz", "x" * 100)
    monkeypatch.setattr(fileops, "free_space", lambda path: 100 + 3 * 1024 * 1024 + spare_bytes)
    if fits:
        fileops.copy(source, tmp_path / "b.cbz", settings=settings)
    else:
        with pytest.raises(OSError, match="not enough free space"):
            fileops.copy(source, tmp_path / "b.cbz", settings=settings)
    assert (tmp_path / "b.cbz").exists() == fits


def test_the_free_space_of_a_folder_that_is_not_there_yet_is_its_disk_s(tmp_path, monkeypatch):
    asked = []
    monkeypatch.setattr(fileops.shutil, "disk_usage", lambda path: asked.append(path) or type("Usage", (), {"free": 7})())
    assert fileops.free_space(tmp_path / "not" / "yet") == 7 and asked == [str(tmp_path)]
