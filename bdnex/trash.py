"""The trash: files that were replaced wait in a folder, with a record in the library.

Nothing replaced is deleted. ``bdnex trash`` lists, restores and empties it; the library remembers
where each file came from and which album it belonged to.
"""

from __future__ import annotations

import datetime
import os
from pathlib import Path
from typing import Any, Optional

from bdnex import fileops
from bdnex.fileops import unique  # noqa: F401  (also what other modules call `trash.unique`)
from bdnex.library.database import analyse_file


CLEARED = "original of a copy in the library: cleared from the import folder"  # the reason of an original `import --clear-sources` trashed


class TrashError(OSError):
    """A trashed file can not be restored or deleted, and why: the record is kept."""


GREW_A_LOT = 25  # percent: a conversion that took this much more room than its original is worth a look (a PDF drawn page by page can)
GREW = 5


def size_change(before: Optional[int], after: Optional[int]) -> Optional[dict[str, Any]]:
    """How the file made from a trashed original compares with it: ``{"size", "percent", "tone"}`` (``tone``: bad, warn, good or note, the roles
    of ``ui/color.py``: more than 25% bigger is bad, more than 5% warn, a smaller file good, about the same note). ``None``: nothing to compare."""
    if not before or not after:
        return None
    percent = round((after - before) * 100 / before)
    tone = "bad" if percent >= GREW_A_LOT else "warn" if percent > GREW else "good" if percent < -GREW else "note"
    return {"size": after, "percent": percent, "tone": tone}


def changes_of(library, entries: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    """``{trash id: size_change}`` for the entries whose converted or repaired file is known (what the Trash page and ``bdnex trash`` show beside the size)."""
    made = library.made_from_trashed(entries)
    found = {entry["id"]: size_change(entry.get("size"), made[entry["id"]]["size"]) for entry in entries if entry["id"] in made}
    return {key: value for key, value in found.items() if value}


def _inside(root: Path, path: Path) -> bool:
    """Is ``path`` inside ``root`` (symbolic links resolved)? A trash record is only data: a path in it that leads elsewhere (a record from
    another library, a hand-edited one) must never make bdnex delete or move a file that is not in the trash."""
    try:
        Path(os.path.realpath(path)).relative_to(os.path.realpath(root))
        return True
    except ValueError:
        return False


def move_to_trash(library, settings, path: str, reason: str, row: Optional[dict] = None,
                  forget: bool = True) -> int:
    """Move a file into the trash, forget it as a library file, and record it. Returns the trash id.

    ``row``: what the library knew of the file, when it is not (any more) under this path; ``forget=False``
    leaves the library's file record alone (it belongs to another path by now).
    """
    if library.in_change:  # the record must be saved before the file moves, and a change saves nothing until it ends
        raise RuntimeError("move_to_trash inside `library.change()`: do it before or after")
    source = Path(os.path.abspath(path))
    row = row if row is not None else library.get_file(str(source))
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    destination = fileops.claim(settings.trash_path / stamp / source.name)
    # recorded BEFORE the move: a crash or a locked database between the two used to leave a file in the trash that nothing knew about
    entry = None
    try:
        entry = library.add_trash(str(source), str(destination), reason,
                                  album_id=row["album_id"] if row else None, md5=row["md5"] if row else None,
                                  size=row["size"] if row else source.stat().st_size,
                                  fmt=row["format"] if row else source.suffix.lstrip(".").lower(),
                                  import_id=library.newest_import_of(row["path"]) if row and forget else None)  # (its record goes: the score comes back with it)
        fileops.move(source, destination, settings=settings, replace=True, in_source=reason == CLEARED)  # (over the empty file that holds the name)
    except BaseException:
        if source.exists():  # nothing was moved: no record of a file that is not there, and the name is given back
            if destination.exists():
                fileops.delete(destination)
            if entry is not None:
                library.delete_trash(entry)
        raise
    if row and forget:
        library.remove_file(str(source))
    return entry


def keep_copy(library, settings, path: str, reason: str, row: Optional[dict] = None) -> int:
    """Copy a file into the trash and record it, leaving the file where it is (it is about to be replaced in place).
    Returns the trash id; :func:`discard` takes the copy back out when the replacement did not happen."""
    source = Path(os.path.abspath(path))
    row = row if row is not None else library.get_file(str(source))
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    destination = fileops.claim(settings.trash_path / stamp / source.name)
    try:
        fileops.copy(source, destination, settings=settings, replace=True)
        return library.add_trash(str(source), str(destination), reason,
                                 album_id=row["album_id"] if row else None, md5=row["md5"] if row else None,
                                 size=row["size"] if row else destination.stat().st_size,
                                 fmt=row["format"] if row else destination.suffix.lstrip(".").lower())
    except BaseException:
        if destination.exists():
            fileops.delete(destination)
        _prune(destination.parent)
        raise


def discard(library, entry_id: int, settings=None) -> None:
    """Remove a copy made by :func:`keep_copy` (and its record)."""
    entry = library.get_trash(entry_id)
    if entry is None:
        return
    trashed = Path(entry["trash_path"])
    if settings is not None and not _inside(settings.trash_path, trashed):
        library.delete_trash(entry_id)  # the record points outside the trash: forget it, never delete what it names
        return
    if trashed.exists():
        fileops.delete(trashed)
        _prune(trashed.parent)
    library.delete_trash(entry_id)


def restore(library, entry_id: int, settings=None) -> Optional[str]:
    """Put a file back where it came from (or beside it with a number if that name is taken) and
    register it again. Returns the new path, or ``None`` when the trashed file no longer exists.

    With ``settings``: a record that points outside the trash, or a place under a read-only (``copy``) source, is refused
    (:class:`TrashError`, the record is kept), and a trash folder that is not there (a disk not mounted) keeps its records."""
    entry = library.get_trash(entry_id)
    if entry is None:
        raise KeyError(f"no trash entry {entry_id}")
    trashed = Path(entry["trash_path"])
    if settings is not None:
        if not _inside(settings.trash_path, trashed):
            raise TrashError(f"{trashed} is not in the trash folder ({settings.trash_path}): the record is kept, the file is not touched")
        source = settings.source_for(entry["path"])
        if source is not None and source.mode == "copy" and entry.get("reason") != CLEARED:  # (an original that was cleared from the source goes back to it: that is the point of the trash)
            raise TrashError(f"{entry['path']} is in the read-only source {source.alias!r}: bdnex never writes there")
    if not trashed.exists():
        if settings is not None and not Path(settings.trash_path).exists():
            raise TrashError(f"the trash folder {settings.trash_path} is not there (a disk that is not mounted?): the record is kept")
        library.delete_trash(entry_id)
        return None
    cleared = entry.get("reason") == CLEARED
    target = fileops.move_to_free_name(trashed, entry["path"], settings=settings, in_source=cleared)
    try:
        analysed = None if cleared else analyse_file(str(target))
        with library.change():
            if analysed:  # a cleared original is a file of the source again, not a file of the library (its copy is)
                library.add_analysed(*analysed, entry["album_id"])
                library.restore_original_name(str(target), entry["path"])
                if entry["import_id"] is not None:
                    library.give_import(entry["import_id"], str(target))
            library.delete_trash(entry_id)
    except BaseException:
        fileops.move(target, trashed, settings=settings, in_source=cleared)  # not registered: back in the trash, where its record still is
        raise
    _prune(trashed.parent)
    return str(target)


def empty(library, entries: list[dict[str, Any]], settings=None, problems: Optional[list[str]] = None) -> tuple[int, int]:
    """Delete the trashed files and their records. Returns (files deleted, bytes freed).

    With ``settings``: a record that points outside the trash is only forgotten (what it names is never deleted), and when the trash
    folder is not there (a disk not mounted) nothing is forgotten. A file that can not be deleted keeps its record and is reported
    in ``problems`` instead of stopping the rest."""
    freed = count = 0
    problems = problems if problems is not None else []
    for entry in entries:
        trashed = Path(entry["trash_path"])
        if settings is not None and not _inside(settings.trash_path, trashed):
            problems.append(f"{trashed} is not in the trash folder: its record is dropped, the file is not touched")
            library.delete_trash(entry["id"])
            continue
        if not trashed.exists() and settings is not None and not Path(settings.trash_path).exists():
            problems.append(f"the trash folder {settings.trash_path} is not there (a disk not mounted?): {trashed.name} is kept in the list")
            continue
        try:
            if trashed.exists():
                size = trashed.stat().st_size
                fileops.delete(trashed)
                freed += size
                count += 1
                _prune(trashed.parent)
        except OSError as err:
            problems.append(f"{trashed}: {err}")  # its record stays: it is still there
            continue
        library.delete_trash(entry["id"])
    return count, freed


def _prune(folder: Path) -> None:
    """Remove the (dated) folder when nothing is left in it."""
    fileops.remove_empty_folders(folder, climb=False)
