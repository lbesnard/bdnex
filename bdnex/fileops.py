"""The one place that moves, copies, writes or deletes a user's files.

Every command that touches a comic goes through here (``test/test_fileops.py`` fails when other code does it by hand), so that these
rules hold everywhere, including in what is written next year:

* **Nothing is written over** unless the caller says ``replace=True``. A free name is *taken* before it is used, so two processes can
  never get the same one: the finished file is hard-linked to its name (all or nothing, never an empty file under the real name), or,
  on a disk without hard links, an empty file is made exclusively and renamed over.
* **No half file under a real name**: the bytes are made under a temporary name of their own (short, so it fits whatever the real name
  does, and never shared with another writer), then put in place.
* **The original goes last**: a move to another disk removes it only when the copy is whole and in place.
* **A read-only (``copy``) source is never changed**. The one exception is asked for by name (``in_source=True``).
* **A copy needs room**: ``write.min_free_space`` stays free on the disk.

What the caller still decides: what to build, whether to replace, and whether the old file goes to the trash (``bdnex.trash``,
which itself moves files with these functions).
"""

from __future__ import annotations

import contextlib
import errno
import os
import shutil
import uuid
from pathlib import Path
from typing import Callable, Optional

from bdnex.formatting import human_size

TMP_SUFFIX = ".bdnex-tmp"
JUNK_FILES = frozenset({".DS_Store", "Thumbs.db", "thumbs.db", "desktop.ini", "Desktop.ini", ".directory"})  # with `._*`: what a system leaves in a folder that is empty otherwise


class ReadOnlyError(OSError):
    """The operation would change a file of a read-only source."""


# ------------------------------------------------------------------ checks
def free_space(path) -> int:
    """Bytes free on the disk that holds ``path`` (or will: the nearest folder that exists)."""
    folder = os.path.abspath(str(path))
    while folder and not os.path.exists(folder):
        parent = os.path.dirname(folder)
        if parent == folder:
            break
        folder = parent
    return shutil.disk_usage(folder).free


def _writable(path: str, settings, in_source: bool) -> None:
    source = settings.source_for(path) if settings is not None and not in_source else None
    if source is not None and source.mode == "copy":
        raise ReadOnlyError(errno.EROFS, f"in the read-only source {source.alias!r} (import.sources, mode copy): bdnex never changes it", path)


def _room_for(src: str, dest: str, settings) -> None:
    keep = settings.write.min_free_space * 1024 * 1024 if settings is not None else 0
    if not keep:
        return
    needed, free = os.path.getsize(src) + keep, free_space(dest)
    if free < needed:
        raise OSError(errno.ENOSPC, f"not enough free space: {human_size(free)} free, {human_size(needed)} needed (write.min_free_space)", dest)


# ------------------------------------------------------------------- names
def unique(path: Path) -> Path:
    """``path``, or ``path (2)``, ``path (3)``... when it exists. Only a proposal: another process may take it meanwhile."""
    if not path.exists():
        return path
    n = 2
    while path.with_name(f"{path.stem} ({n}){path.suffix}").exists():
        n += 1
    return path.with_name(f"{path.stem} ({n}){path.suffix}")


def _take(path: str) -> None:
    """Make ``path`` ours: an empty file, only if nothing is there (``FileExistsError`` otherwise)."""
    with open(path, "xb"):
        pass


def claim(wanted) -> Path:
    """``wanted``, or the first numbered name after it, taken at once with an empty file. For a caller that must know the name before the
    file is there; it then writes it with ``replace=True``, or gives it back with :func:`delete`."""
    wanted = Path(wanted)
    while True:
        wanted.parent.mkdir(parents=True, exist_ok=True)
        destination = unique(wanted)
        try:
            _take(str(destination))
            return destination
        except (FileExistsError, FileNotFoundError):
            continue  # taken just now (the next number), or the folder was emptied and removed meanwhile


def _into_place(ready: str, dest: str, replace: bool) -> None:
    """Rename ``ready`` to ``dest``. Without ``replace``, the name is taken first: a rename alone would write over whatever is there."""
    taken = False
    if not replace:
        try:  # the name is taken by the file itself: it is there whole or not at all
            os.link(ready, dest, follow_symlinks=False)
        except FileExistsError:
            raise
        except OSError:  # (a disk without hard links, a folder, a missing file: claimed with an empty file, as before)
            pass
        else:
            try:
                os.remove(ready)
            except OSError:
                with contextlib.suppress(OSError):
                    os.remove(dest)
                raise
            return
        _take(dest)
        taken = True
    try:
        os.replace(ready, dest)
    except BaseException:
        if taken:
            with contextlib.suppress(OSError):
                os.remove(dest)
        raise


def _tmp_for(dest: str) -> str:
    """A temporary name beside ``dest``: its own for every call, and short, so that it fits where ``dest`` does."""
    return os.path.join(os.path.dirname(dest), f".{uuid.uuid4().hex[:16]}{TMP_SUFFIX}")


def fit_name(folder, name: str, reserve: int = 0) -> str:
    """``name`` cut so that it, and ``reserve`` bytes more (an extension, a number), fit in a file name on the disk of ``folder`` (the longest
    name it takes: 255 bytes on most, less on some network and encrypted ones). Never cut in the middle of a character, nor left ending in a
    space or a dot."""
    where = os.path.abspath(str(folder))
    while where and not os.path.exists(where) and os.path.dirname(where) != where:
        where = os.path.dirname(where)
    try:
        limit = min(os.pathconf(where, "PC_NAME_MAX"), 255)
    except (OSError, ValueError, AttributeError):
        limit = 255
    room = max(limit - reserve, 1)
    raw = name.encode("utf-8", "surrogateescape")
    if len(raw) <= room:
        return name
    return raw[:room].decode("utf-8", "ignore").rstrip(" .") or name[:1]


def _same_file(a: str, b: str) -> bool:
    """One file under two spellings (`A.cbz` and `a.cbz` on a disk that ignores case)."""
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def _same_device(src: str, dest: str) -> bool:
    return os.stat(src).st_dev == os.stat(os.path.dirname(dest)).st_dev


# -------------------------------------------------------------- operations
def build(dest, write: Callable[[str], None], *, settings=None, replace: bool = False, like=None, stage: Optional[Callable[[str], None]] = None) -> None:
    """Make a new file at ``dest``: ``write(temporary_path)`` produces and checks it, and only then does it get its name. It keeps the
    permissions of the file it replaces, else of ``like``. When ``write`` raises (Ctrl-C too), nothing is left behind."""
    dest = os.path.abspath(str(dest))
    _writable(dest, settings, False)
    if not replace and os.path.lexists(dest):
        raise FileExistsError(errno.EEXIST, "there is a file there already: nothing was written", dest)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    tmp = _tmp_for(dest)
    try:
        write(tmp)
        if stage:
            stage("making sure it is on the disk")
        _flush(tmp)
        model = dest if os.path.exists(dest) and os.path.getsize(dest) else like
        if model and os.path.exists(str(model)):
            with contextlib.suppress(OSError):
                os.chmod(tmp, os.stat(str(model)).st_mode & 0o7777)
        if stage:
            stage("putting it in place")
        _into_place(tmp, dest, replace)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def copy_content(src, tmp: str) -> None:
    """For a ``write`` function of :func:`build` that starts from a copy of ``src``."""
    shutil.copyfile(str(src), tmp)


def copy(src, dest, *, settings=None, replace: bool = False) -> None:
    """Copy ``src`` to ``dest``: through a temporary name, checked for its size. ``src`` is only read."""
    src, dest = os.path.abspath(str(src)), os.path.abspath(str(dest))
    _writable(dest, settings, False)
    if not replace and os.path.lexists(dest):
        raise FileExistsError(errno.EEXIST, "there is a file there already: nothing was copied", dest)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    _room_for(src, dest, settings)
    _copy_into_place(src, dest, replace)


def _copy_into_place(src: str, dest: str, replace: bool) -> None:
    tmp = _tmp_for(dest)
    try:
        shutil.copy2(src, tmp)
        _flush(tmp)  # on the disk before the original can go
        if os.path.getsize(tmp) != os.path.getsize(src):
            raise OSError(errno.EIO, "the copy is not the size of the original")
        _into_place(tmp, dest, replace)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(tmp)
        raise


def move(src, dest, *, settings=None, replace: bool = False, in_source: bool = False) -> None:
    """Move ``src`` to ``dest``. ``in_source``: either end may be in a read-only source (only `import --clear-sources` and the restore of
    what it trashed)."""
    src, dest = os.path.abspath(str(src)), os.path.abspath(str(dest))
    if src == dest:
        return
    _writable(src, settings, in_source)
    _writable(dest, settings, in_source)
    replace = replace or _same_file(src, dest)  # a change of case only is a rename, not a file in the way
    if not replace and os.path.lexists(dest):
        raise FileExistsError(errno.EEXIST, "there is a file there already: nothing was moved", dest)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    if _same_device(src, dest):
        try:
            _into_place(src, dest, replace)
            return
        except OSError as err:
            if err.errno != errno.EXDEV:  # (two mounts of one disk: copy it, as between two disks)
                raise
    _room_for(src, dest, settings)
    _copy_into_place(src, dest, replace)
    try:
        os.remove(src)
    except OSError:
        if not replace:  # two files would be left and the next run would take the copy for a clash: put it back as it was
            with contextlib.suppress(OSError):
                os.remove(dest)
        raise


def copy_to_free_name(src, wanted, *, settings=None) -> Path:
    """:func:`copy` to ``wanted``, or to a numbered name when it is taken. Returns the name used."""
    return _to_free_name(wanted, lambda dest: copy(src, dest, settings=settings))


def move_to_free_name(src, wanted, *, settings=None, in_source: bool = False) -> Path:
    """:func:`move` to ``wanted``, or to a numbered name when it is taken. Returns the name used."""
    return _to_free_name(wanted, lambda dest: move(src, dest, settings=settings, in_source=in_source))


def _to_free_name(wanted, put: Callable[[Path], None]) -> Path:
    while True:
        dest = unique(Path(wanted))
        try:
            put(dest)
            return dest
        except FileExistsError:
            if not os.path.lexists(dest):
                raise  # not the name that was in the way (a file where a folder should be)


def delete(path, *, settings=None, in_source: bool = False) -> None:
    """Delete a file for good. Most callers want the trash instead (``bdnex.trash.move_to_trash``)."""
    path = os.path.abspath(str(path))
    _writable(path, settings, in_source)
    os.remove(path)


def remove_empty_folders(start, *, stop=None, climb: bool = True) -> list[str]:
    """Remove ``start`` when nothing but system leftovers are in it, then (``climb``) the folders above that this empties, never ``stop``
    or anything above it. Returns the folders removed."""
    folder = os.path.abspath(str(start))
    stop = os.path.abspath(str(stop)) if stop else None
    removed: list[str] = []
    while folder != stop and os.path.dirname(folder) != folder:
        try:
            names = os.listdir(folder)
            if any(name not in JUNK_FILES and not name.startswith("._") for name in names):
                break
            for name in names:
                os.remove(os.path.join(folder, name))
            os.rmdir(folder)
        except OSError:
            break  # not empty after all, a folder inside, or no right to: leave it
        removed.append(folder)
        if not climb:
            break
        folder = os.path.dirname(folder)
    return removed


def _flush(path: str) -> None:
    """Make sure the bytes are on the disk, not only in the cache, before the file takes its place."""
    with open(path, "rb") as handle:
        try:
            os.fsync(handle.fileno())
        except OSError as err:
            # EBADF: Windows refuses to flush a file opened for reading. Opening it for writing instead would fail on a read-only comic.
            if err.errno not in (errno.EINVAL, errno.ENOSYS, errno.ENOTSUP, errno.EBADF):
                raise  # a writeback failure must stop the replacement or move
