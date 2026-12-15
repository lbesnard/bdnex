"""Trashing an inbox file from the Imports page: a refusal is said on screen (it used to be lost, so the button looked dead)."""

import pytest

pytest.importorskip("fastapi")

from api.test_web_features import env  # noqa: E402,F401
from bdnex.api import jobs  # noqa: E402
from bdnex.api.app import create_app  # noqa: E402
from bdnex.library import Library  # noqa: E402
from browser import browse  # noqa: E402,F401
from test_watch import _fresh_comic, watching  # noqa: E402


def inbox_with_two_duplicates(env, tmp_path):
    settings = env[0]
    on = watching(settings, tmp_path, mode="move")
    files = [_fresh_comic(tmp_path / "inbox", f"twin{n}.cbz") for n in (1, 2)]
    with Library.for_settings(on) as lib:
        for path in files:
            lib.log_import(str(path), "duplicate")
    return on, files


def test_the_compare_window_says_why_the_trash_button_did_nothing_and_goes_on_when_it_works(browse, env, tmp_path, monkeypatch):
    on, files = inbox_with_two_duplicates(env, tmp_path)
    page = browse(create_app(on, allow_changes=True))
    page.open(page.url + "/#/imports")
    page.wait("document.querySelector('button.link')")
    page.click("button.link", 0)
    page.wait("document.querySelector('dialog[open] button.danger')")
    monkeypatch.setattr(jobs.JobManager, "busy", lambda self, lane="library": True)  # a task is running: the server answers 409
    page.click("dialog[open] button.danger")
    page.wait("document.querySelector('dialog[open] [role=alert]') && document.querySelector('dialog[open] [role=alert]').textContent.includes('task is running')")
    assert all(path.exists() for path in files)
    monkeypatch.undo()
    page.click("dialog[open] button.danger")
    page.wait("document.querySelector('dialog[open]') && document.querySelector('dialog[open]').textContent.includes('1 / 1')")  # (one file left to look at: the window moved on)
    assert sum(path.exists() for path in files) == 1  # one went to the trash, and the window shows the other
    assert page.errors == []
