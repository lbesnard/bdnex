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
_before: Optional[tracemalloc.Snapshot] = None
TOP = 6


def wanted() -> bool:
    return os.environ.get("BDNEX_TRACE_MEMORY", "") not in ("", "0")


def start() -> None:
    """Start following allocations (one frame of each is enough to name the line)."""
    if not tracemalloc.is_tracing():
        tracemalloc.start(1)


def report(label: str) -> None:
    """Say what Python holds now and what grew since the last report (a help for reading the log: never a reason for a task to fail)."""
    global _before
    if not tracemalloc.is_tracing():
        return
    try:
        with _lock:
            held, peak = tracemalloc.get_traced_memory()
            now = tracemalloc.take_snapshot()
            grown = now.compare_to(_before, "lineno")[:TOP] if _before is not None else []
            _before = now
        logger.warning("memory after %s: Python holds %.0f MiB (peak %.0f MiB)", label, held / 2**20, peak / 2**20)
        for stat in grown:
            if stat.size_diff > 0:
                frame = stat.traceback[0]
                logger.warning("  +%.1f MiB  %s:%s  (%s blocks more)", stat.size_diff / 2**20, os.path.basename(frame.filename), frame.lineno, f"{stat.count_diff:+,}")
    except Exception as err:  # noqa: BLE001
        logger.debug("memory report failed: %s", err)
