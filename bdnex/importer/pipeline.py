"""Match file names in the background while the user reviews earlier files.

Matching is pure CPU and needs no network or database, so it can run in worker processes. The
caller walks the files in order and takes each result as it is needed; the pool keeps matching up
to ``lookahead`` files ahead, so reviewing a file never makes the matching wait, and a slow
decision never delays it.

Workers are forked (all at once, up front), so they inherit the already loaded index of the source for free. Where
``fork`` does not exist (Windows), or for a few files, matching runs in the calling process.
"""

from __future__ import annotations

import collections
import faulthandler
import hashlib
import multiprocessing
import os
import tempfile
from typing import Callable, Iterable, Iterator, Optional, Union

from bdnex.importer.matching import Match, find_matches

MIN_PARALLEL = 8  # fewer files than this: a pool costs more than it saves
WORKER_TIMEOUT = 900  # seconds a worker may take for one file (reading and hashing a PDF of hundreds of MB, on a slow disk, is minutes)

HANG_DUMP = 120  # seconds on one file after which a worker writes where it is stuck (every thread's stack) to a file the caller reads if the worker never answers


def _hang_file(path: str) -> str:
    return os.path.join(tempfile.gettempdir(), "bdnex-worker-stack-" + hashlib.md5(path.encode("utf-8", "replace")).hexdigest()[:16] + ".txt")


def hang_report(path: str, frames: int = 4) -> str:
    """Where the worker that never answered for ``path`` was stuck, or ``""``: for each thread the innermost ``frames`` calls (``file.py:12 function``).
    Read once, then forgotten."""
    import re

    name = _hang_file(path)
    try:
        with open(name, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
        os.unlink(name)
    except OSError:
        return ""
    threads = []
    for block in re.split(r"\n(?=(?:Current thread|Thread) )", text):
        calls = re.findall(r'File "([^"]*)", line (\d+) in (\S+)', block)[:frames]
        if calls:
            threads.append(" < ".join(f"{os.path.basename(file)}:{line} {func}" for file, line, func in calls))
    return " | ".join(threads)


_SOURCE = None  # set before the workers are forked; they read it from their copy of the process
_SIDE: Optional[Callable] = None  # idem: what else a worker does with each file (see ``match_ahead(side=)``)


RESERVED_MB = 1500  # what the rest keeps in a container: the page, the library, the reviewing process and the matcher's own index


def memory_limit_mb() -> Optional[int]:
    """The memory this process may use: the container's limit (cgroup v2, then v1), else what the machine has free. ``None``: unknown."""
    for name in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        try:
            text = open(name).read().strip()
        except OSError:
            continue
        if text.isdigit() and int(text) < 1 << 50:  # "max" or a huge number: no limit
            return int(text) // 1048576
    try:
        for line in open("/proc/meminfo"):
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) // 1024
    except (OSError, ValueError):
        pass
    return None


def resolve_workers(configured: int, per_worker_mb: int = 0) -> int:
    """``0`` means one process fewer than the CPU cores (the reviewing process needs one), and no more than the memory allows when each worker
    holds ``per_worker_mb`` of its own (the language model is loaded by every worker, not shared): a container of 3 GB with seven workers of 700 MB
    is a container that swaps. A number you set is used as it is."""
    if configured > 0:
        return configured
    workers = max(1, (os.cpu_count() or 2) - 1)
    room = memory_limit_mb() if per_worker_mb else None
    if room is not None:
        workers = min(workers, max(1, (room - RESERVED_MB) // per_worker_mb))
    return workers


def _side_result(path: str):
    """The result of the side job for ``path``, or the exception it raised (the caller then does it itself)."""
    try:
        return _SIDE(path)
    except Exception as err:
        return err


def _match_in_worker(path: str):
    """What a worker does for one file. If it takes over :data:`HANG_DUMP` seconds, the stack of every thread is written to a file (by a watcher that
    needs no Python lock, so it also works when the worker is deadlocked): a worker that never answers can then say where it was stuck."""
    try:
        dump = open(_hang_file(path), "w", encoding="utf-8")
        faulthandler.dump_traceback_later(HANG_DUMP, repeat=False, file=dump)
    except (OSError, ValueError, RuntimeError):
        dump = None
    try:
        return _match_one(path)
    finally:
        if dump is not None:
            faulthandler.cancel_dump_traceback_later()
            dump.close()
            try:
                os.unlink(dump.name)  # it answered (late or not): nobody will ask where it was
            except OSError:
                pass


def _match_one(path: str):
    if not _SIDE:
        return find_matches(_SOURCE, path)
    try:
        matches = find_matches(_SOURCE, path)
    except Exception as err:  # a file that can not be matched is still read ahead: the caller reports the failure
        matches = err
    return matches, _side_result(path)


def can_fork() -> bool:
    return "fork" in multiprocessing.get_all_start_methods()


def match_ahead(source, paths: Iterable[str], workers: int = 1, lookahead: int = 100,
                min_parallel: int = MIN_PARALLEL, side: Optional[Callable] = None,
                side_results: Optional[dict] = None) -> Iterator[tuple[str, Union[list[Match], Exception]]]:
    """Yield ``(path, matches)`` in the order of ``paths``; a failure is yielded as the exception.

    ``side`` is a second job for each file, done by the same worker right after matching (reading and hashing the file,
    which is mostly waiting on the disk): its result (or its exception) is put in ``side_results[path]`` before the
    file is yielded. It must not touch a database.
    """
    global _SOURCE, _SIDE
    paths = list(paths)
    if side is not None and side_results is None:
        side_results = {}
    if workers <= 1 or len(paths) < min_parallel or not can_fork():
        return _one_by_one(source, paths, side, side_results)
    warm = getattr(source, "warm", None)
    if warm:
        warm()
    _SOURCE, _SIDE = source, side
    # a Pool forks all its workers right here, when this function is CALLED (a generator would wait for its first `next`, by which
    # time the caller may have started threads: forking from a multi-threaded process can deadlock)
    pool = multiprocessing.get_context("fork").Pool(processes=workers)
    return _served_by(pool, paths, lookahead, side, side_results)


def _one_by_one(source, paths, side, side_results) -> Iterator[tuple[str, Union[list[Match], Exception]]]:
    if True:
        for path in paths:
            try:
                found = find_matches(source, path)
            except Exception as err:
                found = err
            if side is not None:
                try:
                    side_results[path] = side(path)
                except Exception as err:
                    side_results[path] = err
            yield path, found


def _served_by(pool, paths, lookahead, side, side_results) -> Iterator[tuple[str, Union[list[Match], Exception]]]:
    global _SOURCE, _SIDE
    try:
        remaining = iter(paths)
        window: collections.deque = collections.deque()

        def top_up():
            while len(window) < lookahead:
                path = next(remaining, None)
                if path is None:
                    return
                window.append((path, pool.apply_async(_match_in_worker, (path,))))

        top_up()
        while window:
            path, pending = window.popleft()
            top_up()  # refill before handing over: the workers go on while the caller reviews
            try:
                try:
                    found = pending.get(timeout=WORKER_TIMEOUT)
                except multiprocessing.TimeoutError:  # a worker killed (out of memory on a huge file) never answers: the file fails, the run goes on
                    where = hang_report(path)
                    raise TimeoutError(f"the matching worker did not answer for {WORKER_TIMEOUT // 60} minutes (killed? out of memory? a huge or solid archive on a slow disk?): the file is left as it is"
                                       + (f". It was stuck at: {where}" if where else ". It never wrote where it was stuck: most likely it was killed (memory)")) from None
                if side is not None:
                    found, side_results[path] = found
                yield path, found
            except Exception as err:
                yield path, err
    finally:
        pool.terminate()
        _SOURCE = _SIDE = None
