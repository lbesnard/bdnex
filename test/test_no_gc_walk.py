"""The server runs tasks and answers requests in threads of one process, where walking the garbage collector's objects is not safe."""

import re
from pathlib import Path

import bdnex


def test_nothing_in_bdnex_walks_the_objects_of_other_threads():
    # gc.get_objects() (and get_referrers) takes a reference to a tuple another thread is still building: that thread then fails with
    # "SystemError: Objects/tupleobject.c: bad argument to internal function". It hit random requests whenever a task ended.
    root = Path(bdnex.__file__).parent
    calls = re.compile(r"gc\.get_(objects|referrers)\(\)?")
    found = [f"{path.relative_to(root)}:{number}" for path in root.rglob("*.py") for number, line in enumerate(path.read_text().splitlines(), 1)
             if calls.search(line) and "Never count the objects with" not in line]
    assert not found, f"not safe with threads: {found}"
