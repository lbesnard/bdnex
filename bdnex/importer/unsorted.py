"""The holding folder, and clearing what an import folder no longer needs.

A file of an import source that nothing could be matched to is *parked*: put in ``import.unsorted`` (a folder inside the collection) and recorded in the library with
no album, so the import folder empties and the files that need you have one place, the Imports page. A ``move`` source moves it, a ``copy`` source copies it (the
original stays, and the copy remembers it, so the source is not read again). Nothing is matched, fetched or written: the file is as it came.

``clear_sources`` is the one place bdnex removes anything from a ``copy`` source: an original that is unchanged since its copy was made (the size and date the copy
recorded) and whose copy is in the library and on disk goes to the trash, where ``bdnex trash`` restores it.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Callable, Optional

from bdnex import fileops, trash
from bdnex.library.database import analyse_file
from bdnex.library.scan import COMIC_EXTENSIONS, iter_comic_files

logger = logging.getLogger(__name__)


class Refused(ValueError):
    """The file is not parked, and why (nothing was changed)."""


_DAMAGE: dict[tuple, Optional[str]] = {}  # (path, size, mtime) -> why it is damaged (None: it is not); a file is read whole once, not at every look


def damage_known(path: str) -> bool:
    """Whether :func:`damage` already read this file (as it is now): asking again costs nothing."""
    try:
        stat = os.stat(path)
    except OSError:
        return False
    return (os.path.abspath(path), stat.st_size, stat.st_mtime_ns) in _DAMAGE


def damage(path: str) -> Optional[str]:
    """Why a comic file is damaged (a page that fails its checksum, an archive that does not open), or ``None``. Reads the file once; the answer is kept
    for as long as its size and date stay the same. A damaged file is never parked: it needs `bdnex repair` or a new download, not a place to sort it."""
    stat = os.stat(path)
    key = (os.path.abspath(path), stat.st_size, stat.st_mtime_ns)
    if key not in _DAMAGE:
        _DAMAGE[key] = _problem(path)
    return _DAMAGE[key]


def _problem(path: str) -> Optional[str]:
    """Open the archive and test it: why it is broken, or ``None``. A reader that is not installed (no ``unrar``) says nothing about the file: that is not damage."""
    import zipfile

    from bdnex import rartool
    from bdnex.library.scan import detect_format

    try:
        fmt = detect_format(path)
        if fmt == "cbz":
            with zipfile.ZipFile(path) as zf:
                bad = zf.testzip()
                return f"page {bad} failed its checksum" if bad is not None else None
        if fmt == "cbr":
            import rarfile

            try:
                with rartool.RarFile(path) as rf:
                    rf.namelist()
            except rarfile.RarCannotExec:
                return None
            return None
        if fmt == "pdf":
            import pymupdf

            with pymupdf.open(path):
                return None
        from bdnex.library.scan import not_a_comic

        return not_a_comic(path)
    except Exception as err:  # (a truncated or foreign file)
        return f"can not be opened: {err}"


def changed_since(path: str, stamp: str) -> bool:
    """Was the file written to after the import log's time ``stamp`` (UTC, ``YYYY-MM-DD HH:MM:SS``)? A file that can not be looked at counts as changed."""
    import calendar
    import time

    try:
        stat = os.stat(path)
        return max(stat.st_mtime, stat.st_ctime) > calendar.timegm(time.strptime(stamp, "%Y-%m-%d %H:%M:%S")) + 2
    except (OSError, ValueError):
        return True


IDENTICAL_NOTE = "the identical file is in the library: "  # (what the import log says of a file with the same bytes as one the library holds; the path follows)


def identical_file(note: Optional[str]) -> Optional[str]:
    """The library file a "the identical file is in the library: PATH" note names, or ``None`` (another kind of note, or none)."""
    return note[len(IDENTICAL_NOTE):] if note and note.startswith(IDENTICAL_NOTE) else None


def still_identical(path: str, last: dict[str, Any]) -> Optional[bool]:
    """Is a file logged as a duplicate of the same bytes still that? ``False``: the file it was identical to is gone, another size, or written to since (or this one was),
    so the log's word is no longer to be trusted; ``True``: nothing changed; ``None``: the log does not name a file (another kind of duplicate, or an old log). No file is read:
    the bytes were compared at the run, and a size or a time that moved is what says they may not be the same any more."""
    other = identical_file(last.get("note"))
    if other is None:
        return None
    try:
        return os.path.getsize(other) == os.path.getsize(path) and not changed_since(other, last["at"]) and not changed_since(path, last["at"])
    except OSError:
        return False


def folder(settings) -> Optional[Path]:
    """The holding folder (inside the collection), or ``None`` when ``import.unsorted`` is empty."""
    name = (settings.import_.unsorted or "").strip().strip("/")
    if not name or ".." in Path(name).parts or os.path.isabs(name):
        return None
    return Path(settings.require_collection()) / name


def park(library, settings, path: str) -> dict[str, Any]:
    """Put a file of an import source in the holding folder and record it with no album. Returns ``{"path": where it is now, "how": "copied" | "moved"}``.
    Raises :class:`Refused` (not under a source, no holding folder set, unreadable, not there)."""
    home = folder(settings)
    if home is None:
        raise Refused("`import.unsorted` is empty: there is no holding folder")
    source = settings.source_for(path)
    if source is None:
        raise Refused(f"{path} is not under an import source")
    src = os.path.abspath(path)
    if not os.path.isfile(src) or not src.lower().endswith(COMIC_EXTENSIONS):
        raise Refused(f"{path} is not a comic file that is there")
    if library.get_origin(src) is not None:
        raise Refused(f"{path} was already copied into the collection")
    problem = damage(src)
    if problem:
        raise Refused(f"{path} is damaged ({problem}): it stays where it is")
    stat = os.stat(src)
    dest = _into(home, source, src, settings)
    try:
        info, md5 = analyse_file(str(dest))
        with library.change():
            library.add_analysed(info, md5, original_name=os.path.basename(src))
            if source.mode == "copy":
                library.record_origin(str(dest), src, stat.st_size, stat.st_mtime)
    except Exception as err:  # the file is where it should be: the next `check` finds it; do not undo a good placement
        logger.warning(f"{dest}: put in the holding folder, but the library could not record it: {err}")
    return {"path": str(dest), "how": "copied" if source.mode == "copy" else "moved"}


def _into(home: Path, source, src: str, settings) -> Path:
    """Put the bytes of a file of ``source`` in the holding folder (moved, or copied out of a ``copy`` source). Returns where they are."""
    wanted = home / source.alias / os.path.relpath(src, source.folder)
    if source.mode == "copy":
        return fileops.copy_to_free_name(src, wanted, settings=settings)
    dest = fileops.move_to_free_name(src, wanted, settings=settings)
    prune(os.path.dirname(src), source.folder)
    return dest


def stage(library, settings, path: str) -> dict[str, Any]:
    """Put a file the import just linked to an album (it is registered at ``path``, under a source) in the holding folder, to be checked: the bytes are moved or copied (as the
    source says), the library row follows with its album, and it waits to be accepted into the collection (``bdnex move``). Returns ``{"path": where it is now, "how": ...}``.
    Raises :class:`Refused` (not under a source, no holding folder, not registered, not there)."""
    home = folder(settings)
    if home is None:
        raise Refused("`import.unsorted` is empty: there is no holding folder")
    source = settings.source_for(path)
    if source is None:
        raise Refused(f"{path} is not under an import source")
    src = os.path.abspath(path)
    if not os.path.isfile(src) or library.get_file(src) is None:
        raise Refused(f"{path} is not a file of the library that is there")
    stat = os.stat(src)
    dest = _into(home, source, src, settings)
    try:
        with library.change():
            library.repoint_file(src, str(dest))  # (the row keeps its album, its marks and its log; the bytes are the same: nothing is read again)
            if source.mode == "copy":
                library.record_origin(str(dest), src, stat.st_size, stat.st_mtime)
            library.stage_file(str(dest), origin=src)
    except Exception as err:  # the file is where it should be: the next `check` finds it
        logger.warning(f"{dest}: put in the holding folder, but the library could not follow: {err}")
    return {"path": str(dest), "how": "copied" if source.mode == "copy" else "moved"}


def leftovers(library, settings) -> list[str]:
    """Library files linked to an album, registered at a path inside an import folder and still there (a file recorded as it is, with no album, is the user's choice): an import linked them where they were and nothing moved them (a run that was
    interrupted, an older version). They show in the Library as `@source/...` and nowhere on the Imports page: staging puts them in the holding folder like the others."""
    found = []
    for source in settings.import_.sources:
        prefix = f"@{source.alias}/"
        for (file_id,) in library.conn.execute("SELECT id FROM files WHERE album_id IS NOT NULL AND substr(path, 1, ?) = ?", (len(prefix), prefix)).fetchall():
            row = library.file_by_id(file_id)
            if row and os.path.isfile(row["path"]):
                found.append(row["path"])
    return found


def prune(start: str, root: str) -> None:
    """Remove ``start`` and the folders above it that a file left empty (system leftovers ignored), up to but never including ``root``."""
    start, root = os.path.abspath(start), os.path.abspath(root)
    if start.startswith(root + os.sep):
        fileops.remove_empty_folders(start, stop=root)


def clearable(library, source, path: str) -> Optional[dict[str, Any]]:
    """The copy that makes the original at ``path`` (in a ``copy`` source) unnecessary, or ``None``: it was never copied, it changed at the source since, or the copy is
    not in the library and on disk any more."""
    if source.mode != "copy":
        return None
    copied = library.get_origin(path)
    if copied is None or not os.path.isfile(copied["path"]):
        return None
    try:
        stat = os.stat(path)
    except OSError:
        return None
    if stat.st_size != copied["size"] or abs(stat.st_mtime - (copied["mtime"] or 0)) > 2:
        return None  # edited at the source since: it is not what was copied
    return copied


def clear_sources(library, settings, say: Callable[[str], None] = print, pretend: bool = False) -> dict[str, int]:
    """Move to the trash the originals, in the ``copy`` sources, that :func:`clearable` says are safe to remove; then the folders they leave empty. A file that is
    new, skipped, still changing or changed since its copy is never touched. ``pretend``: only say what would go."""
    done = {"cleared": 0, "kept": 0, "failed": 0}
    for source in settings.import_.sources:
        if not os.path.isdir(source.folder):
            say(f"{source.alias}: the folder is not there")
            continue
        for path in iter_comic_files(source.folder):
            copy = clearable(library, source, path)
            if copy is None:
                done["kept"] += 1
                continue
            say(f"{'would clear' if pretend else 'clearing'} {os.path.relpath(path, source.folder)}  (copy: {copy['path']})")
            if pretend:
                done["cleared"] += 1
                continue
            try:
                trash.move_to_trash(library, settings, path, trash.CLEARED, forget=False)
                prune(os.path.dirname(path), source.folder)
                done["cleared"] += 1
            except OSError as err:
                say(f"    not cleared: {err}")
                done["failed"] += 1
    return done
