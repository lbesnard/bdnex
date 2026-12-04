"""Where the server's memory goes, for finding a leak: ``BDNEX_TRACE_MEMORY=1`` makes ``bdnex serve`` follow every Python allocation
(``tracemalloc``; the server runs about twice as slowly) and say, at the end of each task, how much Python holds and which lines of code hold more
than at the end of the task before.

``traced`` against the server's size tells where memory is not: when the size on ``docker stats`` grows and ``traced`` does not, what grows is
not Python's (a C library: picture decoding, archives, the allocator)."""

from __future__ import annotations

import logging
import os
import threading
import tracemalloc
from typing import Optional

logger = logging.getLogger("bdnex.api.memtrace")
_lock = threading.Lock()
_before: Optional[dict] = None  # {(file, line): (bytes, blocks)} at the end of the last task: a snapshot itself is hundreds of MB and is not kept
TOP = 6


def wanted() -> bool:
    return os.environ.get("BDNEX_TRACE_MEMORY", "") not in ("", "0")


def start() -> None:
    """Start following allocations (one frame of each is enough to name the line)."""
    if not tracemalloc.is_tracing():
        tracemalloc.start(1)


def _sizes(snapshot: tracemalloc.Snapshot) -> dict:
    return {(stat.traceback[0].filename, stat.traceback[0].lineno): (stat.size, stat.count) for stat in snapshot.statistics("lineno")}


def report(label: str) -> None:
    """Say what Python holds now and what grew since the last report (a help for reading the log: never a reason for a task to fail)."""
    global _before
    if not tracemalloc.is_tracing():
        return
    try:
        with _lock:
            held, peak = tracemalloc.get_traced_memory()
            snapshot = tracemalloc.take_snapshot()
            now = _sizes(snapshot)
            del snapshot  # (it is the biggest thing the server holds while it is being worked through; only the sums are kept)
            grown = []
            if _before is not None:
                for key, (size, count) in now.items():
                    old_size, old_count = _before.get(key, (0, 0))
                    if size - old_size > 0:
                        grown.append((size - old_size, count - old_count, key))
                grown.sort(reverse=True)
            _before = now
        logger.warning("memory after %s: Python holds %.0f MiB (peak %.0f MiB)", label, held / 2**20, peak / 2**20)
        for gain, blocks, (filename, line) in grown[:TOP]:
            logger.warning("  +%.1f MiB  %s:%s  (%s blocks more)", gain / 2**20, os.path.basename(filename), line, f"{blocks:+,}")
    except Exception as err:  # noqa: BLE001
        logger.warning("memory report failed after %s: %s: %s", label, type(err).__name__, err)  # (a silent failure looked like "no report")
