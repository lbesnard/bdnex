"""Two queues: what reaches the site through the fetcher (the album list, the pages of an import, of a rematch, of the wishlist) and the rest (what updates the
library, what changes the files). A read of pages never holds up confirming files, and a task that may change comic files runs alone."""

import threading

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from api.test_web_more import HEADERS, client, env  # noqa: E402,F401
from bdnex.api import jobs  # noqa: E402
from bdnex.library import Library  # noqa: E402


def slow(command_lane, gate, exclusive=False):
    """A task that runs until the test lets it end."""
    return jobs.Spec("slow", True, lambda options, settings: ((lambda out: (gate.wait(10), 0)[1]), []), preview=False, listed=False, lane=command_lane, exclusive=exclusive)


@pytest.fixture
def gates(monkeypatch):
    opened = {"site": threading.Event(), "library": threading.Event(), "alone": threading.Event()}
    monkeypatch.setitem(jobs.SPECS, "wish-fetch", slow("site", opened["site"]))
    monkeypatch.setitem(jobs.SPECS, "slow-library", slow("library", opened["library"]))
    monkeypatch.setitem(jobs.SPECS, "slow-alone", slow("library", opened["alone"], exclusive=True))  # (a `move`, say)
    monkeypatch.setitem(jobs.SPECS, "import", jobs.Spec("slow import", True, lambda o, st: ((lambda out: (opened["alone"].wait(10), 0)[1]), []), preview=False, listed=False,
                                                         lane="site", exclusive=lambda o: (o.get("files") or "") != "database_only"))
    yield opened
    for gate in opened.values():
        gate.set()


def wait(web, job_id, seconds=10):
    """The job once it is over (done, failed, cancelled): `queued` and `running` both mean not yet (the helper of the other tests stops at `queued`)."""
    import time

    end = time.time() + seconds
    while time.time() < end:
        job = web.get(f"/api/jobs/{job_id}").json()
        if job["status"] not in ("queued", "running"):
            return job
        time.sleep(0.03)
    raise AssertionError(f"job {job_id} did not finish: {job['status']}")


def reach(web, job_id, wanted, seconds=10):
    """Wait until the job has this status (a task starts a moment after the one before it ends: not at the same instant)."""
    import time

    end = time.time() + seconds
    while time.time() < end:
        if status(web, job_id) == wanted:
            return wanted
        time.sleep(0.03)
    raise AssertionError(f"job {job_id} is {status(web, job_id)}, not {wanted}")


def start(web, command):
    return web.post("/api/jobs", json={"command": command, "queue": True, "preview": False}, headers=HEADERS).json()["id"]


def status(web, job_id):
    return web.get(f"/api/jobs/{job_id}").json()["status"]


def file_id(settings, path):
    with Library.for_settings(settings, readonly=True) as lib:
        return lib.get_file(path)["id"]


def test_what_reaches_the_site_is_one_queue_and_the_rest_another():
    site = {name for name, spec in jobs.SPECS.items() if spec.lane == "site"}
    assert site >= {"init", "import", "watch", "rematch", "apply-album", "wish-fetch"} and "write" not in site and "reparse" not in site
    alone = {name for name, spec in jobs.SPECS.items() if spec.exclusive is True}
    assert alone >= {"write", "move", "convert", "repair", "undo", "relocate", "relink", "trash-empty", "reset", "watch", "komga-push"}  # what acts on the library's data
    assert not any(jobs.SPECS[name].exclusive for name in ("init", "wish-fetch", "wish-covers", "rematch", "apply-album", "reparse", "update", "komga-show", "check-fix"))
    assert jobs.SPECS["wish-covers"].lane == "covers" and jobs.SPECS["wish-fetch"].lane == "site"
    assert jobs.SPECS["import"].exclusive({"files": "database_only"}) is False and jobs.SPECS["import"].exclusive({}) is True and jobs.SPECS["import"].exclusive({"files": "no_move"}) is True


def test_confirming_files_does_not_wait_for_a_read_from_the_site(env, gates):
    settings, path, _ = env
    web = client(settings, allow_changes=True)
    fetch = start(web, "wish-fetch")
    assert status(web, fetch) == "running"
    got = web.post("/api/browse/decide", json={"file_ids": [file_id(settings, path)], "action": "keep"}, headers=HEADERS).json()
    assert got == {"done": 1}  # done at once: not `queued`
    assert status(web, fetch) == "running"
    assert web.get("/api/overview").json()["busy"] is True  # the page still says a task runs


def test_an_import_that_changes_no_file_goes_beside_a_confirmation_but_one_that_may_does_not(env, gates):
    settings, path, _ = env
    web = client(settings, allow_changes=True)
    safe = web.post("/api/jobs", json={"command": "import", "queue": True, "preview": False, "files": "database_only"}, headers=HEADERS).json()["id"]
    assert web.post("/api/browse/decide", json={"file_ids": [file_id(settings, path)], "action": "keep"}, headers=HEADERS).json() == {"done": 1}
    gates["alone"].set()
    wait(web, safe)
    gates["alone"].clear()
    risky = web.post("/api/jobs", json={"command": "import", "queue": True, "preview": False}, headers=HEADERS).json()["id"]  # may move or write the files
    got = web.post("/api/browse/decide", json={"file_ids": [file_id(settings, path)], "action": "keep"}, headers=HEADERS).json()
    assert got["queued"] and got["done"] == 0  # it waits for the import, as before
    gates["alone"].set()
    wait(web, risky)
    assert wait(web, got["queued"])["status"] == "done"


def test_a_task_that_runs_alone_waits_for_both_queues_and_holds_the_other_back(env, gates):
    settings, _, _ = env
    web = client(settings, allow_changes=True)
    read = start(web, "wish-fetch")
    alone = start(web, "slow-alone")
    assert (status(web, read), status(web, alone)) == ("running", "queued")  # not beside a read from the site
    more = start(web, "slow-library")  # a library job behind it in its own lane: it must not jump the one waiting to run alone? it is another lane head
    gates["site"].set()
    wait(web, read)
    assert reach(web, alone, "running") == "running"
    assert status(web, more) == "queued"  # nothing starts beside a task that runs alone
    gates["alone"].set()
    wait(web, alone)
    gates["library"].set()
    assert wait(web, more)["status"] == "done"


def test_a_second_read_waits_for_the_first_only(env, gates):
    settings, _, _ = env
    web = client(settings, allow_changes=True)
    first, second = start(web, "wish-fetch"), start(web, "wish-fetch")
    assert (status(web, first), status(web, second)) == ("running", "queued")
    library = start(web, "slow-library")
    assert status(web, library) == "running"  # the other lane is free: it starts at once, beside the read
    gates["site"].set()
    wait(web, first)
    assert wait(web, second)["status"] == "done"
    gates["library"].set()
    assert wait(web, library)["status"] == "done"


def test_a_change_of_the_library_still_waits_for_a_task_of_the_library_lane(env, gates):
    settings, path, _ = env
    web = client(settings, allow_changes=True)
    held = start(web, "slow-library")
    got = web.post("/api/browse/decide", json={"file_ids": [file_id(settings, path)], "action": "keep"}, headers=HEADERS).json()
    assert got["queued"] and got["done"] == 0  # a task that may write the library: the decision waits, as before
    gates["library"].set()
    wait(web, held)
    assert wait(web, got["queued"])["status"] == "done"


def test_cancelling_a_waiting_read_leaves_its_queue_without_touching_the_other(env, gates):
    settings, _, _ = env
    web = client(settings, allow_changes=True)
    first, second = start(web, "wish-fetch"), start(web, "wish-fetch")
    assert web.post(f"/api/jobs/{second}/cancel", headers=HEADERS).status_code == 200
    assert (status(web, first), status(web, second)) == ("running", "cancelled")


def test_a_task_that_runs_alone_also_waits_for_what_was_queued_before_it(env, gates):
    settings, _, _ = env
    web = client(settings, allow_changes=True)
    first = start(web, "wish-fetch")          # runs (the site's queue)
    earlier = start(web, "wish-fetch")        # queued behind it, before the task below
    alone = start(web, "slow-alone")          # may act on the library's data: it waits for BOTH, in the order they were asked
    later = start(web, "wish-fetch")          # queued after it: it must not go ahead of it
    assert [status(web, i) for i in (first, earlier, alone, later)] == ["running", "queued", "queued", "queued"]
    gates["site"].set()
    wait(web, first)
    wait(web, earlier)  # the one queued before runs first, to its end
    assert status(web, alone) in ("running", "queued") and status(web, later) == "queued"
    for _ in range(100):
        if status(web, alone) == "running":
            break
        import time as _t
        _t.sleep(0.05)
    assert status(web, alone) == "running" and status(web, later) == "queued"  # nothing starts beside it, nor ahead of it
    gates["alone"].set()
    wait(web, alone)
    assert wait(web, later)["status"] == "done"


def test_three_queues_run_side_by_side_and_the_covers_follow_the_pages(env, gates, monkeypatch):
    settings, _, _ = env
    web = client(settings, allow_changes=True)
    held = threading.Event()
    monkeypatch.setitem(jobs.SPECS, "wish-covers", slow("covers", held))
    pages, covers, library = start(web, "wish-fetch"), start(web, "wish-covers"), start(web, "slow-library")
    assert [status(web, i) for i in (pages, covers, library)] == ["running"] * 3  # one in each lane, at the same time
    assert jobs.SPECS["wish-covers"].lane == "covers"
    for gate in (gates["site"], held, gates["library"]):
        gate.set()
    assert all(wait(web, i)["status"] == "done" for i in (pages, covers, library))


# ------------------------------------------------------------------------------------- editing many files while a task runs
def bulk(web, settings, path, **values):
    return web.post("/api/browse/bulk", json={"file_ids": [file_id(settings, path)], "values": values, "kind": None, "volumes": {}, "specials": {}, "restore": []}, headers=HEADERS)


def category(settings, path):
    with Library.for_settings(settings, readonly=True) as lib:
        return lib.get_album(lib.get_file(path)["album_id"]).get("category")


def test_an_edit_of_many_files_waits_behind_a_running_task_instead_of_being_refused(env, gates):
    """Save of the form for many files said "a task is running: wait for it" and did nothing. Now it is queued like a confirmation: done by itself when
    its turn comes, in order."""
    settings, path, _ = env
    web = client(settings, allow_changes=True)
    first = start(web, "slow-alone")  # a task that runs alone, say a move
    assert status(web, first) == "running"
    got = bulk(web, settings, path, category="Manga")
    assert got.status_code == 200 and got.json()["queued"]  # not a 409
    assert category(settings, path) in (None, "")  # nothing yet: the task is still running
    gates["alone"].set()
    job = wait(web, got.json()["queued"])
    assert job["status"] == "done" and job["result"]["changed"] == 1
    assert category(settings, path) == "Manga"


def test_a_form_that_would_be_refused_is_refused_at_once_even_when_a_task_runs(env, gates):
    settings, path, _ = env
    web = client(settings, allow_changes=True)
    start(web, "slow-alone")
    refused = bulk(web, settings, path, year="not a year")
    assert refused.status_code == 400 and "nothing written" in refused.json()["detail"]  # said now, not found out in the queue
    assert category(settings, path) in (None, "")


def test_an_edit_with_no_task_running_is_done_at_once_as_before(env, gates):
    settings, path, _ = env
    web = client(settings, allow_changes=True)
    got = bulk(web, settings, path, category="Comics")
    assert got.status_code == 200 and "queued" not in got.json() and got.json()["changed"] == 1
    assert category(settings, path) == "Comics"
