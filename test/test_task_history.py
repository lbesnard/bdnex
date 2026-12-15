"""The list of the web page's tasks: kept in its own small database, a page at a time, the old runs removed."""

import sqlite3
import time

import pytest

from bdnex.api.jobs import JobManager
from bdnex.config import build_settings
from bdnex.library.task_history import TaskHistory


@pytest.fixture
def settings(tmp_path):
    return build_settings({"config_version": 2, "library": str(tmp_path / "l.sqlite")})[0]


def record(n, status="done", finished=None, lines=("one", "two é")):
    now = time.time()
    return {"id": n, "command": "operation", "label": f"Task {n}", "argv": ["-n"], "status": status, "started": now,
            "finished": finished if finished is not None else now, "exit_code": 0, "lines": list(lines)}


def settle(manager):
    for _ in range(1500):
        # (a task says it is over before its memory report is made and its record saved: wait for the record, slow under coverage)
        if not any(job.status in ("running", "queued") for job in manager.all()) and (
                manager.history is None or all((manager.history.get(job.id) or {}).get("status") not in (None, "running", "queued") for job in manager.all())):
            return
        time.sleep(0.02)
    raise AssertionError("the tasks did not finish")


def test_a_run_comes_back_with_its_output(tmp_path):
    history = TaskHistory(tmp_path / "h.sqlite")
    history.save(record(1))
    history.save(record(2, lines=()))
    assert history.get(1)["lines"] == ["one", "two é"] and history.get(1)["argv"] == ["-n"]
    assert history.get(2)["lines"] == [] and history.get(3) is None
    assert [r["id"] for r in history.page()] == [2, 1] and history.page()[1]["lines"] == []  # a list carries no output
    assert [r["id"] for r in history.page(before=2)] == [1] and history.last_id() == 2


def test_only_old_finished_runs_are_removed(tmp_path):
    history = TaskHistory(tmp_path / "h.sqlite")
    month_ago = time.time() - 31 * 86400
    history.save(record(1, finished=month_ago))
    history.save(record(2))
    history.save(record(3, status="running", finished=month_ago))
    assert history.forget_before(time.time() - 30 * 86400) == 1
    assert history.get(1) is None and history.get(2) and history.get(3)


def test_every_run_can_be_reached_after_a_restart_a_page_at_a_time(settings, monkeypatch):
    from bdnex.api import jobs as jobs_module

    monkeypatch.setattr(jobs_module, "KEEP_FINISHED", 3)
    manager = JobManager(settings)
    for n in range(8):
        manager.submit(f"Task {n}", lambda out, n=n: out.write(f"output of {n}\n") and None)
        settle(manager)
    again = JobManager(settings)
    assert len(again.jobs) == 3
    first, more = again.page(limit=5)
    assert [j.id for j in first] == [8, 7, 6, 5, 4] and more
    second, more = again.page(before=4, limit=5)
    assert [j.id for j in second] == [3, 2, 1] and not more
    assert again.get(1).lines == ["output of 0"] and again.get(99) is None
    assert again.submit("Next", lambda out: None).id == 9  # numbers are not used twice


def test_a_run_cut_short_by_a_restart_says_so(settings):
    history = TaskHistory(str(settings.library_path) + ".tasks.sqlite")
    history.save(record(4, status="running"))
    history.save(record(5, status="queued"))
    manager = JobManager(settings)
    assert manager.get(4).status == "interrupted" and manager.get(5).status == "cancelled"
    assert history.get(4)["status"] == "interrupted" and "run it again" in history.get(4)["lines"][-1]


def test_the_server_removes_old_runs_at_its_start(settings):
    history = TaskHistory(str(settings.library_path) + ".tasks.sqlite")
    history.save(record(1, finished=time.time() - (settings.api.keep_tasks_days + 1) * 86400))
    history.save(record(2))
    manager = JobManager(settings)
    assert [j.id for j in manager.page()[0]] == [2] and history.get(1) is None


def test_a_history_that_cannot_be_used_never_stops_the_tasks(settings, tmp_path):
    broken = tmp_path / "broken.sqlite"
    broken.write_bytes(b"this is not a database, whatever its name says" * 40)
    with pytest.raises(sqlite3.DatabaseError):
        TaskHistory(broken)
    manager = JobManager(settings, store=broken)
    manager.submit("Still runs", lambda out: None)
    settle(manager)
    jobs, more = manager.page()
    assert [j.status for j in jobs] == ["done"] and not more
    assert broken.read_bytes().startswith(b"this is not")  # left as it was


def test_the_api_gives_the_list_in_pages(settings):
    from fastapi.testclient import TestClient

    from bdnex.api.app import create_app
    from bdnex.library import Library

    Library(settings.library_path).close()
    history = TaskHistory(str(settings.library_path) + ".tasks.sqlite")
    for n in range(1, 8):
        history.save(record(n))
    web = TestClient(create_app(settings), base_url="http://localhost")
    first = web.get("/api/jobs", params={"limit": 3}).json()
    assert [j["id"] for j in first["items"]] == [7, 6, 5] and first["more"]
    rest = web.get("/api/jobs", params={"before": 5}).json()
    assert [j["id"] for j in rest["items"]] == [4, 3, 2, 1] and not rest["more"]
    assert web.get("/api/jobs/1").json()["lines"] == ["one", "two é"]
