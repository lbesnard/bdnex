"""The web page's API: more views, jobs, and the safeguards around changes."""

import os
import re
import time

import pytest
import yaml

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

from bdnex.api.app import create_app  # noqa: E402
from bdnex.config import load_config  # noqa: E402
from bdnex.library import AlbumInfo, Library, SeriesInfo  # noqa: E402

HEADERS = {"X-Requested-With": "bdnex"}


@pytest.fixture
def env(tmp_path, monkeypatch, make_cbz):
    comics = tmp_path / "comics"
    comics.mkdir()
    conf = tmp_path / "bdnex.yaml"
    conf.write_text(yaml.safe_dump({"config_version": 2, "collection_path": str(comics), "library": str(tmp_path / "lib.sqlite"),
                                    "cover": {"dir": str(tmp_path / "covers")}}))
    monkeypatch.setenv("BDNEX_CONFIG", str(conf))
    settings = load_config().settings
    book = make_cbz("one.cbz", pages=3, directory=str(comics))
    with Library.for_settings(settings) as lib:
        series = SeriesInfo("bedetheque", "1", "Nains")
        one = lib.add_album(AlbumInfo("bedetheque", "10", "Redwin", series=series, volume=1, language="fr", cover_url="u"))
        lib.add_file(book, one)
        lib.flag_review(book, "the cover differs from the album's (12% < 40%)")
    return settings, book, one


def client(settings, **kw):
    return TestClient(create_app(settings, **kw), base_url="http://localhost")


def wait(web, job_id, **headers):
    for _ in range(100):
        job = web.get(f"/api/jobs/{job_id}", headers=headers).json()
        if job["status"] != "running":
            return job
        time.sleep(0.05)
    raise AssertionError("the job did not finish")


def test_overview_and_config_show_the_state_without_secrets(env):
    settings, book, album = env
    web = client(settings, token="s3cret")
    auth = {"Authorization": "Bearer s3cret"}
    overview = web.get("/api/overview", headers=auth).json()
    assert overview["files"] == 1 and overview["review"] == 1 and overview["allow_changes"] is False
    config = web.get("/api/config", headers=auth).json()
    assert config["api"]["token_required"] is True and "s3cret" not in str(config) and "fetcher_endpoint" not in str(config)
    assert web.get("/api/overview").status_code == 401


def test_the_review_queue_and_the_first_page_of_a_file(env):
    settings, book, album = env
    web = client(settings)
    item = web.get("/api/review").json()["items"][0]
    assert item["album"]["title"] == "Redwin" and "12%" in item["reason"] and item["album"]["has_cover"] is False
    with Library.for_settings(settings) as lib:  # a saved cover is reported (the file query rows do not carry it)
        (settings.cover_path / "bedetheque").mkdir(parents=True)
        (settings.cover_path / "bedetheque" / "10.png").write_bytes(b"x")
        lib.set_cover_file(item["album"]["id"], "bedetheque/10.png")
    assert web.get("/api/review").json()["items"][0]["album"]["has_cover"] is True
    picture = web.get(f"/api/files/{item['file_id']}/cover")
    assert picture.status_code == 200 and picture.headers["content-type"] == "image/jpeg" and picture.content[:3] == b"\xff\xd8\xff"  # (kept as a small JPEG)
    assert web.get("/api/files/999/cover").status_code == 404


def test_answering_a_review_needs_changes_to_be_allowed(env):
    settings, book, album = env
    file_id = client(settings).get("/api/review").json()["items"][0]["file_id"]
    assert client(settings).post(f"/api/review/{file_id}", json={"action": "keep"}, headers=HEADERS).status_code == 403
    web = client(settings, allow_changes=True)
    assert web.post(f"/api/review/{file_id}", json={"action": "keep"}).status_code == 403  # no custom header
    assert web.post(f"/api/review/{file_id}", json={"action": "keep"},
                    headers={**HEADERS, "Origin": "http://evil.example"}).status_code == 403  # another site
    assert web.post(f"/api/review/{file_id}", json={"action": "maybe"}, headers=HEADERS).status_code == 400
    assert web.post(f"/api/review/{file_id}", json={"action": "keep"}, headers=HEADERS).status_code == 200
    assert web.get("/api/review").json()["count"] == 0
    assert web.post(f"/api/review/{file_id}", json={"action": "keep"}, headers=HEADERS).status_code == 404


def test_unlinking_from_the_review_leaves_the_file_unmatched(env):
    settings, book, album = env
    web = client(settings, allow_changes=True)
    file_id = web.get("/api/review").json()["items"][0]["file_id"]
    assert web.post(f"/api/review/{file_id}", json={"action": "unlink"}, headers=HEADERS).status_code == 200
    with Library.for_settings(settings) as lib:
        assert lib.get_file(book)["album_id"] is None and lib.get_file(book)["review"] is None


def test_check_and_duplicates_views(env):
    settings, book, album = env
    web = client(settings)
    keys = {f["key"] for f in web.get("/api/check").json()["items"]}
    assert "review" in keys
    assert web.get("/api/duplicates").json()["count"] == 0


def test_a_check_job_runs_in_the_background_and_shows_its_output(env):
    settings, book, album = env
    web = client(settings)  # a read-only job needs no permission
    started = web.post("/api/jobs", json={"command": "check"})
    assert started.status_code == 200
    job = wait(web, started.json()["id"])
    assert job["status"] == "failed" and any("wait for a review" in line for line in job["lines"])  # check exits 1 on findings
    assert web.get("/api/jobs").json()["items"][0]["id"] == job["id"]
    assert web.get(f"/api/jobs/{job['id']}?after={job['next']}").json()["lines"] == []  # only what is new


def test_a_preview_of_move_changes_nothing_and_a_real_one_is_refused_without_permission(env):
    settings, book, album = env
    before = open(book, "rb").read()
    web = client(settings)
    job = wait(web, web.post("/api/jobs", json={"command": "move"}).json()["id"])
    assert job["arguments"][0] == "-n" and open(book, "rb").read() == before
    real = web.post("/api/jobs", json={"command": "move", "preview": False}, headers=HEADERS)
    assert real.status_code == 403 and "api.allow_changes" in real.json()["detail"]


def test_a_real_job_runs_when_changes_are_allowed(env):
    settings, book, album = env
    web = client(settings, allow_changes=True)
    assert web.post("/api/jobs", json={"command": "write", "preview": False}).status_code == 403  # the header is missing
    started = web.post("/api/jobs", json={"command": "write", "preview": False}, headers=HEADERS)
    assert started.status_code == 200 and started.json()["arguments"][0] == "--force"
    job = wait(web, started.json()["id"])
    assert job["status"] == "done" and "1 written" in "\n".join(job["lines"])
    import zipfile
    assert "ComicInfo.xml" in zipfile.ZipFile(book).namelist()


def test_only_the_listed_jobs_with_checked_options(env, tmp_path):
    settings, book, album = env
    web = client(settings, allow_changes=True)
    assert web.post("/api/jobs", json={"command": "rm -rf /"}).status_code == 400
    outside = web.post("/api/jobs", json={"command": "record", "paths": ["/etc"]})
    assert outside.status_code == 400 and "outside your collection" in outside.json()["detail"]
    assert web.post("/api/jobs", json={"command": "write", "query": ["--force"]}).status_code == 400  # a term, never a flag
    assert web.post("/api/jobs", json={"command": "undo", "batch": "../x"}).status_code == 400
    names = {j["command"] for j in web.get("/api/jobs/available").json()["items"]}
    assert {"check", "move", "write", "undo"} <= names


def test_one_job_at_a_time(env, monkeypatch):
    settings, book, album = env
    import threading
    release = threading.Event()
    from bdnex.api import jobs
    monkeypatch.setitem(jobs.SPECS, "slow", jobs.Spec("slow", False, lambda options, settings: (lambda out: release.wait(5) and 0, [])))
    web = client(settings)
    first = web.post("/api/jobs", json={"command": "slow"})
    assert first.status_code == 200
    assert web.post("/api/jobs", json={"command": "check"}).status_code == 409
    assert web.get("/api/overview").json()["busy"] is True
    release.set()
    wait(web, first.json()["id"])


def test_a_running_job_can_be_cancelled(env, monkeypatch):
    settings, book, album = env
    from bdnex.api import jobs

    def forever(out):
        while True:
            time.sleep(0.01)

    monkeypatch.setitem(jobs.SPECS, "forever", jobs.Spec("forever", False, lambda options, settings: (forever, [])))
    web = client(settings, allow_changes=True)
    started = web.post("/api/jobs", json={"command": "forever"}).json()
    assert web.post(f"/api/jobs/{started['id']}/cancel", headers=HEADERS).status_code == 200
    assert wait(web, started["id"])["status"] == "cancelled"


def test_a_series_shows_each_volume_owned_or_missing(env):
    settings, book, album = env
    import json
    with Library.for_settings(settings) as lib:
        series_id = lib.conn.execute("SELECT id FROM series").fetchone()[0]
        lib.conn.execute("UPDATE series SET extra = ? WHERE id = ?", (json.dumps({"albums": [
            {"source_id": "10", "title": "Redwin", "volume": 1, "url": "u1"},
            {"source_id": "11", "title": "Bran", "volume": 2, "url": "u2"}]}), series_id))
        lib.conn.commit()
    detail = client(settings).get(f"/api/series/{series_id}").json()
    assert detail["list_known"] and [(v["volume"], v["owned"]) for v in detail["volumes"]] == [(1, True), (2, False)]
    assert client(settings).get("/api/series/999").status_code == 404


def test_a_link_inside_the_collection_that_leads_outside_is_refused_and_so_is_a_foreign_album_address(env, tmp_path):
    import os

    settings, book, album = env
    web = client(settings, allow_changes=True)
    link = os.path.join(str(settings.collection_path), "link")
    os.symlink("/etc", link)  # `collection/link -> /etc` passed the prefix test
    try:
        refused = web.post("/api/jobs", json={"command": "record", "paths": [link + "/passwd"]})
        assert refused.status_code == 400 and "outside your collection" in refused.json()["detail"]
    finally:
        os.unlink(link)
    path = book
    for address in ("http://169.254.169.254/latest/meta-data", "https://evil.example/BD-x-1.html", "https://bedetheque.com.evil.example/x"):
        bad = web.post("/api/jobs", json={"command": "apply-album", "paths": [path], "album": address, "preview": True})
        assert bad.status_code == 400 and "album" in bad.json()["detail"], address  # the server would have fetched it, for whoever is logged in
    ok = web.post("/api/jobs", json={"command": "apply-album", "paths": [path], "album": "https://www.bedetheque.com/BD-Nains-Tome-1-X-245127.html",
                                     "preview": True})
    assert ok.status_code == 200


def test_a_job_asked_while_another_runs_waits_its_turn_and_starts_by_itself(env, monkeypatch):
    settings, book, album = env
    import threading
    from bdnex.api import jobs
    release, order = threading.Event(), []
    monkeypatch.setitem(jobs.SPECS, "slow", jobs.Spec("slow", False, lambda options, settings: (lambda out: (release.wait(5), order.append("slow"), 0)[-1], [])))
    monkeypatch.setitem(jobs.SPECS, "quick", jobs.Spec("quick", False, lambda options, settings: (lambda out: (order.append("quick"), 0)[-1], [])))
    web = client(settings)
    first = web.post("/api/jobs", json={"command": "slow"}).json()
    second = web.post("/api/jobs", json={"command": "quick", "queue": True})
    assert second.status_code == 200 and second.json()["status"] == "queued"  # not refused
    assert web.get("/api/overview").json()["queued"] == 1
    assert web.post("/api/jobs", json={"command": "quick"}).status_code == 409  # without `queue` it is still refused
    release.set()
    wait(web, first["id"])
    for _ in range(100):
        done = web.get(f"/api/jobs/{second.json()['id']}").json()
        if done["status"] not in ("queued", "running"):
            break
        time.sleep(0.05)
    assert done["status"] == "done" and order == ["slow", "quick"]  # in the order they were asked


def test_a_queued_job_can_be_cancelled_before_it_starts(env, monkeypatch):
    settings, book, album = env
    import threading
    from bdnex.api import jobs
    release, ran = threading.Event(), []
    monkeypatch.setitem(jobs.SPECS, "slow", jobs.Spec("slow", False, lambda options, settings: (lambda out: release.wait(5) and 0, [])))
    monkeypatch.setitem(jobs.SPECS, "quick", jobs.Spec("quick", False, lambda options, settings: (lambda out: (ran.append(1), 0)[-1], [])))
    web = client(settings, allow_changes=True)
    first = web.post("/api/jobs", json={"command": "slow"}).json()
    queued = web.post("/api/jobs", json={"command": "quick", "queue": True}).json()
    assert web.post(f"/api/jobs/{queued['id']}/cancel", headers=HEADERS).status_code == 200
    assert web.get(f"/api/jobs/{queued['id']}").json()["status"] == "cancelled"
    release.set()
    wait(web, first["id"])
    time.sleep(0.3)
    assert ran == []  # it never ran


def test_a_piece_of_work_submitted_while_a_task_runs_waits_and_gives_its_result(env, monkeypatch):
    settings, book, album = env
    import threading
    from bdnex.api import jobs
    release = threading.Event()
    monkeypatch.setitem(jobs.SPECS, "slow", jobs.Spec("slow", False, lambda options, settings: (lambda out: release.wait(5) and 0, [])))
    manager = jobs.JobManager(settings, store=settings.library_path.with_name("q.json"))
    manager.start("slow")
    job = manager.submit("Link 2 files", lambda log: {"linked": 2})
    assert job.status == "queued" and manager.queued() == 1
    release.set()
    for _ in range(100):
        if job.status not in ("queued", "running"):
            break
        time.sleep(0.05)
    assert job.status == "done" and job.result == {"linked": 2}


def test_the_first_page_of_a_file_is_kept_on_disk_and_made_again_when_it_is_gone(env, monkeypatch):
    # (a RAR or a PDF is slow to open: the page asked for it again at every visit; now the archive is opened once, the picture lives in cover.dir/files)
    from bdnex.importer import covers

    settings, book, album = env
    with Library.for_settings(settings, readonly=True) as lib:
        fid = lib.get_file(str(book))["id"]
    opened = []
    real = covers.front_cover
    monkeypatch.setattr(covers, "front_cover", lambda path, fmt: opened.append(path) or real(path, fmt))
    web = client(settings)
    first = web.get(f"/api/files/{fid}/cover?width=360")
    small = web.get(f"/api/files/{fid}/cover?width=120")
    assert first.status_code == small.status_code == 200 and len(small.content) < len(first.content) and len(opened) == 1  # opened once; a small tile gets a smaller picture
    kept = list((settings.cover_path / "files").rglob(f"{fid}-*.jpg"))
    assert len(kept) == 1 and kept[0].read_bytes() == first.content
    kept[0].unlink()  # lost (a cleaned folder, a new container with an empty volume): made again by itself
    assert web.get(f"/api/files/{fid}/cover").status_code == 200 and len(opened) == 2 and kept[0].exists()
    os.unlink(book)  # the file is not there (a drive not mounted): the kept picture is still shown
    assert web.get(f"/api/files/{fid}/cover?width=360").content == first.content and len(opened) == 2
    big = web.get(f"/api/files/{fid}/cover?width=700")  # past the kept size: read from the file, as before (here it is gone: no picture)
    assert big.status_code == 404


def test_a_slow_request_and_a_task_are_logged_as_warnings_so_docker_logs_shows_them(env, monkeypatch, caplog):
    """A server that "does not answer" leaves nothing to read in `docker logs` unless the slow requests and long tasks are named."""
    import time

    from bdnex.api import app as app_module

    settings, book, album = env
    monkeypatch.setattr(app_module, "SLOW_REQUEST", 0.0)
    with caplog.at_level("WARNING", logger="bdnex.api"):
        assert client(settings).get("/api/health").status_code == 200
    assert any("slow request: GET /api/health took" in r.getMessage() for r in caplog.records)

    from bdnex.api.jobs import JobManager

    caplog.clear()
    jobs = JobManager(settings)
    with caplog.at_level("WARNING", logger="bdnex.api"):
        jobs.submit("Say hello", lambda out: out.write("hi\n") and None)
        for _ in range(100):
            if any("task done" in r.getMessage() or "task failed" in r.getMessage() for r in caplog.records):
                break
            time.sleep(0.05)
    messages = [r.getMessage() for r in caplog.records]
    assert any(m.startswith("task started:") and "Say hello" in m for m in messages)
    assert any(m.startswith(("task done:", "task failed:")) and "Say hello" in m and "after giving back what is free" in m and "Python objects alive" in m and "malloc in use" in m and "Python blocks" in m for m in messages)


def test_requests_and_the_output_of_tasks_are_logged_and_a_task_keeps_the_servers_log_setup(env, caplog, monkeypatch):
    """`docker logs` shows each request (not the pictures), what a task says, and keeps doing so after a task that sets up logging itself."""
    import logging
    import time

    from bdnex.api.jobs import JobManager
    from bdnex.ui import output

    settings, book, album = env
    with caplog.at_level("INFO", logger="bdnex"):
        client(settings).get("/api/health")
        client(settings).get("/static/app.js")
    got = [r.getMessage() for r in caplog.records]
    assert any(m.startswith("GET /api/health 200 ") and " ms (server memory " in m for m in got)
    assert not any("/static/app.js" in m for m in got)  # the page's own files are only there at debug level

    caplog.clear()
    monkeypatch.setattr(output, "SERVER_OWNS_LOGGING", True)
    before = list(logging.getLogger().handlers)
    jobs = JobManager(settings)

    def work(out):
        output.setup_logging(2)  # what `import` does first
        out.write("Reading 3 files\n")

    with caplog.at_level("INFO", logger="bdnex"):
        jobs.submit("Say hello", work)
        for _ in range(100):
            if any(r.getMessage().startswith(("task done", "task failed")) for r in caplog.records):
                break
            time.sleep(0.05)
    assert logging.getLogger().handlers == before  # the task did not replace the server's handler
    assert any(r.getMessage().endswith("Reading 3 files") and r.name == "bdnex.task" for r in caplog.records)


def test_a_picture_that_makes_the_server_grow_is_logged_with_the_growth(env, caplog, monkeypatch):
    """The pictures are not logged (a page asks for hundreds), unless one of them is where the memory went."""
    from bdnex.api import app as app_module

    settings, book, album = env
    held = iter([100 << 20, 100 << 20, 190 << 20])  # at start, after the first picture, after the second
    monkeypatch.setattr(app_module, "process_bytes", lambda: next(held, 190 << 20))
    web = client(settings)
    with caplog.at_level("INFO", logger="bdnex"):
        web.get("/static/app.js")                                   # the same size as before: not logged
        web.get("/static/app.css")                                  # +90 MB: logged, with the growth
    got = [r.getMessage() for r in caplog.records]
    assert not any("/static/app.js" in m for m in got)
    assert any("/static/app.css" in m and ", +90" in m for m in got)


def test_covers_not_yet_kept_are_read_a_few_at_a_time_and_each_file_once(env):
    """A page of covers asks for dozens at once: opening that many archives together piles up memory (a PDF can be hundreds of MB)."""
    import threading
    import time

    from bdnex.library import filecovers

    settings, book, album = env
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page(width=200, height=300)
    png = page.get_pixmap(dpi=40).tobytes("png")
    now, peak, reads = [0], [0], []
    lock = threading.Lock()

    def opening(file_id):
        def read_first_page():
            with lock:
                now[0] += 1
                peak[0] = max(peak[0], now[0])
                reads.append(file_id)
            time.sleep(0.05)
            with lock:
                now[0] -= 1
            return png
        return read_first_page

    rows = [{"id": n, "size": 10, "mtime": 1.0, "path": f"/x/{n}.cbz"} for n in range(1, 9)]
    work = [threading.Thread(target=filecovers.get, args=(settings, rows[n % 8], opening(rows[n % 8]["id"]))) for n in range(16)]  # each file asked twice
    for thread in work:
        thread.start()
    for thread in work:
        thread.join()
    assert peak[0] <= filecovers.OPENING_AT_ONCE
    assert sorted(reads) == list(range(1, 9))  # the second request for a file found the picture the first had just kept


def test_giving_memory_back_hands_a_freed_heap_to_the_system():
    """After a task the server hands back what it freed: the allocator would keep it, and the size on `docker stats` only ever grew."""
    import sys

    from bdnex.formatting import give_back_memory, process_bytes

    if not sys.platform.startswith("linux"):
        pytest.skip("reads /proc and glibc")
    junk = [bytearray(1000) for _ in range(150_000)]  # ~150 MB in many small pieces: what a parsed page leaves behind
    grown = process_bytes()
    del junk
    kept, alive, in_use, blocks = give_back_memory()
    assert kept and alive > 0 and in_use > 0 and blocks > 0
    assert kept < grown - (50 << 20)


def test_memory_tracing_says_what_python_holds_and_at_level_2_which_line_grew(caplog, monkeypatch):
    import tracemalloc

    from bdnex.api import memtrace

    memtrace.start()
    try:
        with caplog.at_level("WARNING", logger="bdnex.api.memtrace"):
            memtrace.report("first")  # (level 1: the total only, at once)
        assert any(r.getMessage().startswith("memory after first: Python holds") for r in caplog.records)
        assert not any("by line of code" in r.getMessage() for r in caplog.records)

        monkeypatch.setenv("BDNEX_TRACE_MEMORY", "2")
        caplog.clear()
        with caplog.at_level("WARNING", logger="bdnex.api.memtrace"):
            memtrace.report("second").join()  # (the first look at the lines has nothing to compare with)
            kept = [bytes(10_000) for _ in range(300)]  # ~3 MB held from one line of this test
            memtrace.report("third").join()
        text = "\n".join(r.getMessage() for r in caplog.records)
        assert "nothing to compare with yet" in text
        assert "memory by line of code, after third:" in text and "test_web_features.py" in text and "MiB" in text  # the line that holds it is named
        assert kept
    finally:
        tracemalloc.stop()
        memtrace._before = None



def test_a_server_keeps_the_output_of_the_last_finished_tasks_only(env, monkeypatch):
    import time

    from bdnex.api import jobs as jobs_module
    from bdnex.api.jobs import JobManager

    settings, book, album = env
    monkeypatch.setattr(jobs_module, "KEEP_FINISHED", 5)
    manager = JobManager(settings)
    for n in range(12):
        manager.submit(f"Task {n}", lambda out: out.write("line\\n") and None)
        for _ in range(200):
            if not manager.busy() and not manager.queued():
                break
            time.sleep(0.02)
    for _ in range(1000):  # (the last task is forgotten a moment after it frees the slot, once the memory report of the task is made: slow in a big process, as under coverage)
        if len(manager.jobs) == 5:
            break
        time.sleep(0.02)
    assert len(manager.jobs) == 5
    assert [job.label for job in manager.all()] == [f"Task {n}" for n in (11, 10, 9, 8, 7)]  # the newest are the ones kept


def test_server_memory_in_the_log_is_always_in_mebibytes():
    """`1.0 GiB` for everything between 1024 and 1126 MiB made the figures of a log useless for seeing a change."""
    from bdnex.formatting import mebibytes

    assert mebibytes(1023 * 2**20 + 2**19) == "1023.5 MiB"
    assert mebibytes(1030 * 2**20) == "1030.0 MiB"  # (not "1.0 GiB")
    assert mebibytes(0) == "0.0 MiB"


def test_malloc_in_use_follows_what_is_held_not_the_size_of_the_process():
    """The number that tells a leak from fragmentation: it rises when somebody keeps memory and falls when it is freed.

    Measured in a fresh process: malloc's counter is the whole process's, and in a busy test run other threads (the album list being built, a task)
    move it by tens or hundreds of MB while this measures, in either direction. That made this test fail now by too little, now by too much."""
    import subprocess
    import sys

    from bdnex.formatting import malloc_in_use

    if not sys.platform.startswith("linux") or not malloc_in_use():
        pytest.skip("glibc")
    code = (
        "from bdnex.formatting import malloc_in_use, trim_heap\n"
        "before = malloc_in_use()\n"
        "held = bytes(40 << 20)\n"  # over glibc's largest mmap threshold (32 MB): a mapping of its own, counted at once
        "peak = malloc_in_use()\n"
        "del held\n"
        "trim_heap(force=True)\n"
        "print(peak - before, peak - malloc_in_use())\n")
    rose, fell = map(int, subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=60).stdout.split())
    assert rose > 30 << 20 and fell > 30 << 20  # (the 40 MB: up when held, down when given back)


def test_the_task_end_line_splits_malloc_into_big_blocks_and_says_which_kinds_of_object_grew(env, caplog):
    import time

    from bdnex.api.jobs import JobManager
    from bdnex.formatting import malloc_in_big_blocks, object_growth

    settings, book, album = env
    kept = []

    def work(out):
        kept.extend([n] for n in range(5000))  # a task that leaves 5,000 lists behind (a dict of numbers is not tracked by the collector)
        out.write("hi\n")

    manager = JobManager(settings)
    with caplog.at_level("WARNING", logger="bdnex.api"):
        for label, task in (("First", lambda out: out.write("hi\n")), ("Second", work)):
            manager.submit(label, task)
            for _ in range(3000):
                if any(r.getMessage().startswith(("task done", "task failed")) and label in r.getMessage() for r in caplog.records):
                    break
                time.sleep(0.02)
        for _ in range(3000):  # (the line about the kinds that grew comes just after "task done")
            if any("Python objects that grew" in r.getMessage() for r in caplog.records):
                break
            time.sleep(0.02)
    messages = [r.getMessage() for r in caplog.records]
    assert any("big blocks" in m and "Python blocks" in m for m in messages if m.startswith("task done"))
    # (the first task had nothing to compare with; which kind grows most depends on what the process held before, so any kind named will do)
    assert any(m.startswith("  Python objects that grew since the task before:") and re.search(r"\w \+[\d,]+", m) for m in messages)
    assert malloc_in_big_blocks()[1] >= 0 and object_growth() is not None and kept


def test_an_unattended_move_sends_the_converted_original_to_the_trash():
    """The Library's write/move asks nothing by default; the flag makes 'ask' mean 'trash' for a converted original."""
    from bdnex.api import jobs
    build = lambda **o: jobs.SPECS["move"].build({"preview": False, "query": ["id:1"], **o}, None)[1]
    assert build(delete_originals=True)[:2] == ["--force", "--delete-originals"]
    assert "--delete-originals" not in build()  # not asked for: the original is kept, as before
    assert "--delete-originals" not in build(delete_originals=True, interactive=True)  # asking: the question stays


def test_the_erase_originals_tick_reaches_the_command_in_a_preview_and_a_real_run_asking_or_not():
    from bdnex.api import jobs
    for name in ("write", "move", "convert", "repair"):
        build = lambda **o: jobs.SPECS[name].build({"query": ["id:1"], **o}, None)[1]
        assert "--erase-originals" in build(preview=True, erase_originals=True)  # the estimate then says what it needs without the originals
        assert "--erase-originals" in build(preview=False, erase_originals=True)
        assert "--erase-originals" in build(preview=False, erase_originals=True, interactive=True)  # it settles the question by itself
        assert "--erase-originals" not in build(preview=False)  # not ticked: the original still goes to the trash


def test_progress_of_a_task_is_the_last_counted_file():
    from types import SimpleNamespace
    from bdnex.api import jobs
    job = SimpleNamespace(lines=["Moving 38 file(s)", "[11/38] ● moved  a.cbz", "    from  x", "    139.8 s", "[12/38] ● moved  b.cbz", "    63 s"])
    assert jobs.progress_of(job) == "12/38"
    assert jobs.progress_of(SimpleNamespace(lines=["Reading", "done"])) == ""


def test_progress_of_a_task_takes_the_real_count_when_files_are_worked_on_side_by_side():
    from types import SimpleNamespace
    from bdnex.api import jobs
    lines = ["\u2026 0 of 4 file(s) done", "\u2026 2 of 4 file(s) done", "\u2026 3 of 4 file(s) done"]
    assert jobs.progress_of(SimpleNamespace(lines=lines)) == "3/4"
    # the results come in file order, after the real count: the bar never goes back
    assert jobs.progress_of(SimpleNamespace(lines=[*lines, "[1/4] \u25cf moved  a.cbz", "    45 s"])) == "3/4"
    assert jobs.progress_of(SimpleNamespace(lines=[*lines, "\u2026 4 of 4 file(s) done", "[4/4] \u25cf moved  d.cbz"])) == "4/4"


def test_the_editions_task_previews_then_downloads_and_records_for_the_ticked_files():
    """The Library's action on the ticked files: the preview is read only; a real run fetches the missing edition covers and records the clear ones."""
    from bdnex.api import jobs
    spec = jobs.SPECS["editions"]
    assert spec.writes and spec.lane == "covers" and not spec.exclusive
    assert spec.build({"preview": True, "query": ["fileid:3,7"]}, None)[1] == ["--editions", "fileid:3,7"]
    assert spec.build({"preview": False, "query": ["fileid:3,7"]}, None)[1] == ["--fix", "--editions", "--fetch", "fileid:3,7"]


def _until(condition, what):
    for _ in range(200):
        if condition():
            return
        time.sleep(0.05)
    raise AssertionError(what)


@pytest.mark.parametrize("fails", [False, True])
def test_the_language_model_is_let_go_when_a_task_ends_even_one_that_failed(env, monkeypatch, fails):
    """It is about 450 MB, and the server held it from the first import until it was restarted."""
    from bdnex.api import jobs
    from bdnex.importer import textmodel

    settings, _, _ = env
    key = ("/models", os.getpid())
    monkeypatch.setattr(textmodel, "_LOADED", {})
    manager = jobs.JobManager(settings, store=settings.library_path.with_name("m.json"))

    def work(log):
        textmodel._LOADED[key] = object()  # an import that loaded it
        if fails:
            raise RuntimeError("a damaged file")

    job = manager.submit("Import", work)
    _until(lambda: job.status not in ("queued", "running") and key not in textmodel._LOADED, "the model is still held")
    assert job.status == ("failed" if fails else "done")


def test_the_language_model_stays_while_another_task_is_still_running(env, monkeypatch):
    import threading

    from bdnex.api import jobs
    from bdnex.importer import textmodel

    settings, _, _ = env
    key = ("/models", os.getpid())
    monkeypatch.setattr(textmodel, "_LOADED", {key: object()})
    go_on = threading.Event()
    monkeypatch.setitem(jobs.SPECS, "slow", jobs.Spec("slow", False, lambda options, settings: (lambda out: go_on.wait(10) and 0, [])))
    manager = jobs.JobManager(settings, store=settings.library_path.with_name("m2.json"))
    slow = manager.start("slow")
    waiting = manager.submit("Link a file", lambda log: None)
    assert waiting.status == "queued"
    go_on.set()
    # the slow one ends with the other still to run: the model is let go once, by the last
    _until(lambda: slow.status == "done" and waiting.status == "done" and key not in textmodel._LOADED, "the model is still held")

    go_on.clear()
    running = manager.start("slow")
    textmodel._LOADED[key] = object()
    manager._release_the_model()
    assert key in textmodel._LOADED  # in use by the running task
    go_on.set()
    _until(lambda: running.status == "done" and key not in textmodel._LOADED, "the model is still held")


def test_a_model_that_failed_to_load_is_not_tried_again_after_each_task(monkeypatch):
    from bdnex.importer import textmodel

    key = ("/nowhere", os.getpid())
    monkeypatch.setattr(textmodel, "_LOADED", {key: None})
    assert textmodel.release() is False and textmodel._LOADED == {key: None}
