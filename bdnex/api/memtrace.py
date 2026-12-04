"""Where the server's memory goes, for finding a leak. Off by default.

``BDNEX_TRACE_MEMORY=1`` follows every Python allocation (``tracemalloc``; the server holds a few hundred MB more and runs a few times slower) and
says, at the end of each task, how much Python holds. Set against the server's own size it tells where memory is *not*: when the size on
``docker stats`` grows and what Python holds does not, what grows is not Python's (a C library: picture decoding, archives, the allocator).

``BDNEX_TRACE_MEMORY=2`` adds, after each task, which lines of code hold more than after the task before. That needs a snapshot of every allocation
(hundreds of MB, minutes of work), so it runs in a thread of its own and one at a time: the server and the next task do not wait for it."""

from __future__ import annotations

import logging
import os
import threading
import tracemalloc
from typing import Optional

logger = logging.getLogger("bdnex.api.memtrace")
_lock = threading.Lock()
_before: Optional[dict] = None  # {(file, line): (bytes, blocks)} at the end of the last detailed look: a snapshot itself is not kept
TOP = 6


def level() -> int:
    value = os.environ.get("BDNEX_TRACE_MEMORY", "")
    return int(value) if value.isdigit() else (1 if value else 0)


def wanted() -> bool:
    return level() >= 1


def start() -> None:
    """Start following allocations (one frame of each is enough to name the line)."""
    if not tracemalloc.is_tracing():
        tracemalloc.start(1)


def _sizes(snapshot: tracemalloc.Snapshot) -> dict:
    return {(stat.traceback[0].filename, stat.traceback[0].lineno): (stat.size, stat.count) for stat in snapshot.statistics("lineno")}


def lines(label: str) -> None:
    """The lines of code that hold more than at the end of the last look (the first look has nothing to compare with)."""
    global _before
    if not _lock.acquire(blocking=False):  # one at a time: a look is long, and the next task must not pile another on it
        return
    try:
        snapshot = tracemalloc.take_snapshot()
        now = _sizes(snapshot)
        del snapshot  # (the biggest thing the server holds while it is looked at: only the sums are kept)
        grown = []
        if _before is not None:
            for key, (size, count) in now.items():
                old_size, old_count = _before.get(key, (0, 0))
                if size - old_size > 0:
                    grown.append((size - old_size, count - old_count, key))
            grown.sort(reverse=True)
        _before = now
        logger.warning("memory by line of code, after %s:%s", label, "" if grown else " (nothing to compare with yet)")
        for gain, blocks, (filename, line) in grown[:TOP]:
            logger.warning("  +%.1f MiB  %s:%s  (%s blocks more)", gain / 2**20, os.path.basename(filename), line, f"{blocks:+,}")
    except Exception as err:  # noqa: BLE001
        logger.warning("memory by line of code failed after %s: %s: %s", label, type(err).__name__, err)
    finally:
        _lock.release()


def report(label: str) -> Optional[threading.Thread]:
    """Say what Python holds now (and, at level 2, start the look at which lines hold more). A help for reading the log: never a reason for a task to fail."""
    if not tracemalloc.is_tracing():
        return None
    try:
        held, peak = tracemalloc.get_traced_memory()
        tracemalloc.reset_peak()
        logger.warning("memory after %s: Python holds %.1f MiB (peak since the task before %.1f MiB)", label, held / 2**20, peak / 2**20)
        if level() >= 2:
            thread = threading.Thread(target=lines, args=(label,), name="bdnex-memtrace", daemon=True)
            thread.start()
            return thread
    except Exception as err:  # noqa: BLE001
        logger.warning("memory report failed after %s: %s: %s", label, type(err).__name__, err)
    return None
