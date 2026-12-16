"""Stopping a task from another thread (the web page's Cancel) without cutting a file in half.

A cancel is a ``KeyboardInterrupt`` raised in the task's thread, and it can land between any two lines: after the new CBZ is in place and before
the library knows about it, say. Work that must be done whole goes inside :func:`finish_first`; a cancel that arrives then waits until the end of
the block and is raised there.
"""

from __future__ import annotations

import ctypes
import threading
from contextlib import contextmanager
from typing import Iterator

_lock = threading.Lock()
_inside: dict[int, int] = {}  # thread -> how many finish_first blocks it is in
_waiting: set[int] = set()    # threads that were asked to stop while inside one


@contextmanager
def finish_first() -> Iterator[None]:
    """What is inside is finished before a cancel of this thread takes effect."""
    me = threading.get_ident()
    with _lock:
        _inside[me] = _inside.get(me, 0) + 1
    try:
        yield
    finally:
        with _lock:
            _inside[me] -= 1
            stop = False
            if not _inside[me]:
                del _inside[me]
                stop = me in _waiting
                _waiting.discard(me)
        if stop:
            raise KeyboardInterrupt


def interrupt(thread_id: int) -> None:
    """Ask the thread to stop: at once, or at the end of the :func:`finish_first` block it is in."""
    with _lock:
        if thread_id in _inside:
            _waiting.add(thread_id)
        else:
            ctypes.pythonapi.PyThreadState_SetAsyncExc(ctypes.c_ulong(thread_id), ctypes.py_object(KeyboardInterrupt))


def asked() -> bool:
    """This thread was asked to stop and is finishing something first. Whatever waits for a person checks it: there is nothing to finish then."""
    return threading.get_ident() in _waiting
