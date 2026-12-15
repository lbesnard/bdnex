"""The queue: a change of the library asked while a task runs is accepted and done behind it, never refused. What may still refuse is listed, with the reason."""

import re
import time
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from api.test_web_features import env  # noqa: E402,F401
from api.test_web_more import HEADERS, client  # noqa: E402
from bdnex import trash  # noqa: E402
from bdnex.api import jobs as job_module  # noqa: E402
from bdnex.library import Library  # noqa: E402


@pytest.fixture
def busy(monkeypatch):
    """A task is running (the check says so; the queue itself is free, so what is queued runs at once)."""
    monkeypatch.setattr(job_module.JobManager, "busy", lambda self, lane="library": True)
    return monkeypatch


def finished(web, job_id):
    for _ in range(200):
        job = web.get(f"/api/jobs/{job_id}", headers=HEADERS).json()
        if job["status"] not in ("queued", "running"):
            return job
        time.sleep(0.05)
    raise AssertionError("the job did not finish")


def file_id(settings, path):
    with Library.for_settings(settings, readonly=True) as lib:
        return lib.get_file(path)["id"]


def test_favorites_wait_behind_a_task_instead_of_being_refused(env, busy):
    settings, book, album = env
    web = client(settings, allow_changes=True)
    fid = file_id(settings, book)
    got = web.post("/api/favorites", json={"file_ids": [fid], "favorite": True}, headers=HEADERS)
    assert got.status_code == 200 and got.json()["queued"]
    busy.undo()
    assert finished(web, got.json()["queued"])["status"] == "done"
    with Library.for_settings(settings, readonly=True) as lib:
        assert lib.attrs_of("file", fid).get("favorite") == "yes"


def test_a_change_of_one_file_waits_behind_a_task(env, busy):
    settings, book, album = env
    web = client(settings, allow_changes=True)
    fid = file_id(settings, book)
    got = web.post(f"/api/files/{fid}/unlink", headers=HEADERS).json()
    assert got["queued"]
    busy.undo()
    assert finished(web, got["queued"])["status"] == "done"
    with Library.for_settings(settings, readonly=True) as lib:
        assert lib.get_file(book)["album_id"] is None


def test_trashing_from_the_library_waits_behind_a_task_and_is_checked_when_it_runs(env, busy):
    settings, book, album = env
    web = client(settings, allow_changes=True)
    fid = file_id(settings, book)
    got = web.post("/api/browse/trash", json={"file_ids": [fid, 99999]}, headers=HEADERS).json()
    assert got["queued"]
    busy.undo()
    job = finished(web, got["queued"])
    assert job["status"] == "done" and job["result"]["trashed"] == 1 and job["result"]["left_count"] == 1  # (the file that does not exist is named, as it was at once)
    assert not Path(book).exists() and web.get("/api/trash").json()["count"] == 1


def test_deleting_from_the_trash_for_good_waits_behind_a_task(env, busy):
    settings, book, album = env
    with Library.for_settings(settings) as lib:
        trash.move_to_trash(lib, settings, book, "test")
        (entry,) = lib.trash_entries()
    web = client(settings, allow_changes=True)
    got = web.post("/api/trash/delete", json={"ids": [entry["id"]]}, headers=HEADERS).json()
    assert got["queued"]
    busy.undo()
    job = finished(web, got["queued"])
    assert job["status"] == "done" and job["result"]["deleted"] == 1 and not Path(entry["trash_path"]).exists()


def test_a_series_complete_mark_waits_behind_a_task(env, busy):
    settings, book, album = env
    with Library.for_settings(settings, readonly=True) as lib:
        series_id = lib.conn.execute("SELECT series_id FROM albums WHERE id = ?", (album,)).fetchone()[0]
    web = client(settings, allow_changes=True)
    got = web.post(f"/api/series/{series_id}/complete", json={"complete": True}, headers=HEADERS).json()
    assert got["queued"]
    busy.undo()
    assert finished(web, got["queued"])["status"] == "done"


def test_a_refusal_that_comes_at_its_turn_fails_the_job_and_says_why(env, busy):
    settings, book, album = env
    web = client(settings, allow_changes=True)
    got = web.post("/api/albums/99999/editions/auto", headers=HEADERS).json()  # (no such album: only known when it runs)
    assert got["queued"]
    busy.undo()
    job = finished(web, got["queued"])
    assert job["status"] == "failed" and "no album 99999" in " ".join(str(line) for line in job["lines"])


def test_nothing_is_queued_when_no_task_runs(env):
    settings, book, album = env
    web = client(settings, allow_changes=True)
    got = web.post("/api/favorites", json={"file_ids": [file_id(settings, book)], "favorite": True}, headers=HEADERS).json()
    assert "queued" not in got and got["files"] == 1  # (done at once, the answer as before)


# What still answers "a task is running" (409), and why it may. A new refusal has to be added here on purpose: ask first whether it could wait in the queue
# like a confirm or an edit (`Context.run_or_queue`); only what the page needs to read the answer of at once, or a change that must not meet a running task, stays.
STILL_REFUSES = {
    "albums_api.py": (3, "the forms for one album, many albums and marks give their problems and the new values in the answer, and the form shows them at once"),
    "settings_api.py": (1, "the configuration file is read by the running task: not changed under it"),
    "paths_api.py": (1, "the same: the templates are in the configuration file"),
    "status_api.py": (1, "Undo / Redo take back the last step: one that waits behind a task would take back another one"),
    "dupes_api.py": (1, "the bulk of identical pairs is decided from a preview that a task may have made out of date"),
}


def test_queue_is_not_forgotten():
    """Every route that refuses a change while a task runs is on the list above, with its reason; a new one fails here until someone decides."""
    api = Path(__file__).resolve().parents[2] / "bdnex" / "api"
    found = {}
    for path in sorted(api.glob("*.py")):
        count = len(re.findall(r'HTTPException\(409, "a task is running', path.read_text()))
        if count:
            found[path.name] = count
    assert found == {name: count for name, (count, _) in STILL_REFUSES.items()}
