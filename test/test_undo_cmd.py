"""bdnex undo: a run is taken back (files renamed, tags written, a conversion)."""

import io
import os

from bdnex.library import browse, Library
from bdnex.config import load_config
from bdnex.ui import undo_cmd

from test_write_cmd import env, run  # noqa: F401  (the fixture and the runner of the write/move tests)


def undo(*argv):
    out = io.StringIO()
    code = undo_cmd.run(list(argv), out=out)
    return code, out.getvalue()


def test_nothing_to_list_before_any_move(env):
    code, text = undo()
    assert code == 0 and "No run has changed files yet" in text


def test_a_move_is_listed_and_undo_puts_the_file_back(env):
    tmp, files = env
    run("move", "--force", "volume:1")
    dest = tmp / "comics" / "Series" / "Nains" / "Nains - T01 - Redwin de la Forge.cbz"
    assert dest.exists() and not os.path.exists(files["a"])
    code, text = undo()
    assert "1 moved, 1 tagged" in text
    code, text = undo("last", "-n")
    assert "would take back" in text and dest.exists() and not os.path.exists(files["a"])  # a preview moves nothing
    code, text = undo("last")
    assert code == 0 and "2 change(s) taken back" in text
    assert os.path.exists(files["a"]) and not dest.exists()
    assert not (tmp / "comics" / "Series").exists()  # the folders the move had made are gone again
    with Library.for_settings(load_config().settings) as lib:
        assert lib.get_file(files["a"]) is not None and lib.get_file(str(dest)) is None
    assert "2 taken back" in undo()[1] and "nothing left" in undo()[1]
    assert "0 change(s) taken back" in undo("last")[1]  # nothing is moved twice


def test_a_copy_leaves_nothing_to_undo(env):
    tmp, files = env
    run("move", "--force", "--copy", "volume:2")
    assert "No run has changed files yet" in undo()[1]


def tags_of(path):
    import zipfile
    with zipfile.ZipFile(path) as zf:
        return zf.read("ComicInfo.xml") if "ComicInfo.xml" in zf.namelist() else None


def test_an_in_place_write_is_taken_back_tags_and_all(env):
    tmp, files = env
    before = tags_of(files["a"])
    run("write", "--force")
    written = tags_of(files["a"])
    assert written != before
    code, text = undo()
    assert "2 tagged" in text
    assert undo("last", "-n")[0] == 0 and tags_of(files["a"]) == written  # a preview changes nothing
    code, text = undo("last")
    assert code == 0 and "2 change(s) taken back" in text
    assert tags_of(files["a"]) == before  # the file has its old tags (or none) again
    with Library.for_settings(load_config().settings) as lib:
        assert lib.get_file(files["a"]) is not None
    assert "0 change(s) taken back" in undo("last")[1]


def test_tags_changed_since_are_left_alone(env):
    tmp, files = env
    run("write", "--force")
    import zipfile
    with zipfile.ZipFile(files["a"]) as zf:
        pages = {n: zf.read(n) for n in zf.namelist() if n != "ComicInfo.xml"}
    with zipfile.ZipFile(files["a"], "w") as zf:
        zf.writestr("ComicInfo.xml", b"<ComicInfo><Title>by hand</Title></ComicInfo>")
        for name, data in pages.items():
            zf.writestr(name, data)
    code, text = undo("last")
    assert code == 1 and "changed again since" in text and b"by hand" in tags_of(files["a"])


def test_undo_skips_what_changed_since(env):
    tmp, files = env
    run("move", "--force", "volume:1")
    dest = tmp / "comics" / "Series" / "Nains" / "Nains - T01 - Redwin de la Forge.cbz"
    open(files["a"], "wb").write(b"another file took the old place")
    code, text = undo("last")
    assert code == 1 and "taken by another file" in text and dest.exists()
    os.remove(files["a"])
    os.remove(dest)
    code, text = undo("last")
    assert "is gone" in text


def test_an_unknown_run_is_refused(env):
    code, text = undo("nope")
    assert code == 1


def test_undo_does_not_move_a_file_the_library_no_longer_knows_or_into_a_place_it_already_holds(env):
    tmp, files = env
    run("move", "--force", "volume:1")
    dest = tmp / "comics" / "Series" / "Nains" / "Nains - T01 - Redwin de la Forge.cbz"
    with Library.for_settings(load_config().settings) as lib:
        lib.remove_file(str(dest))  # forgotten since: moving it back would leave a file the library does not know
    code, text = undo("last")
    assert code == 1 and "no longer has" in text and dest.exists() and not os.path.exists(files["a"])
    with Library.for_settings(load_config().settings) as lib:
        lib.add_file(str(dest))
        lib.conn.execute("INSERT INTO files(path, md5, size, format) VALUES (?, 'stale', 1, 'cbz')", (lib._store(files["a"]),))  # a stale row
        lib.conn.commit()  # already holds the old path (the file itself is not there)
    code, text = undo("last")
    assert code == 1 and "already has a file at" in text and dest.exists()


def test_when_the_library_cannot_follow_the_file_goes_back_where_it_was(env, monkeypatch):
    tmp, files = env
    run("move", "--force", "volume:1")
    dest = tmp / "comics" / "Series" / "Nains" / "Nains - T01 - Redwin de la Forge.cbz"

    def broken(self, old, new):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(Library, "move_file", broken)
    code, text = undo("last")
    assert code == 1 and "could not follow" in text
    assert dest.exists() and not os.path.exists(files["a"])  # disk and library agree: the file is where the library has it
    with Library.for_settings(load_config().settings) as lib:
        assert lib.get_file(str(dest)) is not None
        assert not lib.conn.execute("SELECT 1 FROM operations WHERE kind = 'move' AND undone = 1").fetchone()


def test_a_conversion_is_taken_back_from_the_trash(env):
    import yaml
    from test_write_cmd import _add_pdf
    tmp, files = env
    pdf = _add_pdf(tmp)
    conf = tmp / "bdnex.yaml"
    settings = yaml.safe_load(conf.read_text())
    conf.write_text(yaml.safe_dump({**settings, "write": {"pdf": "tag", "delete_original": "yes", "use_trash": True}}))
    with Library.for_settings(load_config().settings) as lib:
        lib.log_import(pdf, "tagged", 77.0, lib.get_file(pdf)["album_id"])
    run("convert", "--force")
    cbz = tmp / "three.cbz"
    assert cbz.exists() and not os.path.exists(pdf)  # the original went to the trash
    assert "1 converted" in undo()[1]
    code, text = undo("last", "-n")
    assert "would take back" in text and cbz.exists() and not os.path.exists(pdf)
    code, text = undo("last")
    assert code == 0 and os.path.exists(pdf) and not cbz.exists()
    with Library.for_settings(load_config().settings) as lib:
        assert lib.get_file(pdf) is not None and lib.get_file(str(cbz)) is None
        assert not lib.conn.execute("SELECT 1 FROM trash").fetchall()  # nothing is left in the trash
        assert browse.import_score(lib, lib.get_file(pdf)["id"]) == 77.0  # and it has its import score again


def test_a_converted_original_that_left_the_trash_cannot_come_back(env):
    import yaml
    from test_write_cmd import _add_pdf
    tmp, files = env
    pdf = _add_pdf(tmp)
    conf = tmp / "bdnex.yaml"
    settings = yaml.safe_load(conf.read_text())
    conf.write_text(yaml.safe_dump({**settings, "write": {"pdf": "tag", "delete_original": "yes", "use_trash": True}}))
    run("convert", "--force")
    with Library.for_settings(load_config().settings) as lib:
        entry = lib.get_trash(1)["trash_path"]  # as the undo reads it: the same place it looks in
    os.remove(entry)
    code, text = undo("last")
    assert code == 1 and "no longer in the trash" in text and (tmp / "three.cbz").exists()


def test_a_move_that_did_not_rebuild_the_file_is_taken_back_too(env):
    """The tags were already written: the next `move` only moves the file (not rebuilt), and `undo` puts it back, tags and all."""
    tmp, files = env
    run("write", "--force", "volume:1")
    written = tags_of(files["a"])
    code, text = run("move", "--force", "volume:1")
    dest = tmp / "comics" / "Series" / "Nains" / "Nains - T01 - Redwin de la Forge.cbz"
    assert dest.exists() and tags_of(str(dest)) == written and "not rebuilt" in text
    code, text = undo("last")  # (the write and the move may share a batch: it is the place that is checked)
    assert code == 0 and os.path.exists(files["a"]) and not dest.exists()


def test_an_as_is_move_is_taken_back(env):
    tmp, files = env
    before = tags_of(files["a"])
    code, text = run("move", "--force", "--as-is", "volume:1")
    dest = tmp / "comics" / "Series" / "Nains" / "Nains - T01 - Redwin de la Forge.cbz"
    assert code == 0 and dest.exists() and tags_of(str(dest)) == before and "--as-is" in text  # no tags written
    assert undo("last")[0] == 0
    assert os.path.exists(files["a"]) and not dest.exists()
