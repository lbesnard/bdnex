"""Files imported from outside the library folder: ask once, move, copy or leave (and place them later)."""

import io
import os
import shutil

import pytest
import yaml

from bdnex.importer.bedetheque import Bedetheque
from bdnex.library import Library
from bdnex.ui import import_cmd, init_cmd, ls_cmd, write_cmd
from helpers import ALBUM_URL, FakeWeb

NAME = "Nains - T01 - Redwin de la forge.cbz"
IN_TREE = os.path.join("Series", "Nains", "Nains - T01 - Redwin de la Forge.cbz")


@pytest.fixture
def world(tmp_path, monkeypatch, make_cbz):
    """A library folder, a download folder with one comic, and a config pointing at the first."""
    root, downloads = tmp_path / "comics", tmp_path / "downloads"
    root.mkdir()
    downloads.mkdir()

    def configure(**overrides):
        settings = {"config_version": 2, "collection_path": str(root), "library": str(tmp_path / "lib.sqlite"),
                    "import": {"auto": True}, "bedetheque": {"delay": [0, 0]}}
        for key, value in overrides.items():
            settings[key] = {**settings.get(key, {}), **value} if isinstance(value, dict) else value
        (tmp_path / "bdnex.yaml").write_text(yaml.safe_dump(settings))
        monkeypatch.setenv("BDNEX_CONFIG", str(tmp_path / "bdnex.yaml"))

    configure()
    web = FakeWeb()
    import bdnex.importer.bedetheque as plugin
    monkeypatch.setattr(plugin, "http_fetch", web)
    monkeypatch.setattr(plugin, "build_fetcher", lambda settings: web)
    original = Bedetheque.album_info
    monkeypatch.setattr(Bedetheque, "album_info", lambda self, url, recache=False: original(self, ALBUM_URL, recache))
    monkeypatch.setattr("bdnex.importer.bedetheque.bedetheque.uniform", lambda a, b: 0)
    monkeypatch.setattr("time.sleep", lambda s: None)
    assert init_cmd.run([], out=io.StringIO(), bar_stream=io.StringIO()) == 0
    comic = downloads / NAME
    shutil.copy(make_cbz("src.cbz"), comic)
    return root, downloads, str(comic), configure


def do(*argv):
    out = io.StringIO()
    return import_cmd.run(list(argv), out=out), out.getvalue()


def library(tmp_path):
    return Library(tmp_path / "lib.sqlite", root=tmp_path / "comics")


def test_without_a_terminal_files_from_elsewhere_are_left_and_remembered(world, tmp_path):
    root, downloads, comic, _ = world
    code, text = do(str(downloads))
    assert code == 0 and os.path.exists(comic) and not list(root.rglob("*.cbz"))
    assert "No terminal to ask on" in text and "bdnex move staged:true" in text
    with library(tmp_path) as lib:
        (staged,) = lib.staged_files()
        assert staged["path"] == comic and staged["origin"] == comic and staged["album_id"] is not None


def test_staged_files_can_be_listed_and_placed_later(world, tmp_path):
    root, downloads, comic, _ = world
    do(str(downloads))
    out = io.StringIO()
    assert ls_cmd.run(["--files", "staged:true"], out=out) == 0 and comic in out.getvalue()
    out = io.StringIO()
    assert write_cmd.run("move", ["staged:true", "--force"], out=out) == 0
    assert (root / IN_TREE).exists() and not os.path.exists(comic)
    with library(tmp_path) as lib:
        assert lib.staged_files() == [] and lib.get_file(str(root / IN_TREE)) is not None
    out = io.StringIO()
    ls_cmd.run(["--files", "staged:true"], out=out)
    assert out.getvalue() == ""


@pytest.mark.parametrize("setting, moved, original_stays", [("move", True, False), ("copy", True, True), ("leave", False, True)])
def test_the_outside_setting_decides_without_asking(world, tmp_path, setting, moved, original_stays):
    root, downloads, comic, configure = world
    configure(**{"import": {"outside": setting}})
    code, text = do(str(downloads))
    assert code == 0 and (root / IN_TREE).exists() == moved and os.path.exists(comic) == original_stays
    with library(tmp_path) as lib:
        assert bool(lib.staged_files()) == (setting == "leave")
        assert lib.get_file(str(root / IN_TREE) if moved else comic)["album_id"] is not None


def test_no_move_overrides_the_setting(world, tmp_path):
    root, downloads, comic, configure = world
    configure(**{"import": {"outside": "move"}})
    code, text = do("--no-move", str(downloads))
    assert code == 0 and os.path.exists(comic) and not list(root.rglob("*.cbz"))
    with library(tmp_path) as lib:
        assert len(lib.staged_files()) == 1


def test_move_and_copy_flags_override_the_setting(world, tmp_path):
    root, downloads, comic, configure = world
    configure(**{"import": {"outside": "leave"}})
    assert do("--move", str(downloads))[0] == 0 and (root / IN_TREE).exists() and not os.path.exists(comic)


def test_the_question_is_asked_once_for_all_the_files_and_the_answer_is_used(world, tmp_path, monkeypatch, make_cbz):
    root, downloads, comic, _ = world
    shutil.copy(make_cbz("other.cbz"), downloads / "Nains - T01 - Redwin de la forge (2).cbz")
    asked = []
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("bdnex.ui.prompts.InquirerPrompter.choose_placement",
                        lambda self, count, directory: asked.append((count, directory)) or "leave")
    monkeypatch.setattr("bdnex.ui.prompts.InquirerPrompter.resolve_duplicate", lambda self, c, w, r=None: "skip")
    code, text = do(str(downloads))
    assert len(asked) == 1 and asked[0][1] == str(root) and asked[0][0] >= 1 and os.path.exists(comic)


def test_the_answer_move_moves_them(world, tmp_path, monkeypatch):
    root, downloads, comic, _ = world
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("bdnex.ui.prompts.InquirerPrompter.choose_placement", lambda self, count, directory: "move")
    code, text = do(str(downloads))
    assert code == 0 and (root / IN_TREE).exists() and not os.path.exists(comic)


def test_files_already_in_the_library_folder_are_never_asked_about(world, tmp_path, monkeypatch):
    root, downloads, comic, _ = world
    inside = root / "mine" / NAME
    inside.parent.mkdir()
    shutil.move(comic, inside)
    asked = []
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("bdnex.ui.prompts.InquirerPrompter.choose_placement", lambda self, c, d: asked.append(1) or "move")
    code, text = do(str(root))
    assert code == 0 and asked == [] and inside.exists()
    with library(tmp_path) as lib:
        assert lib.staged_files() == [] and lib.get_file(str(inside)) is not None


def test_import_mode_from_the_configuration_applies_to_everything_and_asks_nothing(world, tmp_path):
    root, downloads, comic, configure = world
    configure(**{"import": {"mode": "move"}})
    code, text = do(str(downloads))
    assert code == 0 and (root / IN_TREE).exists() and "No terminal" not in text


def test_a_preview_moves_and_stages_nothing(world, tmp_path):
    root, downloads, comic, configure = world
    configure(**{"import": {"outside": "move"}})
    assert do("-n", str(downloads))[0] == 0 and os.path.exists(comic)
    assert not (tmp_path / "lib.sqlite").exists() or not library(tmp_path).staged_files()


def test_without_a_library_folder_nothing_is_outside(world, tmp_path):
    root, downloads, comic, configure = world
    (tmp_path / "bdnex.yaml").write_text(yaml.safe_dump({"config_version": 2, "library": str(tmp_path / "lib.sqlite"),
                                                         "import": {"auto": True}, "bedetheque": {"delay": [0, 0]}}))
    code, text = do(str(downloads))
    assert code == 0 and os.path.exists(comic) and "No terminal" not in text


def test_no_move_cannot_be_combined_with_move(world, capsys):
    root, downloads, comic, _ = world
    with pytest.raises(SystemExit):
        import_cmd.build_parser().parse_args(["--move", "--no-move", comic])


def test_without_a_path_the_library_folder_of_the_configuration_is_imported(world, tmp_path, capsys):
    root, downloads, comic, _ = world
    inside = root / "mine" / NAME
    inside.parent.mkdir()
    shutil.move(comic, inside)
    code, text = do()
    assert code == 0 and f"No folder given: importing your library folder, {root}" in capsys.readouterr().err
    assert "1 complete" in text
    with library(tmp_path) as lib:
        assert lib.get_file(str(inside))["album_id"] is not None


def test_a_download_folder_is_never_looked_at_unless_it_is_named(world, tmp_path):
    root, downloads, comic, _ = world  # the comic sits in the download folder, not in the library folder
    code, text = do()
    assert code == 0 and "0 file(s): nothing to do" in text
    with library(tmp_path) as lib:
        assert lib.get_file(comic) is None and os.path.exists(comic)


def test_fetch_alone_without_a_path_still_means_the_whole_library(world, tmp_path, capsys):
    root, downloads, comic, _ = world
    do("--match", "--auto=all", str(downloads))
    capsys.readouterr()
    code, text = do("--fetch")
    assert code == 0 and "No folder given" not in capsys.readouterr().err and "1 complete" in text


def _snapshot(*folders):
    """Every file under the folders: its bytes and its modification time, so any change shows."""
    import hashlib
    found = {}
    for folder in folders:
        for path in sorted(folder.rglob("*")):
            if path.is_file():
                found[str(path)] = (hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns)
    return found


def test_import_database_only_never_changes_a_comic_even_with_the_worst_settings(world, tmp_path):
    """`import --database-only` fills the library and touches no file: not even with `import.mode: move`,
    a copy source and `duplicates.action: replace` in the configuration, and an identical file twice."""
    root, downloads, comic, configure = world
    inside = root / "mine" / NAME
    inside.parent.mkdir()
    shutil.copy(comic, inside)  # the same bytes twice: a duplicate
    configure(**{"import": {"mode": "move", "outside": "move", "sources": [{"path": str(downloads), "mode": "move"}]},
                 "duplicates": {"action": "replace"}})
    before = _snapshot(root, downloads)
    code, _ = do("--database-only", "--auto=all", str(root), str(downloads))
    assert code == 0
    assert _snapshot(root, downloads) == before  # same files, same bytes, same times: nothing moved, written or trashed
    with library(tmp_path) as lib:
        assert lib.get_file(str(inside)) is not None or lib.get_file(comic) is not None  # the library learned of one; the twin is a skipped duplicate


def test_database_only_refuses_the_options_that_change_files(world, capsys):
    root, downloads, comic, _ = world
    for flag in ("--write", "--move", "--copy"):
        with pytest.raises(SystemExit):
            import_cmd.run(["--database-only", flag, comic], out=io.StringIO())


def _tree(*folders):
    """Every folder and file under the folders, with times: a rename, a new folder or a trash bin shows too."""
    return sorted((str(p), p.is_dir(), p.stat().st_size, p.stat().st_mtime_ns) for f in folders for p in [f, *f.rglob("*")])


def test_import_database_only_on_the_whole_collection_changes_nothing_with_every_trap_set(world, tmp_path, make_cbz, make_pdf):
    """The way it will be run: no path (the whole collection), `--auto=all`, a configuration that would convert,
    move, replace and trash everything, and several files for one album: an identical copy, another edition
    (other bytes) and a PDF. Every file, folder and time must be the same afterwards, and no trash may appear."""
    root, downloads, comic, configure = world
    for folder, name, pages in (("mine", NAME, 3), ("copy", NAME, 3), ("other edition", NAME, 5)):
        (root / folder).mkdir()
        shutil.copy(make_cbz("e%d.cbz" % pages, pages=pages) if folder == "other edition" else comic, root / folder / name)
    pdf = root / "pdfs"
    pdf.mkdir()
    shutil.copy(make_pdf("album.pdf"), pdf / NAME.replace(".cbz", ".pdf"))
    configure(**{"import": {"mode": "move", "outside": "move", "auto": True, "sources": [{"path": str(downloads), "mode": "move"}]},
                 "duplicates": {"action": "replace"},
                 "write": {"cbr": "convert", "pdf": "convert", "format_preferred": "cbz"},
                 "cover": {"check": True}})
    before = (_tree(root, downloads), _snapshot(root, downloads))
    code, _ = do("--database-only", "--auto=all")
    assert code == 0
    assert (_tree(root, downloads), _snapshot(root, downloads)) == before
    assert not list(tmp_path.glob("**/trash*")) and not list(root.rglob("*.cbz.bak"))
    with library(tmp_path) as lib:
        assert lib.conn.execute("SELECT COUNT(*) FROM files").fetchone()[0] >= 1  # and it did fill the library


def test_a_file_whose_match_looks_wrong_is_neither_written_nor_moved(world, tmp_path, monkeypatch):
    """The match check flags it: filing it under the wrong album's series and writing that album's tags would be hard to take back."""
    from bdnex.importer.session import ImportSession

    root, downloads, comic, _ = world
    monkeypatch.setattr(ImportSession, "_confirm", lambda self, result: self.library.flag_review(result.path, "looks contradicted"))
    code, text = do("--move", str(downloads))
    assert code == 0 and os.path.exists(comic) and not list(root.rglob("*.cbz"))  # left where it was
    assert "whose match looks wrong were not written or moved" in text and "bdnex review" in text
    with library(tmp_path) as lib:
        assert lib.get_file(comic)["review"] and lib.get_file(comic)["album_id"] is not None  # still linked, still flagged


def test_a_file_written_to_a_moment_ago_waits_for_the_next_run(world, tmp_path):
    """`--settled`: a copy that is not over would be read truncated. The file stays where it is, is said, and is not logged as skipped."""
    root, downloads, comic, _ = world
    code, text = do("--database-only", "--auto=all", "--settled", "3600", str(downloads))
    assert code == 0 and os.path.exists(comic)
    assert "changed in the last 3600 s" in text
    with library(tmp_path) as lib:
        assert lib.conn.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 0 and lib.last_import(comic) is None  # nothing recorded: the next run takes it
    import time

    time.sleep(0.05)
    code, _ = do("--database-only", "--auto=all", "--settled", "0.01", str(downloads))
    assert code == 0
    with library(tmp_path) as lib:
        assert lib.conn.execute("SELECT COUNT(*) FROM files").fetchone()[0] >= 1


def test_a_file_is_changing_while_its_modification_or_change_time_is_recent(tmp_path):
    import time

    from bdnex.library.scan import changing

    path = tmp_path / "a.cbz"
    path.write_bytes(b"PK")
    assert changing(path, 60) is True  # just written
    assert changing(path, 60, now=time.time() + 3600) is False  # an hour later it has stood still
    assert changing(path, 0) is False  # 0: no wait
    assert changing(tmp_path / "missing.cbz", 60) is True  # a file that cannot be looked at is not taken
    old = time.time() - 7200
    os.utime(path, (old, old))  # a copy that keeps the source's old modification time: the change time still says it was just written
    assert changing(path, 60) is True
