"""`bdnex` with no command: the screen, and what an empty library says."""

import asyncio

import pytest
import yaml

from bdnex.library import AlbumInfo, Library
from bdnex.ui import home


@pytest.fixture
def settings(tmp_path, monkeypatch):
    conf = tmp_path / "bdnex.yaml"
    conf.write_text(yaml.safe_dump({"config_version": 2, "library": str(tmp_path / "lib.sqlite")}))
    monkeypatch.setenv("BDNEX_CONFIG", str(conf))
    from bdnex.config import load_config

    return load_config().settings


def test_no_library_or_no_file_is_empty_and_a_file_is_not(settings, make_cbz):
    assert home.library_is_empty(settings)  # nothing on the disk yet
    with Library(settings.library_path) as lib:
        assert home.library_is_empty(settings)  # a library, no file
        lib.add_file(make_cbz("a.cbz"), lib.add_album(AlbumInfo("b", "1", "T")))
    assert not home.library_is_empty(settings)


def test_an_empty_library_asks_for_a_folder_imports_it_and_opens_the_screen(settings, monkeypatch, tmp_path, make_cbz):
    calls = []
    monkeypatch.setattr(home, "ask_folder", lambda: str(tmp_path))

    def fake_import(argv):
        calls.append(("import", argv))
        with Library(settings.library_path) as lib:
            lib.add_file(make_cbz("a.cbz"), lib.add_album(AlbumInfo("b", "1", "T")))
        return 0

    from bdnex.ui import import_cmd, review_cmd

    monkeypatch.setattr(import_cmd, "run", fake_import)
    monkeypatch.setattr(review_cmd, "run", lambda argv, **kw: calls.append(("review", argv)) or 0)
    assert home.run() == 0
    assert calls == [("import", [str(tmp_path)]), ("review", ["--batch", "50"])]


def test_quitting_the_welcome_changes_nothing(settings, monkeypatch):
    from bdnex.ui import import_cmd

    monkeypatch.setattr(home, "ask_folder", lambda: None)
    monkeypatch.setattr(import_cmd, "run", lambda argv: pytest.fail("nothing to import"))
    assert home.run() == 0


def test_a_library_with_files_opens_the_screen_at_once(settings, monkeypatch, make_cbz):
    with Library(settings.library_path) as lib:
        lib.add_file(make_cbz("a.cbz"), lib.add_album(AlbumInfo("b", "1", "T")))
    from bdnex.ui import review_cmd

    monkeypatch.setattr(home, "ask_folder", lambda: pytest.fail("the library is not empty"))
    monkeypatch.setattr(review_cmd, "run", lambda argv, **kw: 7)
    assert home.run() == 7


def test_the_welcome_widget_says_to_import_and_refuses_what_is_not_a_folder(tmp_path):
    app = home.welcome_app()

    async def script():
        async with app.run_test() as pilot:
            text = " ".join(str(label.render()) for label in app.query("Label"))
            assert "library is empty" in text and "import" in text.lower()
            app.query_one("#welcomefolder").value = str(tmp_path / "nowhere")
            app.query_one("#go").press()
            await pilot.pause()
            assert "not a folder" in str(app.query_one("#welcomeproblem").render())
            app.query_one("#welcomefolder").value = str(tmp_path)
            app.query_one("#go").press()
            await pilot.pause(0.3)
            return app._return_value

    assert asyncio.run(script()) == str(tmp_path)


def test_bare_bdnex_opens_the_screen_in_a_terminal_and_prints_the_usage_otherwise(monkeypatch, capsys, settings):
    import sys

    import bdnex.ui as ui

    seen = []
    monkeypatch.setattr(home, "run", lambda argv=None: seen.append("screen") or 0)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    with pytest.raises(SystemExit) as stop:
        ui._main([])
    assert stop.value.code == 0 and not seen and "usage: bdnex" in capsys.readouterr().out
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True, raising=False)
    with pytest.raises(SystemExit):
        ui._main([])
    assert seen == ["screen"]


def test_screen_options_and_a_query_open_the_screen_without_a_command(monkeypatch):
    import bdnex.ui as ui

    assert home.is_screen_request(["--continue"]) and home.is_screen_request(["series:nains"]) and home.is_screen_request(["--batch", "20"])
    assert home.is_screen_request(["--unmatched", "series:x"]) and home.is_screen_request(["--batch=20"])
    assert not home.is_screen_request([]) and not home.is_screen_request(["ls", "series:x"]) and not home.is_screen_request(["-f", "a.cbz"])
    seen = []
    monkeypatch.setattr(home, "run", lambda argv=None: seen.append(argv) or 0)
    for argv in (["--continue"], ["series:nains"]):
        with pytest.raises(SystemExit):
            ui._main(argv)
    assert seen == [["--continue"], ["series:nains"]]


def test_the_screen_gets_fifty_files_a_batch_unless_told_otherwise(settings, monkeypatch, make_cbz):
    with Library(settings.library_path) as lib:
        lib.add_file(make_cbz("a.cbz"), lib.add_album(AlbumInfo("b", "1", "T")))
    from bdnex.ui import review_cmd

    seen = []
    monkeypatch.setattr(review_cmd, "run", lambda argv, **kw: seen.append(argv) or 0)
    home.run(["series:nains"])
    home.run(["--batch", "20", "--continue"])
    assert seen == [["--batch", "50", "series:nains"], ["--batch", "20", "--continue"]]


def test_an_older_library_is_upgraded_not_refused_when_bdnex_opens_the_screen(settings, make_cbz):
    import sqlite3

    with Library(settings.library_path) as lib:
        lib.add_file(make_cbz("a.cbz"), lib.add_album(AlbumInfo("b", "1", "T")))
    old = sqlite3.connect(settings.library_path)  # as it was one schema ago: v18, no journal columns
    for trigger in ("albums_new", "albums_changed", "credits_added", "credits_removed", "credits_moved", "genres_added", "genres_removed", "people_renamed",
                    "publishers_renamed", "series_changed", "files_changed", "wanted_got_a_file", "wanted_got_an_album"):
        old.execute(f"DROP TRIGGER {trigger}")  # (v23's triggers, then its columns)
    for table, column in (("albums", "changed_at"), ("files", "changed_at"), ("files", "written_at"), ("files", "komga_at")):
        old.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
    for column in ("kind", "before", "after", "trash_id"):
        old.execute(f"ALTER TABLE operations DROP COLUMN {column}")
    old.execute("DROP TABLE undo_log")  # (v20's table: the library is made as it was before v19 and v20)
    old.execute("ALTER TABLE files DROP COLUMN edition")  # (and v21's column)
    old.execute("ALTER TABLE series DROP COLUMN complete")  # (v26's column)
    old.execute("ALTER TABLE import_log DROP COLUMN note")  # (v27's column)
    old.execute("ALTER TABLE files DROP COLUMN original_name")  # (v28's)
    old.execute("DROP INDEX idx_people_bedetheque")  # (v29's column, and its index first)
    old.execute("ALTER TABLE people DROP COLUMN bedetheque_id")
    old.execute("DROP TABLE person_splits")  # (v24's table, then v22's)
    old.execute("DROP TABLE person_aliases")
    old.execute("PRAGMA user_version = 18")
    old.commit()
    old.close()
    assert not home.library_is_empty(settings)  # it used to raise SchemaTooNewError: the read-only open refuses a newer schema
    with Library.for_settings(settings, readonly=True) as lib:
        assert lib.stats()["files"] == 1
