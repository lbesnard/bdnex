"""Trashing an inbox file from the Imports page: it waits its turn behind a running task, and a refusal is said on screen (it used to be lost)."""

import time

import pytest

pytest.importorskip("fastapi")

from api.test_web_features import env  # noqa: E402,F401
from bdnex.api import jobs  # noqa: E402
from bdnex.api.app import create_app  # noqa: E402
from bdnex.library import Library  # noqa: E402
from browser import browse  # noqa: E402,F401
from test_watch import _fresh_comic, watching  # noqa: E402


def inbox_with_two_duplicates(env, tmp_path, mode="move"):
    on = watching(env[0], tmp_path, mode=mode)
    files = [_fresh_comic(tmp_path / "inbox", f"twin{n}.cbz") for n in (1, 2)]
    with Library.for_settings(on) as lib:
        for path in files:
            lib.log_import(str(path), "duplicate")
    return on, files


def open_compare(browse, on):
    page = browse(create_app(on, allow_changes=True))
    page.open(page.url + "/#/imports")
    page.wait("document.querySelector('button.link')")
    page.click("button.link", 0)
    page.wait("document.querySelector('dialog[open] button.danger')")
    return page


def test_the_compare_window_goes_on_to_the_next_file_while_a_running_task_holds_the_trash_back(browse, env, tmp_path, monkeypatch):
    on, files = inbox_with_two_duplicates(env, tmp_path)
    page = open_compare(browse, on)
    monkeypatch.setattr(jobs.JobManager, "busy", lambda self, lane="library": True)  # a task is running: the request is queued
    page.click("dialog[open] button.danger")
    page.wait("document.querySelector('dialog[open]').textContent.includes('1 / 1')")  # (on to the next one at once)
    monkeypatch.undo()  # (the queue is free now: the job runs)
    for _ in range(100):
        if sum(path.exists() for path in files) == 1:
            break
        time.sleep(0.1)
    assert sum(path.exists() for path in files) == 1  # one went to the trash, the other is the one on screen
    page.wait("document.body.textContent.includes('moved to the trash')")  # (said when it was done)
    assert page.errors == []


def test_the_compare_window_says_why_a_file_cannot_be_trashed(browse, env, tmp_path):
    on, files = inbox_with_two_duplicates(env, tmp_path, mode="copy")  # a source that is only copied from is never changed
    page = open_compare(browse, on)
    page.click("dialog[open] button.danger")
    page.wait("document.querySelector('dialog[open] [role=alert]') && document.querySelector('dialog[open] [role=alert]').textContent.includes('only copied from')")
    assert all(path.exists() for path in files) and "1 / 2" in page.run("return document.querySelector('dialog[open]').textContent;")  # (it stays on that file)
    assert page.errors == []


def test_the_ticked_files_wait_behind_a_running_task_and_the_list_says_so(browse, env, tmp_path, monkeypatch):
    on, files = inbox_with_two_duplicates(env, tmp_path)
    page = browse(create_app(on, allow_changes=True))
    page.open(page.url + "/#/imports")
    page.wait("document.querySelector('#inbox-left input[type=checkbox]')")
    page.run("document.querySelector('#inbox-left').open = true;")
    page.click("#inbox-left input[aria-label='tick every file listed']")
    monkeypatch.setattr(jobs.JobManager, "busy", lambda self, lane="library": True)
    page.run("[...document.querySelectorAll('button')].find(b => /Move the 2 ticked to the trash/.test(b.textContent)).click();")
    page.wait("document.querySelector('dialog[open] button.danger')")
    page.click("dialog[open] button.danger")
    page.wait("document.body.textContent.includes('A task is running: the 2 file(s) go to the trash when it ends')")
    monkeypatch.undo()
    for _ in range(100):
        if not any(path.exists() for path in files):
            break
        time.sleep(0.1)
    assert not any(path.exists() for path in files)
    assert page.errors == []


def test_the_compare_window_marks_a_damaged_inbox_file_with_the_icon_and_a_warning_on_top(browse, env, tmp_path):
    on, files = inbox_with_two_duplicates(env, tmp_path)
    files[0].write_bytes(b"PK\x03\x04 this is not a zip")  # (the first one listed)
    page = open_compare(browse, on)
    page.wait("document.querySelector('dialog[open] .panel')")
    shown = page.run("const d = document.querySelector('dialog[open]'); return [d.querySelectorAll('.broken-mark').length, !!d.querySelector('p.hint.warn .broken-mark'), d.textContent.includes('The inbox file is damaged')];")
    assert shown[1] and shown[2] and shown[0] >= 2, shown  # the warning's icon and the card's
    page.click("dialog[open] button.danger")  # (the next file is fine: nothing marked)
    page.wait("document.querySelector('dialog[open]').textContent.includes('1 / 1')")
    assert page.run("return document.querySelectorAll('dialog[open] .broken-mark').length;") == 0
    assert page.errors == []
