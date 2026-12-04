"""Sizes, durations and paths as the commands show them, in one place (used by the organizer and the UI)."""

from __future__ import annotations

import os
from typing import Optional


def human_size(size: int) -> str:
    """``1536`` -> ``1.5 KiB``."""
    for unit in ("B", "KiB", "MiB", "GiB"):
        if size < 1024 or unit == "GiB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size} B"


def human_duration(seconds: float) -> str:
    """``45`` -> ``45 s``, ``600`` -> ``10 min``, ``7200`` -> ``2.0 h``."""
    seconds = int(round(seconds))
    if seconds < 90:
        return f"{seconds} s"
    if seconds < 5400:
        return f"{round(seconds / 60)} min"
    return f"{seconds / 3600:.1f} h"


def short_path(path: str, root: Optional[str]) -> str:
    """The path below ``root`` when it is in it (the rest of a line is the same for every file)."""
    if root:
        root = os.path.expanduser(root).rstrip("/") + "/"
        if path.startswith(root):
            return path[len(root):]
    return path


def process_bytes() -> int:
    """What this process holds in memory now, in bytes (0 where it cannot be read: not Linux)."""
    try:
        with open("/proc/self/statm") as statm:
            return int(statm.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, IndexError):
        return 0


def process_memory() -> str:
    """What this process holds in memory now (``"3.1 GB"``), or ``""`` where it cannot be read. Logged beside a task and a request: a server
    that stops answering because the machine swaps needs the growth to be seen request by request."""
    held = process_bytes()
    return human_size(held) if held else ""


def give_back_memory() -> tuple[int, int]:
    """Collect garbage and ask the C library to hand its free memory back to the system. ``(bytes held afterwards, Python objects alive)``.

    A server that parsed big pages keeps what it freed (the allocator holds on to it), so its size only ever grows. Said at the end of a task,
    the two numbers tell a leak (objects alive keep rising from task to task) from memory that was only not given back (they stay level)."""
    import gc

    try:
        gc.collect()
        alive = len(gc.get_objects())
        try:
            import ctypes

            ctypes.CDLL("libc.so.6").malloc_trim(0)
        except (OSError, AttributeError):  # not glibc: nothing to hand back
            pass
        return process_bytes(), alive
    except Exception:  # a help for reading the log, never a reason for a task to fail
        return 0, 0
