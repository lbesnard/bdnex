"""An import must end when its matching workers were killed (out of memory): `Pool.terminate` waits forever for a lock a dead worker held."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from bdnex.importer import pipeline

SCRIPT = """
import multiprocessing, os, signal, time
from bdnex.importer import pipeline

pipeline.CLOSE_SECONDS = 2
pipeline.find_matches = lambda source, path: []
stream = pipeline.match_ahead(object(), [f"/nowhere/{n}.cbz" for n in range(19)], workers=2)
got = [next(stream)]
time.sleep(2)  # the workers sit idle, one of them holding the lock of the task queue
for child in multiprocessing.active_children():
    os.kill(child.pid, signal.SIGKILL)
time.sleep(0.5)
got += list(stream)
print("finished with", len(got))
"""


@pytest.mark.skipif(not pipeline.can_fork() or os.name != "posix", reason="workers are forked")
def test_the_matching_ends_although_its_workers_were_killed():
    root = str(Path(pipeline.__file__).parents[2])
    try:  # its own process: if it hangs, it can be stopped from outside, and nothing of it is left in the tests' process
        done = subprocess.run([sys.executable, "-c", SCRIPT], capture_output=True, text=True, timeout=60, env={**os.environ, "PYTHONPATH": root}, start_new_session=True)
    except subprocess.TimeoutExpired:
        pytest.fail("the matching never ended: stopping the pool waits for a lock that a killed worker held")
    assert "finished with 19" in done.stdout, done.stderr


def test_a_pool_that_stops_at_once_is_left_alone(monkeypatch):
    class Pool:
        stopped = False

        def terminate(self):
            self.stopped = True

    monkeypatch.setattr(pipeline.os, "kill", lambda *a: pytest.fail("nothing is killed when the pool stops by itself"))
    pool = Pool()
    pipeline._close(pool)
    assert pool.stopped


WAITING = """
import multiprocessing, os, signal, time
from bdnex.importer import pipeline

pipeline.CLOSE_SECONDS = 2
pipeline.WORKER_TIMEOUT = 30
pipeline.find_matches = lambda source, path: [path]
paths = [f"/nowhere/{n}.cbz" for n in range(40)]
done = {}
stream = pipeline.match_ahead(object(), paths, workers=2, lookahead=5, side=lambda path: "read " + path, side_results=done)
got = [next(stream)]
time.sleep(2)  # the workers have done what they were given and sit idle, one of them holding the lock of the task queue
for child in multiprocessing.active_children():
    os.kill(child.pid, signal.SIGKILL)
time.sleep(0.5)
got += list(stream)  # ... and most of the files are still to be matched
assert [path for path, _ in got] == paths, got
wrong = [(path, found) for path, found in got if found != [path] or done.get(path) != "read " + path]
print("matched", len(got) - len(wrong), "wrong", wrong[:3])
"""


@pytest.mark.skipif(not pipeline.can_fork() or os.name != "posix", reason="workers are forked")
def test_the_files_still_waiting_are_matched_when_an_idle_worker_was_killed():
    root = str(Path(pipeline.__file__).parents[2])
    try:
        done = subprocess.run([sys.executable, "-c", WAITING], capture_output=True, text=True, timeout=90, env={**os.environ, "PYTHONPATH": root}, start_new_session=True)
    except subprocess.TimeoutExpired:
        pytest.fail("the files waited one by one for workers that can not take them: a killed worker held the lock of the task queue")
    assert "matched 40 wrong []" in done.stdout, done.stdout + done.stderr
