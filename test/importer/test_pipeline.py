"""Matching in the background, the review gate and the deferred page fetch."""

import os
import time

import pytest

from bdnex.config import ConfigError, build_settings
from bdnex.importer.matching import Match
from bdnex.importer.pipeline import can_fork, match_ahead, resolve_workers
from bdnex.importer.session import PARTIAL, TAGGED
from bdnex.importer.source import Candidate
from helpers import FakeWeb, ALBUM_URL
from .test_session import Env, FakePrompter, make_settings

pytestmark = pytest.mark.skipif(not can_fork(), reason="workers are forked")


class Recorder:
    """A source that notes in a file, from whichever process runs it, each name it matches."""

    def __init__(self, log, delay=0.0):
        self.log, self.delay = log, delay

    def candidates(self, query, limit=5):
        time.sleep(self.delay)
        with open(self.log, "a") as fh:
            fh.write(query + "\n")
        if "boom" in query:
            raise RuntimeError("bad file")
        return [(Candidate("1", "https://x/1", query.lower(), None), 100.0)]


def matched_files(log):
    """Distinct files seen so far (each file is looked up with several queries)."""
    words = set(log.read_text().split()) if log.exists() else set()
    return {w for w in words if w in ("a", "b") or (w.startswith("f") and w[1:].isdigit())}


def test_results_come_back_in_order_with_errors_as_values(tmp_path):
    source = Recorder(tmp_path / "log")
    paths = [f"/c/f{i}.cbz" for i in range(10)] + ["/c/boom.cbz"]
    out = list(match_ahead(source, paths, workers=3, lookahead=4, min_parallel=0))
    assert [p for p, _ in out] == paths
    assert all(isinstance(m[0], Match) for _, m in out[:-1])
    assert isinstance(out[-1][1], RuntimeError)


def test_matching_goes_on_while_the_caller_is_busy(tmp_path):
    log = tmp_path / "log"
    stream = match_ahead(Recorder(log), [f"/c/f{i}.cbz" for i in range(30)], workers=2, lookahead=6, min_parallel=0)
    next(stream)  # the "user" now stops reading for a while
    deadline = time.time() + 10
    while time.time() < deadline and (not log.exists() or len(matched_files(log)) < 6):
        time.sleep(0.05)
    done = len(matched_files(log))
    assert 6 <= done <= 8  # the window was filled without anyone asking, and no further
    stream.close()


def test_few_files_or_one_worker_match_in_this_process(tmp_path):
    log = tmp_path / "log"
    list(match_ahead(Recorder(log), ["/c/a.cbz", "/c/b.cbz"], workers=4))  # below min_parallel
    list(match_ahead(Recorder(log), [f"/c/f{i}.cbz" for i in range(20)], workers=1))
    assert len(matched_files(log)) == 22


def test_workers_setting_resolves(monkeypatch, tmp_path):
    from bdnex.importer import pipeline

    monkeypatch.setattr(pipeline, "_CGROUP", str(tmp_path))
    monkeypatch.setattr(os, "cpu_count", lambda: 8)
    assert resolve_workers(0) == 7 and resolve_workers(1) == 1 and resolve_workers(3) == 3
    monkeypatch.setattr(os, "cpu_count", lambda: 1)
    assert resolve_workers(0) == 1


@pytest.mark.parametrize("option, value", [("workers", -1), ("lookahead", 0)])
def test_import_options_are_validated(option, value):
    with pytest.raises(ConfigError, match=option):
        build_settings({"config_version": 2, "import": {option: value}})


# ------------------------------------------------------------------ review gate
@pytest.fixture
def web():
    return FakeWeb()


def prepared(web, settings, prompter, make_cbz, **kw):
    env = Env(web, settings, prompter, **kw)
    env.source.update_sitemaps()
    env.source.album_info = lambda url, recache=False: type(env.source).album_info(env.source, ALBUM_URL, recache)
    return env, make_cbz("Nains - T01 - Redwin de la forge.cbz")


def test_without_auto_even_a_strong_match_is_confirmed_by_the_user(web, make_cbz):
    env, path = prepared(web, make_settings(**{"import": {"auto": False}}), FakePrompter("first"), make_cbz)
    env.session.run([path])
    assert env.session.prompter.asked == [("match", path)]


def test_auto_applies_strong_matches_without_asking(web, make_cbz):
    env, path = prepared(web, make_settings(), FakePrompter("first"), make_cbz)
    report = env.session.run([path])
    assert env.session.prompter.asked == [] and report.results[0].outcome == TAGGED


def test_auto_flag_overrides_the_setting(web, make_cbz):
    env, path = prepared(web, make_settings(**{"import": {"auto": False}}), FakePrompter("first"), make_cbz, auto=True)
    env.session.run([path])
    assert env.session.prompter.asked == []


def test_user_can_still_skip_in_review(web, make_cbz):
    env, path = prepared(web, make_settings(**{"import": {"auto": False}}), FakePrompter(None), make_cbz)
    assert env.session.run([path]).results[0].outcome == "skipped"


# ------------------------------------------------------------ deferred page fetch
def page_requests(web):
    return [u for u in web.calls if u == ALBUM_URL]


def test_pages_are_fetched_after_the_files_are_linked(web, make_cbz):
    env, path = prepared(web, make_settings(), None, make_cbz)
    order = []
    original_add_file = env.lib.add_analysed
    env.lib.add_analysed = lambda *a, **k: (order.append("link"), original_add_file(*a, **k))[1]
    original = env.source.album_info
    env.source.album_info = lambda *a, **k: (order.append("page"), original(*a, **k))[1]
    report = env.session.run([path])
    assert order == ["link", "page"] and report.results[0].outcome == TAGGED
    assert env.lib.get_album(report.results[0].album_id)["extra"].get("partial") is None


def test_match_only_links_from_the_sitemap_and_requests_no_page(web, make_cbz):
    env, path = prepared(web, make_settings(), None, make_cbz, steps=("match",))
    env.source.album_info = lambda *a, **k: pytest.fail("a page was requested")
    result = env.session.run([path]).results[0]
    assert result.outcome == PARTIAL and "--fetch" in result.note
    assert env.lib.get_file(path)["album_id"] == result.album_id


def test_interrupting_the_fetch_keeps_the_links(web, make_cbz):
    env, path = prepared(web, make_settings(), None, make_cbz)
    env.source.album_info = lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt())
    messages = []
    env.session.progress = messages.append
    result = env.session.run([path]).results[0]
    assert env.lib.get_file(path)["album_id"] == result.album_id
    assert any("Interrupted" in m for m in messages)


def test_matched_albums_are_completed_later_by_fetching(web, make_cbz):
    env, path = prepared(web, make_settings(), None, make_cbz, steps=("match",))
    env.session.run([path])
    env.session.steps = frozenset(["fetch"])
    assert env.session.run([path]).results[0].outcome == TAGGED


def test_pretend_never_asks(web, make_cbz):
    env, path = prepared(web, make_settings(**{"import": {"auto": False}}), FakePrompter("first"), make_cbz, pretend=True)
    result = env.session.run([path]).results[0]
    assert env.session.prompter.asked == [] and result.outcome == "pretend"


# ------------------------------------------------------------ each file is read once, ahead of the loop
@pytest.mark.parametrize("workers", [1, 3])
def test_the_workers_do_a_side_job_per_file_and_keep_its_failures(tmp_path, workers):
    def read(path):
        if "boom" in path:
            raise OSError("unreadable")
        return ("info", path)

    paths = [f"/c/f{i}.cbz" for i in range(9)] + ["/c/boom.cbz"]
    side = {}
    out = list(match_ahead(Recorder(tmp_path / "log"), paths, workers=workers, lookahead=4, min_parallel=0,
                           side=read, side_results=side))
    assert [p for p, _ in out] == paths
    assert side["/c/f3.cbz"] == ("info", "/c/f3.cbz") and isinstance(side["/c/boom.cbz"], OSError)


def test_an_import_reads_each_file_once(web, make_cbz, monkeypatch):
    """It used to open every archive four times (the check, the hash, then both again to register it)."""
    import bdnex.library.common as database  # (where `analyse_file` reads a file for the library)
    import bdnex.importer.session as session_module

    calls = {"inspect": [], "md5": []}
    real_inspect, real_md5 = database.inspect_file, database.file_md5
    monkeypatch.setattr(database, "inspect_file", lambda path: (calls["inspect"].append(path), real_inspect(path))[1])
    monkeypatch.setattr(database, "file_md5", lambda path: (calls["md5"].append(path), real_md5(path))[1])
    monkeypatch.setattr(session_module, "file_md5", lambda path: (calls["md5"].append(path), real_md5(path))[1])
    env, first = prepared(web, make_settings(), None, make_cbz, workers=1)
    second = make_cbz("Nains - T02 - La Forge.cbz")
    report = env.session.run([first, second])
    assert [r.outcome for r in report.results].count(TAGGED) >= 1
    for path in (first, second):
        assert calls["inspect"].count(path) == 1 and calls["md5"].count(path) == 1, (path, calls)
    row = env.lib.get_file(first)
    assert row["md5"] and row["page_count"]  # and the file is registered as before


def test_a_worker_stuck_on_a_file_writes_where_it_is_stuck_and_the_timeout_message_says_it(monkeypatch):
    import os
    import threading
    import time

    from bdnex.importer import pipeline

    release = threading.Event()

    def stuck(source, path, *a, **k):
        release.wait(20)  # (a real one: a lock never given back, a tool that never answers); let go once the caller has read the stack
        return []

    monkeypatch.setattr(pipeline, "find_matches", stuck)
    monkeypatch.setattr(pipeline, "HANG_DUMP", 0.2)
    monkeypatch.setattr(pipeline, "_SIDE", None)
    path, got = "/x/Le Mal de Mere.cbr", []

    def watch():  # the caller's side, while the worker is still stuck: what it reads after its timeout
        name = pipeline._hang_file(path)
        end = time.monotonic() + 15
        while time.monotonic() < end and not (os.path.exists(name) and os.path.getsize(name)):
            time.sleep(0.05)
        time.sleep(0.2)  # (the dump is written in one go; give it the end of it)
        got.append(pipeline.hang_report(path))
        release.set()

    thread = threading.Thread(target=watch)
    thread.start()
    pipeline._match_in_worker(path)
    thread.join()
    import re

    assert re.search(r"\d+ stuck < pipeline\.py:\d+ _match_one", got[0])  # the frames the worker was in, innermost first
    assert pipeline.hang_report(path) == ""  # read once, and the file is gone


def test_a_worker_that_answers_in_time_leaves_no_stack_file(monkeypatch):
    from bdnex.importer import pipeline

    monkeypatch.setattr(pipeline, "find_matches", lambda *a, **k: [])
    monkeypatch.setattr(pipeline, "_SIDE", None)
    pipeline._match_in_worker("/x/Quick.cbr")
    import os

    assert not os.path.exists(pipeline._hang_file("/x/Quick.cbr"))


def test_a_worker_that_never_answers_fails_its_file_with_where_it_was_stuck(monkeypatch):
    """End to end through the forked pool: the file fails (the run goes on) and the message carries the stack the worker wrote."""
    import time

    from bdnex.importer import pipeline

    def find(source, path, *a, **k):
        if "stuck" in path:
            time.sleep(30)  # never answers within the timeout
        return []

    monkeypatch.setattr(pipeline, "find_matches", find)
    monkeypatch.setattr(pipeline, "WORKER_TIMEOUT", 2)
    monkeypatch.setattr(pipeline, "WORKER_POLL", 0.5)
    monkeypatch.setattr(pipeline, "HANG_DUMP", 0.5)
    out = dict(pipeline.match_ahead(object(), ["/x/a.cbr", "/x/stuck.cbr", "/x/b.cbr"], workers=2, min_parallel=1))
    assert out["/x/a.cbr"] == [] and out["/x/b.cbr"] == []  # the others went on
    message = str(out["/x/stuck.cbr"])
    assert "did not answer" in message and "stuck at:" in message and " find < pipeline.py" in message


def test_a_worker_killed_while_on_a_file_fails_that_file_at_once_not_after_the_timeout(monkeypatch):
    """Out of memory kills a worker (the kernel's SIGKILL): the file used to wait the whole 15 minutes for an answer that could not come."""
    import os
    import signal
    import time

    from bdnex.importer import pipeline

    def find(source, path, *a, **k):
        if "dies" in path:
            os.kill(os.getpid(), signal.SIGKILL)
        return []

    monkeypatch.setattr(pipeline, "find_matches", find)
    monkeypatch.setattr(pipeline, "WORKER_POLL", 0.2)  # (WORKER_TIMEOUT stays 900: the test would take that long if the kill were not seen)
    began = time.monotonic()
    out = dict(pipeline.match_ahead(object(), ["/x/a.cbr", "/x/dies.cbr", "/x/b.cbr", "/x/c.cbr"], workers=2, min_parallel=1))
    assert time.monotonic() - began < 20
    assert "was killed" in str(out["/x/dies.cbr"])
    assert out["/x/a.cbr"] == [] and out["/x/b.cbr"] == [] and out["/x/c.cbr"] == []  # the pool replaced the dead worker; the others went on
    assert not os.path.exists(pipeline._pid_file("/x/dies.cbr"))  # its note is forgotten


def test_a_container_is_counted_by_its_cpu_quota_and_by_the_memory_still_free(monkeypatch, tmp_path):
    """`cpus: 3` on an 8-core host is 3 CPUs; and a second import beside a running one finds less memory free, so it gets fewer workers (two imports of
    six 700 MB workers each were killed for memory in a 5 GB container)."""
    from bdnex.importer import pipeline

    monkeypatch.setattr(pipeline, "_CGROUP", str(tmp_path))
    monkeypatch.setattr(os, "cpu_count", lambda: 8)
    (tmp_path / "cpu.max").write_text("300000 100000")
    assert pipeline.cpu_count() == 3 and resolve_workers(0) == 2  # one process fewer than the CPUs
    (tmp_path / "cpu.max").write_text("max 100000")
    assert pipeline.cpu_count() == 8  # no quota
    (tmp_path / "memory.max").write_text(str(5120 << 20))
    (tmp_path / "memory.current").write_text(str(500 << 20))  # the web page only
    (tmp_path / "memory.stat").write_text("anon 1\ninactive_file 0\n")
    assert pipeline.memory_free_mb() == 4620
    assert resolve_workers(0, 700) == 5  # (5120 - 1500) // 700; 4620 - 500 leaves 5 as well
    (tmp_path / "memory.current").write_text(str(3300 << 20))  # an import is running: 3.3 GB held
    (tmp_path / "memory.stat").write_text("anon 1\ninactive_file " + str(300 << 20) + "\n")  # of which 300 MB of file cache that can go
    assert pipeline.memory_free_mb() == 2120
    assert resolve_workers(0, 700) == 2  # (2120 - 500) // 700: the second one starts with 2, not 6
    assert resolve_workers(4, 700) == 4  # a number you set is yours
    (tmp_path / "memory.max").write_text("max")  # no limit: nothing to count against
    assert pipeline.memory_free_mb() is None


def test_a_number_of_workers_that_does_not_fit_the_free_memory_is_said_before_the_run(monkeypatch, tmp_path):
    """`import.workers: 6` of 700 MB in a container with 2 GB free: they were killed for memory one after the other."""
    from bdnex.importer import pipeline

    monkeypatch.setattr(pipeline, "_CGROUP", str(tmp_path))
    assert pipeline.workers_warning(6, 700) == ""  # no container limit: nothing to say
    (tmp_path / "memory.max").write_text(str(5120 << 20))
    (tmp_path / "memory.current").write_text(str(3000 << 20))
    (tmp_path / "memory.stat").write_text("anon 1\n")  # 2120 MB free
    said = pipeline.workers_warning(6, 700)
    assert "6 matching workers" in said and "4.1 GB" in said and "--workers 2" in said and "import.workers: 0" in said
    assert pipeline.workers_warning(2, 700) == ""  # 1400 + 500 margin fits in 2120
    assert pipeline.workers_warning(1, 700) == "" and pipeline.workers_warning(6, 0) == ""  # one worker, or no model: nothing to count


def _host_with(monkeypatch, tmp_path, available_mb):
    from bdnex.importer import pipeline

    meminfo = tmp_path / "meminfo"
    meminfo.write_text(f"MemTotal:       14247936 kB\nMemFree:  100 kB\nMemAvailable:   {available_mb * 1024} kB\n")
    monkeypatch.setattr(pipeline, "_MEMINFO", str(meminfo))


def test_a_host_that_has_little_memory_left_gets_one_worker_whatever_the_container_limit_says(monkeypatch, tmp_path):
    """A 5 GB container on a host with 0.5 GB available (the other containers hold the rest, swap is full): two workers on 500 MB archives froze the
    machine for 40 minutes, so the free memory of the whole machine is counted too."""
    from bdnex.importer import pipeline

    cgroup = tmp_path / "cg"
    cgroup.mkdir()
    monkeypatch.setattr(pipeline, "_CGROUP", str(cgroup))
    monkeypatch.setattr(os, "cpu_count", lambda: 8)
    (cgroup / "memory.max").write_text(str(5120 << 20))
    (cgroup / "memory.current").write_text(str(500 << 20))
    (cgroup / "memory.stat").write_text("anon 1\n")  # the container itself has 4.6 GB free
    assert resolve_workers(0, 700) == 5  # (the machine is not asked: nothing known of it)
    _host_with(monkeypatch, tmp_path, 518)
    assert pipeline.host_available_mb() == 518
    assert resolve_workers(0, 700) == 1  # never fewer than one, and never five on 0.5 GB
    _host_with(monkeypatch, tmp_path, 3000)
    assert resolve_workers(0, 700) == 3  # (3000 - 500) // 700
    assert resolve_workers(4, 700) == 4  # a number you set is yours
    _host_with(monkeypatch, tmp_path, 518)
    assert "only 0.5 GB is free" in pipeline.workers_warning(4, 700)  # a number you set is used, but it is said when it does not fit


def test_no_container_limit_still_counts_what_the_machine_has_free(monkeypatch, tmp_path):
    from bdnex.importer import pipeline

    monkeypatch.setattr(pipeline, "_CGROUP", str(tmp_path / "none"))
    monkeypatch.setattr(os, "cpu_count", lambda: 8)
    _host_with(monkeypatch, tmp_path, 1200)
    assert resolve_workers(0, 700) == 1
    assert resolve_workers(0) == 7  # no memory per worker given: only the CPUs count
