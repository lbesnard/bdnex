"""Run a function over many items in several processes, results in the order of the items.

For work that is mostly waiting on a disk (reading and hashing files). The function must not touch a database: it runs in
a forked process. Anything that does is the caller's to do with the results, in the main process.
"""

from __future__ import annotations

import multiprocessing
from concurrent.futures import ProcessPoolExecutor
from typing import Any, Callable, Iterable, Iterator

MIN_ITEMS = 4  # fewer than this is not worth starting processes for


BASE_MB = 300  # what a worker holds besides the file it reads: the interpreter, a page decoded, the library's own connection


def workers_for(configured: int = 0, biggest_bytes: int = 0, copies: int = 1, base_mb: int = BASE_MB) -> int:
    """**How many processes to start, for every tool that reads files in several at once** (write / move / convert / repair, `check --quality`, the
    duplicates' cover hashes, scan, update, relocate, import's matching): a number you set is used as it is; with ``0`` it is the CPUs less one, and no
    more than the memory allows when each worker holds ``base_mb`` + ``copies`` times the biggest file it reads. The memory counted is the smaller of what is
    free in the container (its limit less what it holds) and what the whole machine has available (other containers and the system count: a container limit
    of 5 GB did not help on a host with 0.5 GB left, two workers swapped it for 40 minutes). Never fewer than one. A new tool that forks workers asks here,
    it does not count CPUs on its own."""
    from bdnex.importer.pipeline import resolve_workers

    return resolve_workers(configured, base_mb + biggest_bytes * copies // 1048576)


def can_fork() -> bool:
    return "fork" in multiprocessing.get_all_start_methods()


# The function is looked up in the child through this global (set before the fork): a lambda or a local function can be
# used, which pickling could not carry.
_FUNCTION: Callable[[Any], Any] | None = None


def _call(item):
    try:
        return _FUNCTION(item)
    except Exception as err:
        return err


def map_ordered(function: Callable[[Any], Any], items: Iterable[Any], workers: int = 1) -> Iterator[tuple[Any, Any]]:
    """``(item, result)`` for each item, in order; ``result`` is the exception when the function raised.

    With ``workers`` > 1 (and enough items, and a platform that can fork) the items are processed in several processes at
    once; otherwise one by one in this process, with the same results.
    """
    global _FUNCTION
    items = list(items)
    if workers > 1 and len(items) >= MIN_ITEMS and can_fork():
        _FUNCTION = function
        with ProcessPoolExecutor(max_workers=workers, mp_context=multiprocessing.get_context("fork")) as pool:
            yield from zip(items, pool.map(_call, items, chunksize=1))
    else:
        for item in items:
            try:
                yield item, function(item)
            except Exception as err:
                yield item, err
