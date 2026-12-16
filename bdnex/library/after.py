"""The collection as it will be after a move: the files of a selection seen as the folder tree of their destinations, one folder at a time.

Pure: it takes where each file would go (``browse.plan``) and where it is now; the web page asks for one folder when it is opened, so a
collection of 20,000 files is never drawn at once.
"""

from __future__ import annotations

from typing import Iterable, Mapping


def level(planned: Mapping[int, str], paths: Mapping[int, str], ids: Iterable[int], at: str = "") -> dict:
    """What the folder ``at`` (relative to the collection, ``""`` for the top) holds after the move, among the files ``ids``.

    ``{"total", "moving", "folders": [{"name", "path", "files", "moving"}], "files": [id, ...], "unplaced": [id, ...]}``: counts are of
    everything below ``at``; a file is *moving* when its destination is not where it is now; ``unplaced`` are the files of ``ids`` that
    have no destination at all (whatever ``at`` is).
    """
    prefix = at.strip("/") + "/" if at.strip("/") else ""
    folders: dict[str, list[int]] = {}
    files: list[int] = []
    unplaced: list[int] = []
    total = moving = 0
    for file_id in ids:
        dest = planned.get(file_id)
        if dest is None:
            if file_id in paths:
                unplaced.append(file_id)
            continue
        if not dest.startswith(prefix):
            continue
        moves = dest != paths.get(file_id)
        total += 1
        moving += moves
        name, inside, _ = dest[len(prefix):].partition("/")
        if inside:
            counts = folders.setdefault(name, [0, 0])
            counts[0] += 1
            counts[1] += moves
        else:
            files.append(file_id)
    files.sort(key=lambda i: planned[i].casefold())
    unplaced.sort(key=lambda i: paths[i].casefold())
    return {"total": total, "moving": moving, "files": files, "unplaced": unplaced,
            "folders": [{"name": name, "path": prefix + name, "files": n, "moving": m}
                        for name, (n, m) in sorted(folders.items(), key=lambda item: item[0].casefold())]}
