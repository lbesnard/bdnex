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
import logging
import multiprocessing
import os
import signal
import tempfile
import threading
from typing import Callable, Iterable, Iterator, Optional, Union

from bdnex.importer.matching import Match, find_matches

logger = logging.getLogger(__name__)

CLOSE_SECONDS = 10.0  # what stopping the workers may take before it is taken for stuck (it takes milliseconds)

MIN_PARALLEL = 8  # fewer files than this: a pool costs more than it saves
WORKER_TIMEOUT = 900  # seconds a worker may take for one file (reading and hashing a PDF of hundreds of MB, on a slow disk, is minutes)

HANG_DUMP = 120  # seconds on one file after which a worker writes where it is stuck (every thread's stack) to a file the caller reads if the worker never answers


def _hang_file(path: str) -> str:
    return os.path.join(tempfile.gettempdir(), "bdnex-worker-stack-" + hashlib.md5(path.encode("utf-8", "replace")).hexdigest()[:16] + ".txt")


WORKER_POLL = 2.0  # seconds between two looks at whether the worker of the file being waited for is still alive


STALL_SECONDS = 10.0  # once a worker has died: how long no file may be taken up by anyone before the pool is taken for dead (a healthy one takes a file in milliseconds)


class _Stalled(Exception):
    """A worker died and the others take no file: it held the lock of the task queue when it was killed."""


def _anyone_on(paths: Iterable[str]) -> bool:
    """Is a living worker on one of these files now? (a worker notes its process number for the file it is on)"""
    for path in paths:
        try:
            with open(_pid_file(path)) as fh:
                os.kill(int(fh.read().strip()), 0)
        except (OSError, ValueError):
            continue
        return True
    return False


def _pid_file(path: str) -> str:
    return _hang_file(path).replace("-stack-", "-pid-")


def _worker_gone(path: str) -> bool:
    """Did the worker that took ``path`` die (killed for memory, say) before answering? It wrote its process number when it started the file and
    removes the note when it answers; a note with a process that no longer exists is a worker that will never answer."""
    try:
        with open(_pid_file(path)) as fh:
            pid = int(fh.read().strip())
    except (OSError, ValueError):
        return False  # not started, or answered
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except OSError:
        return False
    return False


def _forget_worker(path: str) -> None:
    try:
        os.unlink(_pid_file(path))
    except OSError:
        pass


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


FREE_MARGIN_MB = 500  # kept free when the workers are counted on what is free now: the reviewing process and the page still grow
RESERVED_MB = 1500  # what the rest keeps in a container: the page, the library, the reviewing process and the matcher's own index


_CGROUP = "/sys/fs/cgroup"  # (a test points it at a folder of its own)
_MEMINFO = "/proc/meminfo"  # (idem)


def _cgroup_text(name: str, cgroup: Optional[str] = None) -> Optional[str]:
    try:
        with open(os.path.join(cgroup or _CGROUP, name)) as fh:
            return fh.read().strip()
    except OSError:
        return None


def cpu_count(cgroup: Optional[str] = None) -> int:
    """The CPUs this process may use: the cores it may run on, and no more than the container's quota (`cpus: 3` in a compose file is a quota; the
    host's 8 cores still show in ``os.cpu_count()``, and 7 workers on 3 CPUs is only slower and heavier)."""
    n = os.cpu_count() or 2
    quota = period = None
    text = _cgroup_text("cpu.max", cgroup)  # cgroup v2: "300000 100000" or "max 100000"
    if text:
        first, _, second = text.partition(" ")
        if first.isdigit() and second.isdigit():
            quota, period = int(first), int(second)
    else:  # cgroup v1
        q, p = _cgroup_text("cpu/cpu.cfs_quota_us", cgroup), _cgroup_text("cpu/cpu.cfs_period_us", cgroup)
        if q and p and q.lstrip("-").isdigit() and p.isdigit() and int(q) > 0:
            quota, period = int(q), int(p)
    if quota and period:
        n = min(n, max(1, int(quota / period)))
    return max(1, n)


def memory_limit_mb() -> Optional[int]:
    """The memory this process may use: the container's limit (cgroup v2, then v1), else what the machine has free. ``None``: unknown."""
    for name in ("memory.max", "memory/memory.limit_in_bytes"):
        text = _cgroup_text(name)
        if text is None:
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


def host_available_mb() -> Optional[int]:
    """What the whole machine can still give, whoever holds the rest (other containers, the system): ``MemAvailable``. A container limit of 5 GB means
    nothing when the host has 0.5 GB left: two workers on 500 MB archives swapped a 14 GB machine until it did not answer, even over SSH.
    A container sees the host's number here. ``None``: unknown."""
    try:
        with open(_MEMINFO) as fh:
            for line in fh:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) // 1024
    except (OSError, ValueError):
        pass
    return None


def memory_free_mb(cgroup: Optional[str] = None) -> Optional[int]:
    """What is still free of the container's memory: its limit less what all its processes hold now (the file cache that can be dropped does not count).
    Another import, the web server or a task already running in the same container is in that number. ``None`` when there is no container limit."""
    limit, used = _cgroup_text("memory.max", cgroup), _cgroup_text("memory.current", cgroup)
    if not (limit and used and limit.isdigit() and used.isdigit() and int(limit) < 1 << 50):
        return None
    cache = 0
    for line in (_cgroup_text("memory.stat", cgroup) or "").splitlines():
        if line.startswith("inactive_file "):
            cache = int(line.split()[1])
    return max(0, int(limit) - max(0, int(used) - cache)) // 1048576


def resolve_workers(configured: int, per_worker_mb: int = 0, cgroup: Optional[str] = None) -> int:
    """``0`` means one process fewer than the CPUs (the reviewing process needs one), and no more than the memory allows when each worker
    holds ``per_worker_mb`` of its own (the language model is loaded by every worker, not shared): a container of 3 GB with seven workers of 700 MB
    is a container that swaps. The memory counted is what is *free* in the container: a second import beside a running one gets fewer workers.
    A number you set is used as it is."""
    if configured > 0:
        return configured
    workers = max(1, cpu_count(cgroup) - 1)
    if per_worker_mb:
        room = memory_limit_mb()
        free = memory_free_mb(cgroup)
        host = host_available_mb()  # free now on the whole machine, not only inside this container's limit
        if room is not None:
            room -= RESERVED_MB
            if free is not None:
                room = min(room, free - FREE_MARGIN_MB)
        if host is not None:
            room = host - FREE_MARGIN_MB if room is None else min(room, host - FREE_MARGIN_MB)
        if room is not None:
            workers = min(workers, max(1, room // per_worker_mb))
    return workers


def workers_warning(workers: int, per_worker_mb: int, cgroup: Optional[str] = None) -> str:
    """A sentence when ``workers`` of ``per_worker_mb`` each (a number you set: it is used as it is) do not fit in what is free in the container, else ``""``.
    Six workers of 700 MB in a container that has 2 GB free were killed one by one for memory, each leaving its file waiting."""
    free = memory_free_mb(cgroup) if per_worker_mb and workers > 1 else None
    host = host_available_mb() if per_worker_mb and workers > 1 else None
    if host is not None:
        free = host if free is None else min(free, host)
    if free is None or workers * per_worker_mb + FREE_MARGIN_MB <= free:
        return ""
    fit = max(1, (free - FREE_MARGIN_MB) // per_worker_mb)
    return (f"{workers} matching workers need about {workers * per_worker_mb / 1024:.1f} GB (the language model is loaded by each), "
            f"and only {free / 1024:.1f} GB is free (the container, or the whole machine if less): some will be killed for memory. Use `--workers {fit}`, or set `import.workers: 0` "
            "(the number that fits), or `match.text_model: \"\"` (much smaller workers).")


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
        with open(_pid_file(path), "w") as note:
            note.write(str(os.getpid()))  # (so the caller can tell that this worker died: see _worker_gone)
    except OSError:
        pass
    try:
        dump = open(_hang_file(path), "w", encoding="utf-8")
        faulthandler.dump_traceback_later(HANG_DUMP, repeat=False, file=dump)
    except (OSError, ValueError, RuntimeError):
        dump = None
    try:
        return _match_one(path)
    finally:
        try:
            os.unlink(_pid_file(path))
        except OSError:
            pass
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
    return _served_by(pool, paths, lookahead, side, side_results, source)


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


def _close(pool) -> None:
    """Stop the workers, and never wait for them forever.

    ``Pool.terminate()`` first takes the lock of the task queue. An idle worker holds that lock while it waits for work, so a worker that was
    killed (out of memory, most often) took it with it, and ``terminate`` waits for good: an import that had matched all its files then "ran" for
    ten hours, and a wait for a lock is not something Cancel can interrupt. So it is stopped from a thread, and a lock that does not come free is freed."""
    workers = list(getattr(pool, "_pool", None) or [])
    stopping = threading.Thread(target=pool.terminate, name="bdnex-pool-close", daemon=True)
    stopping.start()
    stopping.join(CLOSE_SECONDS)
    if not stopping.is_alive():
        return
    logger.warning("the matching workers did not stop (one of them was killed, out of memory?): freeing what it held")
    for worker in workers:
        if worker.exitcode is None and worker.pid:
            try:
                os.kill(worker.pid, signal.SIGKILL)
            except OSError:
                pass
    for queue, lock in (("_inqueue", "_rlock"), ("_outqueue", "_wlock")):
        try:
            getattr(getattr(pool, queue), lock).release()
        except (AttributeError, ValueError):  # it was not held
            pass
    stopping.join(CLOSE_SECONDS)
    if stopping.is_alive():  # whatever else it waits for, the import does not wait with it
        logger.warning("the matching workers still did not stop; going on without them")


def _served_by(pool, paths, lookahead, side, side_results, source=None) -> Iterator[tuple[str, Union[list[Match], Exception]]]:
    global _SOURCE, _SIDE
    born = {worker.pid for worker in getattr(pool, "_pool", None) or []}

    def lost_a_worker() -> bool:
        return bool(born - {worker.pid for worker in getattr(pool, "_pool", None) or [] if worker.exitcode is None})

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
                waited = idle = 0.0
                while True:
                    try:
                        found = pending.get(timeout=WORKER_POLL)
                        break
                    except multiprocessing.TimeoutError:
                        waited += WORKER_POLL
                        idle = idle + WORKER_POLL if lost_a_worker() and not _anyone_on([path, *(p for p, _ in window)]) else 0.0
                        if idle >= STALL_SECONDS:
                            raise _Stalled() from None
                        if _worker_gone(path):  # killed (out of memory, most often): it will never answer, so do not wait for it
                            where = hang_report(path)
                            _forget_worker(path)
                            raise TimeoutError("the matching worker was killed while it was on this file (out of memory? the container's limit is for all its "
                                               "processes together): the file is left as it is" + (f". It was at: {where}" if where else "")) from None
                        if waited >= WORKER_TIMEOUT:  # a worker that is alive and never answers: stuck
                            where = hang_report(path)
                            _forget_worker(path)
                            raise TimeoutError(f"the matching worker did not answer for {WORKER_TIMEOUT // 60} minutes (a huge archive on a slow disk, or stuck): the file is left as it is"
                                               + (f". It was stuck at: {where}" if where else "")) from None
                if side is not None:
                    found, side_results[path] = found
                yield path, found
            except _Stalled:
                rest = [path, *(p for p, _ in window), *remaining]
                logger.warning("a matching worker was killed (out of memory?) and the others can not take new files: the %d files left are matched one by one", len(rest))
                _close(pool)
                yield from _one_by_one(source, rest, side, side_results)
                return
            except Exception as err:
                yield path, err
    finally:
        _close(pool)
        _SOURCE = _SIDE = None
