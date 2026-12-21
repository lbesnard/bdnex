"""Watching the import sources: an automatic, question-free import, only when it is wanted and possible."""

import io
import os
import time

import pytest
import yaml

pytest.importorskip("fastapi")

from api.test_web_features import env, wait  # noqa: E402,F401
from bdnex.api import jobs  # noqa: E402
from bdnex.api.watch import FIRST_LOOK, POLL, Watcher  # noqa: E402
from bdnex.config import build_settings  # noqa: E402
from bdnex.ui import import_cmd  # noqa: E402


def watching(settings, tmp_path, enabled=True, sources=True, interval=15, mode="copy"):
    inbox = tmp_path / "inbox"
    inbox.mkdir(exist_ok=True)
    user = {"config_version": 2, "collection_path": str(settings.collection_path), "library": str(settings.library_path),
            "watch": {"enabled": enabled, "interval": interval}}
    if sources:
        user["import"] = {"sources": [{"path": str(inbox), "mode": mode, "name": "inbox"}]}
    return build_settings(user)[0]


def test_nothing_starts_unless_watching_is_on_and_there_is_a_source(env, tmp_path):
    settings, book, album = env
    off = watching(settings, tmp_path, enabled=False)
    assert Watcher(off, jobs.JobManager(off, store=tmp_path / "h1.sqlite")).look() is False
    nothing = watching(settings, tmp_path, sources=False)
    assert Watcher(nothing, jobs.JobManager(nothing, store=tmp_path / "h2.sqlite")).look() is False


def test_a_look_starts_a_question_free_import_of_the_sources(env, tmp_path):
    settings, book, album = env
    on = watching(settings, tmp_path)
    manager = jobs.JobManager(on, store=tmp_path / "h.sqlite")
    watcher = Watcher(on, manager)
    assert watcher.look() is True
    job = manager.get(watcher.last_job)
    assert job.command == "watch" and job.interactive is False
    assert job.argv == ["--sources", "--unattended", "--settled", "60"]  # no "-n": a real run, nothing asked, and a file still being copied waits
    wait_for(manager, job.id)
    assert manager.get(job.id).status in ("done", "failed")  # (there is no album list here: it says so and stops)


def wait_for(manager, job_id):
    import time
    for _ in range(200):
        if manager.get(job_id).status != "running":
            return
        time.sleep(0.05)
    raise AssertionError("the watch did not finish")


def test_a_look_is_skipped_while_another_task_runs(env, tmp_path, monkeypatch):
    settings, book, album = env
    on = watching(settings, tmp_path)
    import threading
    release = threading.Event()
    monkeypatch.setitem(jobs.SPECS, "slow", jobs.Spec("slow", False, lambda options, settings: (lambda out: release.wait(5) and 0, [])))
    manager = jobs.JobManager(on, store=tmp_path / "h.sqlite")
    running = manager.start("slow", {})
    assert Watcher(on, manager).look() is False  # busy: the next look will do
    release.set()
    wait_for(manager, running.id)


def test_the_loop_looks_after_the_first_delay_then_by_the_interval_and_re_reads_the_settings(env, tmp_path):
    settings, book, album = env
    on = watching(settings, tmp_path, interval=2)
    looks, waits = [], []

    class Fake(Watcher):
        def look(self):
            looks.append(len(waits))
            return False

    def wait(seconds):
        waits.append(seconds)
        return len(waits) > 20  # stop after a while

    watcher = Fake(on, jobs.JobManager(on, store=tmp_path / "h.sqlite"), wait=wait)
    watcher.run()
    assert all(w <= POLL for w in waits)
    assert looks[0] * POLL >= FIRST_LOOK - POLL and looks[0] * POLL <= FIRST_LOOK + POLL  # the first look is soon
    gap = (looks[1] - looks[0]) * POLL
    assert 2 * 60 - POLL <= gap <= 2 * 60 + POLL  # then every `watch.interval` minutes


def test_the_watch_job_is_not_listed_for_the_page_but_runs_like_any_task(env):
    settings, book, album = env
    assert "watch" in jobs.SPECS and jobs.SPECS["watch"].listed is False


def test_the_job_needs_a_source_and_an_import_can_be_unattended_or_only_the_skipped(env, tmp_path):
    settings, book, album = env
    with pytest.raises(jobs.JobError, match="no import source"):
        jobs.SPECS["import"].build({"sources": True, "preview": False, "unattended": True}, settings)
    on = watching(settings, tmp_path)
    _, argv = jobs.SPECS["import"].build({"sources": True, "preview": False, "unattended": True, "skipped": True}, on)
    assert argv == ["--skipped", "--sources", "--unattended"]


def test_unattended_import_asks_nothing_and_leaves_the_unsure_files_for_you(tmp_path, monkeypatch):
    """`--unattended` gives the session no prompter: a file that is not a confident match is skipped, never asked."""
    captured = {}

    class Session:
        def __init__(self, library, source, settings, prompter=None, **kw):
            captured["prompter"] = prompter

        def run(self, paths):
            raise SystemExit(0)

    conf = tmp_path / "c.yaml"
    conf.write_text(yaml.safe_dump({"config_version": 2, "collection_path": str(tmp_path / "comics"), "library": str(tmp_path / "l.sqlite")}))
    monkeypatch.setenv("BDNEX_CONFIG", str(conf))
    (tmp_path / "comics").mkdir()
    monkeypatch.setattr(import_cmd, "ImportSession", Session)
    monkeypatch.setattr(import_cmd, "ensure_album_list", lambda *a, **k: True)
    monkeypatch.setattr(import_cmd, "create_source", lambda *a, **k: type("S", (), {"name": "bedetheque", "is_ready": lambda s: True})())
    for flags, expected in (([], "asks"), (["--unattended"], None)):
        captured.clear()
        with pytest.raises(SystemExit):
            import_cmd.run([*flags, str(tmp_path / "comics")], out=io.StringIO())
        assert (captured["prompter"] is None) == (expected is None)


def test_a_look_that_raises_does_not_end_the_watch_and_failures_lengthen_the_wait(env, tmp_path):
    settings, book, album = env
    on = watching(settings, tmp_path, interval=2)
    waits, looks = [], []

    def wait(seconds):
        waits.append(seconds)
        return len(waits) > 14  # stop after a few rounds

    class Broken(Watcher):
        def look(self):
            looks.append(1)
            raise RuntimeError("the settings page is being written")

    watcher = Broken(on, jobs.JobManager(on, store=tmp_path / "h.sqlite"), wait=wait)
    watcher.run()  # used to die at the first look, silently
    assert len(looks) >= 2 and watcher.failures >= 2
    assert max(waits) <= POLL  # (it waits in short steps whatever the delay)


def test_a_run_that_failed_doubles_the_wait_and_a_success_resets_it(env, tmp_path):
    settings, book, album = env
    on = watching(settings, tmp_path)
    manager = jobs.JobManager(on, store=tmp_path / "h.sqlite")
    watcher = Watcher(on, manager)
    ended = type("Job", (), {"status": "failed"})()
    manager.get = lambda job_id: ended
    watcher.last_job = 1
    watcher._learn_from_last_run()
    watcher._learn_from_last_run()
    assert watcher.failures == 2
    ended.status = "done"
    watcher._learn_from_last_run()
    assert watcher.failures == 0


def test_no_run_is_started_while_none_of_the_sources_is_there(env, tmp_path):
    settings, book, album = env
    on = watching(settings, tmp_path)
    import shutil

    shutil.rmtree(tmp_path / "inbox")  # the disk is not mounted
    manager = jobs.JobManager(on, store=tmp_path / "h.sqlite")
    watcher = Watcher(on, manager)
    assert watcher.look() is False and watcher.last_job is None and manager.get(1) is None


def _fresh_comic(folder, name="a.cbz"):
    import zipfile

    with zipfile.ZipFile(folder / name, "w") as z:
        z.writestr("1.jpg", b"x")
    return folder / name


def test_the_import_folders_say_what_is_new_still_changing_or_skipped(env, tmp_path):
    from bdnex.importer import arrivals
    from bdnex.library import Library

    settings, book, album = env
    on = watching(settings, tmp_path)
    inbox = tmp_path / "inbox"
    fresh = _fresh_comic(inbox, "fresh.cbz")
    old = _fresh_comic(inbox, "old.cbz")
    import os
    import time

    os.utime(old, (time.time() - 7200, time.time() - 7200))
    with Library.for_settings(on) as lib:
        got = arrivals.look(lib, on, settle=0)
        assert got["counts"] == {"imported": 0, "skipped": 0, "changing": 0, "new": 2, "clearable": 0, "corrupted": 0, "duplicate": 0, "failed": 0}
        got = arrivals.look(lib, on, settle=3600)  # (the change time of both is just now: neither has stood still for an hour)
        assert got["counts"]["changing"] == 2 and got["counts"]["new"] == 0
        assert {f["name"] for f in got["files"]["changing"]} == {"fresh.cbz", "old.cbz"} and got["sources"][0]["present"] is True
        lib.log_import(str(fresh), "skipped")  # an import that could not decide: it needs you, whatever its age
        got = arrivals.look(lib, on, settle=0)
        assert got["counts"]["skipped"] == 1 and got["counts"]["new"] == 1 and got["files"]["skipped"][0]["name"] == "fresh.cbz"


def test_look_now_starts_the_import_even_when_the_watch_is_off_and_does_not_start_two(env, tmp_path):
    settings, book, album = env
    off = watching(settings, tmp_path, enabled=False)
    manager = jobs.JobManager(off, store=tmp_path / "h.sqlite")
    watcher = Watcher(off, manager)
    assert watcher.look() is False  # the timer does nothing while the watch is off
    assert watcher.look(now=True) is True and watcher.last_at is not None
    job = manager.get(watcher.last_job)
    assert job.command == "watch" and job.argv == ["--sources", "--unattended", "--settled", "60"]
    if job.status in ("running", "queued"):
        assert watcher.look(now=True) is False and "already" in watcher.reason  # one at a time
    nothing = watching(settings, tmp_path, sources=False)
    again = Watcher(nothing, jobs.JobManager(nothing, store=tmp_path / "h2.sqlite"))
    assert again.look(now=True) is False and "no import source" in again.reason


def test_the_imports_page_answers_and_look_now_needs_changes_on(env, tmp_path):
    from api.test_web_more import HEADERS, client

    settings, book, album = env
    on = watching(settings, tmp_path)
    _fresh_comic(tmp_path / "inbox")
    web = client(on)  # read only
    data = web.get("/api/imports").json()
    assert data["watch"]["enabled"] is True and data["watch"]["settle"] == 60 and data["sources"][0]["name"] == "inbox"
    assert data["counts"]["changing"] == 1 and data["files"]["changing"][0]["name"] == "a.cbz"  # (just written: still changing)
    assert data["runs"] == [] and data["unsorted"]["count"] == 0
    assert web.post("/api/imports/look", json={}, headers=HEADERS).status_code == 403
    web = client(on, allow_changes=True)
    got = web.post("/api/imports/look", json={}, headers=HEADERS).json()
    assert got["started"] is True and isinstance(got["job"], int)
    assert web.post("/api/imports/look", json={}, headers=HEADERS).json()["started"] in (True, False)


def test_a_file_the_library_has_or_copied_is_counted_as_imported_and_long_lists_are_cut(env, tmp_path, monkeypatch):
    import zipfile

    from bdnex.importer import arrivals
    from bdnex.library import Library

    settings, book, album = env
    on = watching(settings, tmp_path)
    inbox = tmp_path / "inbox"
    for name in ("copied.cbz", "mine.cbz", "x.cbz", "y.cbz"):
        with zipfile.ZipFile(inbox / name, "w") as z:
            z.writestr("1.jpg", name.encode() * 50)
    with Library.for_settings(on) as lib:
        lib.add_file(str(inbox / "mine.cbz"))  # (a file the library has under that very path: a source whose files are indexed in place)
        copy = tmp_path / "in-collection.cbz"
        copy.write_bytes((inbox / "copied.cbz").read_bytes())
        lib.add_file(str(copy))
        lib.record_origin(str(copy), str(inbox / "copied.cbz"), 1, 1.0)
        got = arrivals.look(lib, on, settle=0)
        assert got["counts"] == {"imported": 2, "skipped": 0, "changing": 0, "new": 2, "clearable": 0, "corrupted": 0, "duplicate": 0, "failed": 0}
        monkeypatch.setattr(arrivals, "LIST_MAX", 1)
        got = arrivals.look(lib, on, settle=0)
        assert got["counts"]["new"] == 2 and len(got["files"]["new"]) == 1  # counted, not all named



def test_a_skipped_file_can_be_recorded_as_it_is_from_the_page(env, tmp_path):
    """No metadata online, or none wanted: the file goes in the library where it is (no album, nothing changed) and leaves the skipped list."""
    import time

    from api.test_web_more import HEADERS, client
    from bdnex.library import Library

    settings, book, album = env
    on = watching(settings, tmp_path)
    stuck = _fresh_comic(tmp_path / "inbox", "no-metadata.cbz")
    before = stuck.read_bytes()
    with Library.for_settings(on) as lib:
        lib.log_import(str(stuck), "skipped")
    web = client(on, allow_changes=True)
    assert web.get("/api/imports").json()["counts"]["skipped"] == 1
    job = web.post("/api/jobs", json={"command": "record", "queue": True, "preview": False, "paths": [str(stuck)]}, headers=HEADERS).json()["id"]
    for _ in range(200):
        if web.get(f"/api/jobs/{job}").json()["status"] not in ("queued", "running"):
            break
        time.sleep(0.05)
    assert web.get(f"/api/jobs/{job}").json()["status"] == "done"
    counts = web.get("/api/imports").json()["counts"]
    assert counts["skipped"] == 0 and counts["imported"] == 1  # it is in the library now
    assert stuck.read_bytes() == before and stuck.exists()  # and untouched, in its folder
    with Library.for_settings(on, readonly=True) as lib:
        assert lib.get_file(str(stuck))["album_id"] is None  # no album: it is edited by hand
    outside = web.post("/api/jobs", json={"command": "record", "queue": True, "preview": False, "paths": ["/etc/hostname"]}, headers=HEADERS)
    assert outside.status_code == 400  # only inside the collection or a source


def test_the_docker_example_config_is_valid_and_watches_an_inbox():
    """`examples/docker/bdnex.yaml` is copied by users: it must load, and turn the watch on over a source."""
    from pathlib import Path

    from bdnex.config import build_settings

    path = Path(__file__).resolve().parent.parent / "examples" / "docker" / "bdnex.yaml"
    settings, _warnings, _merged = build_settings(yaml.safe_load(path.read_text()))
    assert settings.watch.enabled and [s.path for s in settings.import_.sources] == ["/inbox"]


def test_the_files_list_and_its_filters_can_be_limited_to_a_window_and_a_run_lists_its_files(env, tmp_path):
    import time

    from api.test_web_more import client
    from bdnex.library import Library

    settings, book, album = env
    web = client(settings)
    everything = web.get("/api/browse/files").json()["count"]
    with Library.for_settings(settings) as lib:
        lib.conn.execute("UPDATE files SET added = datetime('now', '-40 days')")
        lib.conn.commit()
    assert web.get("/api/browse/files", params={"scope": "last 7 days"}).json()["count"] == 0 < everything
    assert web.get("/api/browse/files", params={"scope": "any time"}).json()["count"] == everything
    assert web.get("/api/browse/ids", params={"scope": "last day"}).json()["count"] == 0
    groups = {g["name"] for g in web.get("/api/browse/facets", params={"scope": "last 30 days"}).json()["groups"]}
    assert "Added" not in groups and "Colour" in groups
    assert web.get("/api/browse/files", params={"scope": "last century"}).status_code == 400

    with Library.for_settings(settings) as lib:  # a run: what the import log says between its start and its end
        lib.log_import(str(book), "tagged", 95.0, album)
        lib.log_import(str(tmp_path / "x" / "stuck.cbz"), "skipped")
    from bdnex.api import imports_api

    fake = type("J", (), {"started": time.time() - 30, "finished": time.time() + 5, "files": [], "lines": ["\x1b[31mstuck.cbz: no album found\x1b[0m", "See everything with `bdnex ls --long`", "Error: boom"]})()
    assert imports_api._summaries(settings, [type("R", (), {"id": 7, "started": fake.started, "finished": fake.finished})()]) == {7: {"imported": 1, "skipped": 1}}
    items = imports_api._run_items(settings, fake)
    assert [(i["name"], i["outcome"]) for i in items] == [(os.path.basename(book), "imported"), ("stuck.cbz", "skipped")]
    assert items[1]["why"] == "no album found" and items[0]["score"] == 95.0
    assert imports_api._problems(fake) == ["Error: boom"]  # (not the closing advice about the command line)
    both = ["failed: stuck.cbz - not a CBZ, CBR or PDF file", "Error: boom"]
    assert imports_api._unexplained(both, items) == ["Error: boom"]  # (stuck.cbz is listed with its reason: its line is not said twice)


def test_the_ticked_files_can_be_moved_to_the_trash_from_the_library_page(env, tmp_path):
    import os

    from api.test_web_more import HEADERS, client
    from bdnex.library import Library

    settings, book, album = env
    web = client(settings)
    with Library.for_settings(settings, readonly=True) as lib:
        file_id = lib.get_file(book)["id"]
    assert web.post("/api/browse/trash", json={"file_ids": [file_id]}, headers=HEADERS).status_code == 403  # read only
    web = client(settings, allow_changes=True)
    got = web.post("/api/browse/trash", json={"file_ids": [file_id, 99999]}, headers=HEADERS).json()
    assert got["trashed"] == 1 and got["left_count"] == 1 and not os.path.exists(book)
    with Library.for_settings(settings, readonly=True) as lib:
        assert lib.get_file(book) is None  # out of the library, in the trash (restorable from the Trash page)
    assert web.get("/api/trash").json()["count"] >= 1


def test_the_imports_page_walks_the_folders_once_not_at_every_poll(env, tmp_path, monkeypatch):
    """The page asks every 15 s: on a network mount each look is a round trip per file, so the answer is kept for a few seconds (and dropped when a task starts or ends)."""
    from api.test_web_more import client
    from bdnex.importer import arrivals

    settings, book, album = env
    on = watching(settings, tmp_path)
    _fresh_comic(tmp_path / "inbox")
    web = client(on)
    looks = []
    real = arrivals.look
    monkeypatch.setattr(arrivals, "look", lambda *a, **k: looks.append(1) or real(*a, **k))
    first = web.get("/api/imports").json()
    assert web.get("/api/imports").json()["counts"] == first["counts"] and len(looks) == 1
    from bdnex.api import imports_api
    monkeypatch.setattr(imports_api, "LOOK_KEPT", -1)  # (kept for no time: it looks again)
    web.get("/api/imports")
    assert len(looks) == 2


def test_the_scope_accepts_a_run_and_nothing_else(env, tmp_path):
    from api.test_web_more import client

    settings, book, album = env
    web = client(watching(settings, tmp_path))
    assert web.get("/api/browse/files", params={"scope": "run:1764972000:1764972100"}).status_code == 200
    assert web.get("/api/browse/files", params={"scope": "run:1;drop:2"}).status_code == 400


def test_a_run_lists_every_file_it_says_as_data_not_only_what_was_logged(env, tmp_path):
    """A file skipped or found in the library at an earlier run is remembered, not logged again: the run still looked at it, and the page shows all of them."""
    from bdnex.api.imports_api import _run_items, _summaries

    files = [{"name": "one.cbz", "outcome": "skipped", "score": None, "why": "skipped earlier; moved to the holding folder", "album": None},
             {"name": "two.cbz", "outcome": "duplicate", "score": None, "why": "already in the library (the identical file)", "album": None},
             {"name": "three.cbz", "outcome": "imported", "score": 96.0, "why": "", "album": "Nains T3 Le trésor"},
             {"name": "four.cbz", "outcome": "already", "score": None, "why": "not fetched yet", "album": None}]

    class Job:
        id, lines = 7, ["(what it printed for a person)"]
    Job.files = files
    settings, book, album = env
    assert _run_items(settings, Job()) == files
    assert _summaries(settings, [Job()]) == {7: {"skipped": 1, "duplicate": 1, "imported": 1}}  # (`already` is not a thing a run did)


def test_a_run_of_an_older_bdnex_has_only_the_import_log_to_go_by(env, tmp_path):
    from bdnex.api.imports_api import _run_items
    from bdnex.library import Library

    settings, book, album = env
    with Library.for_settings(settings) as lib:
        lib.log_import(str(tmp_path / "old.cbz"), "skipped", 71, note="best guess scored 71")

    class Job:
        id, lines, files, started, finished = 3, ["● skipped  1 file(s)", "    old.cbz"], [], time.time() - 5, time.time() + 5
    assert [(i["name"], i["outcome"]) for i in _run_items(settings, Job())] == [("old.cbz", "skipped")]


def test_the_files_of_a_run_are_kept_in_the_history_and_survive_a_restart(env, tmp_path):
    from bdnex.api import jobs
    from bdnex.library.task_history import TaskHistory

    settings, book, album = env
    history = TaskHistory(tmp_path / "t.sqlite")
    files = [{"name": "a.cbz", "outcome": "rejected", "score": None, "why": "not a CBZ, CBR or PDF file", "album": None}]
    history.save({"id": 1, "command": "import", "label": "x", "argv": [], "status": "done", "started": 1.0, "finished": 2.0, "exit_code": 0, "lines": ["hi"], "files": files})
    history.save({"id": 2, "command": "import", "label": "y", "argv": [], "status": "done", "started": 1.0, "finished": 2.0, "exit_code": 0, "lines": ["hi"]})  # (no files)
    assert history.get(1)["files"] == files and history.get(2)["files"] == [] and history.page()[0]["files"] == []
    import sqlite3
    with sqlite3.connect(tmp_path / "t.sqlite") as conn:  # a history made before the column existed is brought up to date, and what it holds stays
        conn.execute("ALTER TABLE runs DROP COLUMN files")
    older = TaskHistory(tmp_path / "t.sqlite")
    assert older.get(1)["lines"] == ["hi"] and older.get(1)["files"] == []
    assert jobs.Job(5, "import", "x", [], files=files).files == files


def test_files_found_in_the_library_can_be_trashed_from_the_imports_page(env, tmp_path):
    from api.test_web_more import HEADERS, client
    from bdnex.library import Library

    settings, book, album = env
    on = watching(settings, tmp_path, mode="move")
    twin = _fresh_comic(tmp_path / "inbox", "twin.cbz")
    other = _fresh_comic(tmp_path / "inbox", "other.cbz")  # never looked at by an import: not a duplicate
    with Library.for_settings(on) as lib:
        lib.log_import(str(twin), "duplicate")
    ask = lambda web, *paths: web.post("/api/imports/trash", json={"paths": [str(p) for p in paths]}, headers=HEADERS)  # noqa: E731
    assert ask(client(on), twin).status_code == 403  # (read only)
    web = client(on, allow_changes=True)
    got = ask(web, twin, other, tmp_path / "elsewhere.cbz").json()
    assert got["trashed"] == 1 and got["left_count"] == 2 and not twin.exists()
    assert other.exists()  # only what an import found in the library already
    assert web.get("/api/trash").json()["count"] >= 1  # restorable
    assert web.get("/api/imports").json()["counts"]["duplicate"] == 0  # (the look is read again, not kept)


def test_a_copy_source_is_never_trashed_from_the_imports_page(env, tmp_path):
    from api.test_web_more import HEADERS, client
    from bdnex.library import Library

    settings, book, album = env
    on = watching(settings, tmp_path)  # a copy source
    twin = _fresh_comic(tmp_path / "inbox", "twin.cbz")
    with Library.for_settings(on) as lib:
        lib.log_import(str(twin), "duplicate")
    got = client(on, allow_changes=True).post("/api/imports/trash", json={"paths": [str(twin)]}, headers=HEADERS).json()
    assert got["trashed"] == 0 and twin.exists() and "only copied from" in got["left"][0]


def test_a_file_of_the_inbox_is_compared_with_the_library_files_it_may_duplicate(env, tmp_path):
    from api.test_web_more import client
    from bdnex.library import Library

    settings, book, album = env
    on = watching(settings, tmp_path, mode="move")
    twin = _fresh_comic(tmp_path / "inbox", "twin.cbz")
    with Library.for_settings(on) as lib:
        album_id = lib.get_file(str(book))["album_id"]
        lib.log_import(str(twin), "duplicate", 95, album_id)
    web = client(on)
    got = web.get("/api/imports/compare", params={"path": str(twin)}).json()
    assert got["file"]["name"] == "twin.cbz" and got["file"]["format"] == "cbz" and got["file"]["pages"] == 1
    mine = [o for o in got["others"] if o["file_id"] and o["how"] == "its album"]
    assert mine and mine[0]["suggestion"] in ("inbox", "library") and mine[0]["reason"] and mine[0]["size"] > 0  # the library file of that album, with a verdict
    assert web.get("/api/imports/compare", params={"path": str(book)}).status_code == 404  # (a library file is not under an import folder)
    assert web.get("/api/imports/cover", params={"path": "/etc/passwd"}).status_code == 404


def test_the_comparison_of_an_identical_file_lists_only_the_identical_one(env, tmp_path):
    import shutil

    from api.test_web_more import client
    from bdnex.library import Library

    settings, book, album = env
    on = watching(settings, tmp_path, mode="move")
    twin = tmp_path / "inbox" / "twin.cbz"
    shutil.copy(book, twin)  # the very same bytes as a library file
    with Library.for_settings(on) as lib:
        lib.log_import(str(twin), "duplicate", 95, lib.get_file(str(book))["album_id"])
    others = client(on).get("/api/imports/compare", params={"path": str(twin)}).json()["others"]
    assert [o["how"] for o in others] == ["the identical file"] and others[0]["relation"] == "identical"  # (not its album's other files, not the closest names)


def test_a_run_that_has_not_ended_says_how_far_it_is(env):
    from bdnex.api import imports_api

    job = type("J", (), {"status": "running", "lines": ["Step 1/2  Matching 51 file(s) to albums", "[12/51] 23%  about 4 min left", "failed: x.cbz - not a CBZ"]})()
    assert imports_api._progress(job) == "12 of 51 file(s) (23%)"
    job.status = "done"
    assert imports_api._progress(job) == ""
    job.status, job.lines = "running", ["starting"]
    assert imports_api._progress(job) == ""


def test_the_history_looks_a_file_up_in_the_import_log_with_its_reason(env, tmp_path):
    from api.test_web_more import client
    from bdnex.library import Library

    settings, book, album = env
    on = watching(settings, tmp_path, mode="move")
    with Library.for_settings(on) as lib:
        lib.log_import(str(tmp_path / "inbox" / "Broken one.cbz"), "rejected", note="not a CBZ, CBR or PDF file")
        lib.log_import(str(tmp_path / "inbox" / "Fine.cbz"), "skipped", 71, note="best guess scored 71")
    web = client(on)
    got = web.get("/api/imports/history", params={"q": "broken"}).json()["items"]
    assert [(i["name"], i["outcome"], i["why"]) for i in got] == [("Broken one.cbz", "rejected", "not a CBZ, CBR or PDF file")]
    assert len(web.get("/api/imports/history").json()["items"]) == 2 and web.get("/api/imports/history", params={"q": "%"}).json()["items"] == []  # (a wildcard is not one)


def test_the_import_says_what_became_of_each_file_as_data_for_the_page(tmp_path, monkeypatch):
    """The page's list of a run is not read back from the lines the command printed: the command hands it the files (`out.record_files`)."""
    from bdnex.importer.session_types import ImportReport, ImportResult

    conf = tmp_path / "c.yaml"
    conf.write_text(yaml.safe_dump({"config_version": 2, "collection_path": str(tmp_path / "comics"), "library": str(tmp_path / "l.sqlite")}))
    monkeypatch.setenv("BDNEX_CONFIG", str(conf))
    (tmp_path / "comics").mkdir()
    from bdnex.library import Library
    with Library.for_settings(build_settings(yaml.safe_load(conf.read_text()))[0]):
        pass
    results = [ImportResult("/x/broken.cbz", "failed", note="not a CBZ, CBR or PDF file", rejected=True), ImportResult("/x/site.cbz", "failed", note="timeout after 30 s"),
               ImportResult("/x/new.cbz", "pretend", score=95.6), ImportResult("/x/done.cbz", "tagged", score=96.2), ImportResult("/x/old.cbz", "already", note="already imported"),
               ImportResult("/x/part.cbz", "partial", score=88.0, note="not fetched yet")]

    class Session:
        def __init__(self, *a, **k):
            pass

        def run(self, paths):
            return ImportReport(results=results)

    class Out(io.StringIO):
        def record_files(self, items):
            self.items = items

    monkeypatch.setattr(import_cmd, "ImportSession", Session)
    monkeypatch.setattr(import_cmd, "ensure_album_list", lambda *a, **k: True)
    monkeypatch.setattr(import_cmd, "create_source", lambda *a, **k: type("S", (), {"name": "bedetheque", "is_ready": lambda s: True})())
    out = Out()
    import_cmd.run(["-n", "--unattended", str(tmp_path / "comics")], out=out)
    got = {i["name"]: (i["outcome"], i["score"], i["why"]) for i in out.items}
    assert got == {"broken.cbz": ("rejected", None, "not a CBZ, CBR or PDF file"), "site.cbz": ("failed", None, "timeout after 30 s"), "new.cbz": ("pretend", 96.0, ""),
                   "done.cbz": ("imported", 96.0, ""), "part.cbz": ("partial", 88.0, "not fetched yet")}  # (`already` is listed only where the command prints it, as before)
    assert "broken.cbz" in out.getvalue()  # and it still says it to a person


def test_ticked_trash_entries_are_deleted_for_good_and_the_others_stay(env, tmp_path):
    from api.test_web_more import HEADERS, client
    from bdnex import trash
    from bdnex.library import Library

    settings, book, album = env
    on = watching(settings, tmp_path, mode="move")
    inbox = tmp_path / "inbox"
    files = [_fresh_comic(inbox, f"t{i}.cbz") for i in range(3)]
    with Library.for_settings(on) as lib:
        ids = [trash.move_to_trash(lib, on, str(f), "test") for f in files]
        entries = {e["id"]: e for e in lib.trash_entries()}
    assert all(os.path.exists(e["trash_path"]) for e in entries.values())
    assert client(on).post("/api/trash/delete", json={"ids": ids[:2]}, headers=HEADERS).status_code == 403  # (read only)
    web = client(on, allow_changes=True)
    got = web.post("/api/trash/delete", json={"ids": ids[:2]}, headers=HEADERS).json()
    assert got["deleted"] == 2 and got["freed"] > 0 and got["problems"] == []
    assert not os.path.exists(entries[ids[0]]["trash_path"]) and not os.path.exists(entries[ids[1]]["trash_path"])
    assert os.path.exists(entries[ids[2]]["trash_path"])  # (not ticked: still there, and still restorable)
    assert [e["id"] for e in web.get("/api/trash").json()["items"]] == [ids[2]]


def test_trashing_inbox_files_waits_its_turn_behind_a_running_task(env, tmp_path, monkeypatch):
    """A running task may be reading those very files: the request is accepted, queued, and done by the queue (checked again when it runs)."""
    from api.test_web_more import HEADERS, client
    from bdnex.api import jobs as job_module
    from bdnex.library import Library

    settings, book, album = env
    on = watching(settings, tmp_path, mode="move")
    twin = _fresh_comic(tmp_path / "inbox", "twin.cbz")
    other = _fresh_comic(tmp_path / "inbox", "other.cbz")  # not a duplicate: refused when the job runs, as it would have been at once
    with Library.for_settings(on) as lib:
        lib.log_import(str(twin), "duplicate")
    web = client(on, allow_changes=True)
    monkeypatch.setattr(job_module.JobManager, "busy", lambda self, lane="library": True)
    got = web.post("/api/imports/trash", json={"paths": [str(twin), str(other)]}, headers=HEADERS).json()
    assert got["queued"] and got["trashed"] == 0
    monkeypatch.undo()
    job = wait(web, got["queued"], **HEADERS)
    assert job["status"] == "done" and job["result"]["trashed"] == 1 and job["result"]["left_count"] == 1
    assert not twin.exists() and other.exists()
    assert "queued" not in web.post("/api/imports/trash", json={"paths": [str(other)]}, headers=HEADERS).json()  # (nothing running: done at once, as before)
