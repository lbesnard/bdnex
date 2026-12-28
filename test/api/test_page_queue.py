"""A change asked in the page while a task runs waits in the queue and says so, in a real browser; a failure nobody caught is shown, not lost."""

import time
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from api.test_page_keys import BOXES, library, press, six  # noqa: E402,F401
from api.test_page_trash import trashed  # noqa: E402,F401
from api.test_web_features import env  # noqa: E402,F401
from bdnex.api import jobs as job_module  # noqa: E402
from bdnex.api.app import create_app  # noqa: E402
from bdnex.library import Library  # noqa: E402
from browser import browse  # noqa: E402,F401


def busy(monkeypatch):
    """A task is running, as far as the server's check is concerned (the queue itself is free: what is queued runs at once). Returns the list of checks made, so a
    test lifts it only once the server has answered a request with it."""
    asked = []
    monkeypatch.setattr(job_module.JobManager, "busy", lambda self, lane="library": asked.append(1) or True)
    return asked


def until(check, seconds=10):
    for _ in range(int(seconds * 10)):
        if check():
            return True
        time.sleep(0.1)
    return check()


def test_trashing_the_ticked_files_of_the_library_waits_for_the_running_task_and_says_so(browse, six, monkeypatch):
    page = library(browse, six)
    page.click(BOXES, 0)
    page.click(BOXES, 1)
    with Library.for_settings(six, readonly=True) as lib:
        paths = [r["path"] for r in lib.conn.execute("SELECT path FROM files ORDER BY id LIMIT 2").fetchall()]
    asked = busy(monkeypatch)
    press(page, "Delete")
    page.wait("document.querySelector('dialog[open] button.danger')")
    page.click("dialog[open] button.danger")
    assert until(lambda: asked)  # (the server has seen the request while "a task is running")
    monkeypatch.undo()  # (the queue is free: the job runs at once, and the page follows it)
    assert until(lambda: not any(Path(p).exists() for p in paths))
    page.wait("document.body.textContent.includes('Moving 2 file(s) to the trash: done')")  # (said as a queued change that is done, not "undefined file(s) moved")
    assert "undefined" not in page.run("return document.body.textContent;")
    assert page.errors == []


def test_deleting_from_the_trash_page_while_a_task_runs_waits_and_the_page_is_drawn_again(browse, env, make_cbz, monkeypatch):
    settings = trashed(env, make_cbz)
    page = browse(create_app(settings, allow_changes=True))
    page.open(page.url + "/#/trash")
    page.wait("document.querySelectorAll('tbody tr').length === 2")
    page.click("thead input[type=checkbox]")
    asked = busy(monkeypatch)
    # every note is kept: the first is replaced as soon as the job is over, which can be before the test looks
    page.run("window.said = []; new MutationObserver(() => said.push(document.querySelector('#toast').textContent)).observe(document.querySelector('#toast'), { childList: true });")
    page.click("button.danger", 1)  # "Delete the 2 ticked for good…"
    page.click("dialog[open] button.danger")
    assert until(lambda: asked)
    page.wait("said.some(text => text.includes('A task is running'))")
    monkeypatch.undo()
    page.wait("document.body.textContent.includes('The trash is empty.')")  # (when the task ended and the delete ran, the page was drawn again)
    assert page.errors == []


def test_a_failure_nobody_caught_is_shown(browse, env):
    page = browse(create_app(env[0], allow_changes=True))
    page.open(page.url + "/")
    page.wait("document.readyState === 'complete'")
    page.run("Promise.reject(new Error('a task is running: wait for it to finish, or cancel it'));")  # (what a handler without a catch used to lose)
    page.wait("document.querySelector('#toast') && !document.querySelector('#toast').hidden && document.querySelector('#toast').textContent.includes('wait for it to finish')")
