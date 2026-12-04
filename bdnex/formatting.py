"""Sizes, durations and paths as the commands show them, in one place (used by the organizer and the UI)."""

from __future__ import annotations

import os
import sys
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


def mebibytes(size: int) -> str:
    """``"1023.7 MiB"``: always in MiB, so that the figures in a log stay comparable (``human_size`` says ``1.0 GiB`` from 1024 MiB, one decimal for all)."""
    return f"{size / 2**20:.1f} MiB"


def process_memory() -> str:
    """What this process holds in memory now (``"3.1 GB"``), or ``""`` where it cannot be read. Logged beside a task and a request: a server
    that stops answering because the machine swaps needs the growth to be seen request by request."""
    held = process_bytes()
    return mebibytes(held) if held else ""


_TRIMMED_AT = [0.0]
_TRIM_EVERY = 1.0  # seconds: handing memory back walks the heap (tens of milliseconds on a big one)
_LATER: list = []  # the one pending call that settles what a busy second left


def _malloc_trim() -> bool:
    try:
        import ctypes

        ctypes.CDLL("libc.so.6").malloc_trim(0)
        return True
    except (OSError, AttributeError):  # not glibc: nothing to hand back
        return False


def trim_heap(force: bool = False) -> bool:
    """Ask the C library to hand its free memory back to the system, at most once a second (``force``: now); a request that comes too soon is
    answered once the second is over, so the last of a burst is never left out.

    A picture decoded at full size (a 4000 x 6000 scan is 70 MB) is freed when the work is done, but the allocator keeps the pages, so a page of
    covers left the server a few hundred MB bigger for good. Called after such work, the server goes back to what it really holds."""
    import threading
    import time

    now = time.monotonic()
    if force or now - _TRIMMED_AT[0] >= _TRIM_EVERY:
        _TRIMMED_AT[0] = now
        return _malloc_trim()
    if not _LATER:
        def settle() -> None:
            time.sleep(_TRIM_EVERY + 0.3)
            _LATER.clear()
            trim_heap(force=True)
        _LATER.append(True)
        threading.Thread(target=settle, name="bdnex-trim", daemon=True).start()
    return False


def _mallinfo():
    import ctypes

    class Info(ctypes.Structure):
        _fields_ = [(name, ctypes.c_size_t) for name in ("arena", "ordblks", "smblks", "hblks", "hblkhd", "usmblks", "fsmblks", "uordblks", "fordblks", "keepcost")]

    libc = ctypes.CDLL("libc.so.6")
    libc.mallinfo2.restype = Info
    return libc.mallinfo2()


def malloc_in_use() -> int:
    """Bytes the C allocator has handed out and not got back (``mallinfo2``: every library that uses ``malloc``, Python's large objects included), or 0
    where it cannot be read. Unlike the size of the process it does not move with fragmentation or with free pages the allocator kept: a number that
    keeps rising from task to task is memory somebody holds (a leak), whatever the library."""
    try:
        info = _mallinfo()
        return int(info.uordblks + info.hblkhd)
    except (OSError, AttributeError):
        return 0


def malloc_in_big_blocks() -> tuple[int, int]:
    """``(bytes, blocks)`` of what ``malloc_in_use`` holds in big blocks (each one its own mapping: a picture, a page, a buffer of a library), the rest being
    the small ones of the heap. Which of the two grows from task to task says what to look for."""
    try:
        info = _mallinfo()
        return int(info.hblkhd), int(info.hblks)
    except (OSError, AttributeError):
        return 0, 0


_CENSUS: dict = {}  # type name -> how many objects of it were alive at the end of the last task


def object_growth(top: int = 6, least: int = 100) -> list[tuple[str, int]]:
    """The kinds of Python object (by type name) of which more are alive than at the end of the last task, most first: ``[(name, more)]``. Counting them is
    cheap (no tracing), and a kind that keeps growing from one task to the next is what a leak is made of. The first call has nothing to compare with."""
    import gc
    from collections import Counter

    now = Counter(type(obj).__name__ for obj in gc.get_objects())
    grown = sorted(((name, count - _CENSUS.get(name, 0)) for name, count in now.items() if count - _CENSUS.get(name, 0) >= least), key=lambda item: -item[1]) if _CENSUS else []
    _CENSUS.clear()
    _CENSUS.update(now)
    return grown[:top]


def give_back_memory() -> tuple[int, int, int, int]:
    """Collect garbage and ask the C library to hand its free memory back to the system. ``(bytes held afterwards, Python objects alive, bytes malloc has handed out, small blocks Python holds)``.

    A server that parsed big pages keeps what it freed (the allocator holds on to it), so its size only ever grows. Said at the end of a task,
    the two numbers tell a leak (objects alive keep rising from task to task) from memory that was only not given back (they stay level)."""
    import gc

    try:
        gc.collect()
        alive = len(gc.get_objects())
        trim_heap(force=True)
        return process_bytes(), alive, malloc_in_use(), sys.getallocatedblocks()
    except Exception:  # a help for reading the log, never a reason for a task to fail
        return 0, 0, 0, 0
