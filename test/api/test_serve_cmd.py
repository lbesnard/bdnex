"""``bdnex serve``: it refuses to open the library to the network without a token."""

import pytest

pytest.importorskip("uvicorn")

from bdnex.ui import serve_cmd  # noqa: E402


@pytest.fixture
def config(tmp_path, monkeypatch):
    path = tmp_path / "c.yaml"
    path.write_text(f"config_version: 2\ncollection_path: {tmp_path}/comics\nlibrary: {tmp_path}/lib.sqlite\n")
    (tmp_path / "lib.sqlite").write_bytes(b"")
    monkeypatch.setenv("BDNEX_CONFIG", str(path))
    return path


def test_a_public_address_needs_a_token(config, capsys, monkeypatch):
    monkeypatch.setattr("uvicorn.run", lambda *a, **k: pytest.fail("the server started"))
    assert serve_cmd.run(["--host", "0.0.0.0"]) == 2
    assert "api.token" in capsys.readouterr().err


def test_a_public_address_with_a_token_starts(config, monkeypatch):
    started = {}
    monkeypatch.setattr("uvicorn.run", lambda app, **kw: started.update(kw))
    assert serve_cmd.run(["--host", "0.0.0.0", "--token", "x"]) == 0
    assert started["host"] == "0.0.0.0" and started["port"] == 8765


def test_local_by_default(config, monkeypatch):
    started = {}
    monkeypatch.setattr("uvicorn.run", lambda app, **kw: started.update(kw))
    assert serve_cmd.run([]) == 0 and started["host"] == "127.0.0.1"


def test_no_library_yet(tmp_path, monkeypatch, capsys):
    path = tmp_path / "c.yaml"
    path.write_text(f"config_version: 2\ncollection_path: {tmp_path}/comics\nlibrary: {tmp_path}/none.sqlite\n")
    monkeypatch.setenv("BDNEX_CONFIG", str(path))
    assert serve_cmd.run([]) == 1 and "No library yet" in capsys.readouterr().err


def test_a_public_address_with_a_password_starts_and_the_login_is_passed_on(config, monkeypatch):
    seen = {}
    monkeypatch.setattr("uvicorn.run", lambda app, **kw: seen.update(kw))
    monkeypatch.setattr("bdnex.api.app.create_app", lambda settings, **kw: seen.update(app=kw))
    monkeypatch.setenv("BDNEX_PASSWORD", "pw")
    monkeypatch.setenv("BDNEX_USER", "me")
    assert serve_cmd.run(["--host", "0.0.0.0"]) == 0
    assert seen["app"]["password"] == "pw" and seen["app"]["username"] == "me"


def test_the_server_owns_the_log_setup_while_it_runs_only(config, monkeypatch):
    from bdnex.ui import output

    seen = []
    monkeypatch.setattr("uvicorn.run", lambda app, **kw: seen.append(output.SERVER_OWNS_LOGGING))
    assert serve_cmd.run([]) == 0
    assert seen == [True] and output.SERVER_OWNS_LOGGING is False


def test_with_changes_allowed_a_first_run_gets_an_empty_library_to_start_from(tmp_path, monkeypatch, capsys):
    (tmp_path / "comics").mkdir()
    path = tmp_path / "c.yaml"
    path.write_text(f"config_version: 2\ncollection_path: {tmp_path}/comics\nlibrary: {tmp_path}/new.sqlite\n")
    monkeypatch.setenv("BDNEX_CONFIG", str(path))
    monkeypatch.setattr("uvicorn.run", lambda app, **kw: None)
    assert serve_cmd.run([]) == 1 and not (tmp_path / "new.sqlite").exists()  # read-only: nothing is made, as before
    assert serve_cmd.run(["--allow-changes"]) == 0 and (tmp_path / "new.sqlite").exists() and "empty library" in capsys.readouterr().err
    from bdnex.config import load_config
    from bdnex.library import Library

    with Library.for_settings(load_config().settings, readonly=True) as lib:
        assert lib.stats()["files"] == 0


def test_a_folder_that_does_not_exist_is_not_made_up_for_the_library(tmp_path, monkeypatch):
    path = tmp_path / "c.yaml"
    path.write_text(f"config_version: 2\ncollection_path: {tmp_path}/comics\nlibrary: {tmp_path}/nowhere/lib.sqlite\n")
    monkeypatch.setenv("BDNEX_CONFIG", str(path))
    monkeypatch.setattr("uvicorn.run", lambda app, **kw: None)
    assert serve_cmd.run(["--allow-changes"]) == 1 and not (tmp_path / "nowhere").exists()


def test_starting_with_changes_allowed_settles_the_old_wishes_once_and_a_read_only_start_does_not(config, monkeypatch):
    from bdnex import wishlist
    from bdnex.library import Library

    monkeypatch.setattr("uvicorn.run", lambda app, **kw: None)
    asked = []
    monkeypatch.setattr(wishlist, "settle_origins", lambda library: asked.append(1) or 0)
    assert serve_cmd.run([]) == 0 and asked == []  # (read only: nothing is written)
    assert serve_cmd.run(["--allow-changes"]) == 0 and asked == [1]
    monkeypatch.setattr(wishlist, "settle_origins", lambda library: 1 / 0)
    assert serve_cmd.run(["--allow-changes"]) == 0  # (a failure never stops the server from starting)
