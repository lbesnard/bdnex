"""The version, and the commit when the code is not exactly a release (shown at the bottom of the page's menu)."""
import pytest

pytest.importorskip("fastapi")

from bdnex.api import buildinfo  # noqa: E402


def test_a_release_is_its_version_alone(tmp_path, monkeypatch):
    monkeypatch.setattr(buildinfo, "_git_describe", lambda root: "v0.21.0-0-g496697c")
    info = buildinfo.describe("0.21.0", environ={})
    assert info["commit"] is None and info["label"] == "v0.21.0"


def test_a_checkout_ahead_of_its_tag_shows_the_commit_and_changes_not_committed_a_plus(tmp_path, monkeypatch):
    monkeypatch.setattr(buildinfo, "_git_describe", lambda root: "v0.21.0-44-g496697c")
    assert buildinfo.describe("0.21.0", environ={})["label"] == "v0.21.0 · 496697c"
    monkeypatch.setattr(buildinfo, "_git_describe", lambda root: "v0.21.0-0-g496697c-dirty")
    assert buildinfo.describe("0.21.0", environ={})["label"] == "v0.21.0 · 496697c+"


def test_no_git_means_the_version_alone_and_an_image_can_say_its_commit(monkeypatch):
    monkeypatch.setattr(buildinfo, "_git_describe", lambda root: None)
    assert buildinfo.describe("0.21.0", environ={})["label"] == "v0.21.0"
    assert buildinfo.describe("0.21.0", environ={"BDNEX_COMMIT": "abc1234"})["label"] == "v0.21.0 · abc1234"


def test_a_package_inside_someone_elses_repository_is_not_taken_for_a_checkout(tmp_path):
    (tmp_path / ".git").mkdir()  # a repository, but not bdnex's (no pyproject.toml beside it)
    assert buildinfo._git_describe(tmp_path) is None


def test_the_overview_and_the_page_carry_it():
    from pathlib import Path
    static = Path(buildinfo.__file__).parent / "static"
    assert 'id="build"' in (static / "index.html").read_text() and "o.build.label" in (static / "app.js").read_text()
