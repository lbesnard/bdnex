"""Backups of the library file: a copy now and then, kept for a few days, made without stopping anything.

Why: a SQLite file that is damaged (a disk fault, a copy made while it was in use, a mount that cannot lock) is a
whole library lost, and the copies bdnex keeps when it upgrades the schema stop at the day of the upgrade.

How: SQLite's own online backup (``Connection.backup``) reads one consistent state while others go on writing (in
write-ahead mode nobody waits). The copy is checked (``PRAGMA quick_check``) before it is kept, so a library that
cannot be read in full is *said* instead of being copied: the first sign of a damage is often a backup that fails.
A bad copy never replaces or prunes a good one. Copies are gzipped (``bdnex-YYYYmmdd-HHMMSS.sqlite.gz``) beside
the library, in ``backups/`` (``backup.folder`` moves it).

Never raises into a command: a backup is a help, never a reason for an import to fail.
"""

from __future__ import annotations

import contextlib
import gzip
import json
import logging
import os
import shutil
import sqlite3
import time
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Optional
from urllib.parse import quote

logger = logging.getLogger(__name__)

PREFIX, SUFFIX = "bdnex-", ".sqlite.gz"
STATE = "state.json"
MIN_KEPT = 2                # whatever their age, the newest copies are kept: a week away from the computer must not empty the folder
MIN_SIZE = 1024 * 1024      # a library smaller than this is a new one: nothing to protect yet
DISABLE_ENV = "BDNEX_NO_AUTO_BACKUP"  # the tests set it: a library made by a test is not backed up behind its back


@dataclass
class Result:
    ok: bool
    message: str
    path: Optional[str] = None   # the copy that was made
    skipped: bool = False        # nothing to do (not due, not enough room...): not an error of the library


def folder_of(settings) -> Path:
    chosen = (settings.backup.folder or "").strip()
    if chosen:
        return Path(os.path.expanduser(chosen))
    return Path(os.path.abspath(os.path.expanduser(str(settings.library_path)))).parent / "backups"


def _wal(path: str) -> str:
    return path + "-wal"


def stamp(library: str) -> list:
    """Changes when the library is written: the date and size of the file and of its write-ahead log."""
    out = []
    for name in (library, _wal(library)):
        try:
            info = os.stat(name)
            out += [info.st_mtime_ns, info.st_size]
        except OSError:
            out += [0, 0]
    return out


def copies(folder: Path) -> list[Path]:
    """The kept copies, newest first."""
    if not folder.is_dir():
        return []
    found = [p for p in folder.iterdir() if p.name.startswith(PREFIX) and p.name.endswith(SUFFIX) and p.is_file()]
    return sorted(found, key=lambda p: (p.stat().st_mtime, p.name), reverse=True)


def read_state(folder: Path) -> dict:
    try:
        return json.loads((folder / STATE).read_text())
    except (OSError, ValueError):
        return {}


def _write_state(folder: Path, state: dict) -> None:
    try:
        tmp = folder / (STATE + ".tmp")
        tmp.write_text(json.dumps(state))
        os.replace(tmp, folder / STATE)
    except OSError as err:
        logger.debug("backup state not written: %s", err)


@contextlib.contextmanager
def _single_flight(folder: Path) -> Iterator[bool]:
    """One backup at a time across processes (the server, a command, the workers of a run): the others skip, they do not wait."""
    try:
        import fcntl
    except ImportError:  # no flock here: as it was, several may start
        yield True
        return
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / ".lock", "a+") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _megabytes(n: float) -> str:
    return f"{n / 1024 / 1024:.0f} MiB"


def room_problem(settings, library: str, folder: Path) -> Optional[str]:
    """Why a copy would not fit (``None``: it does). The copy is made whole, then compressed: about one and a half times the file, and
    ``backup.min_free_space`` MiB must stay free on top."""
    try:
        size = os.path.getsize(library)
        free = shutil.disk_usage(folder if folder.exists() else folder.parent).free
    except OSError:
        return None
    need = int(size * 1.5) + settings.backup.min_free_space * 1024 * 1024
    if free < need:
        return f"not enough room on the disk of {folder}: {_megabytes(free)} free, {_megabytes(need)} needed (a copy and its compressed form, and backup.min_free_space)"
    return None


def prune(folder: Path, keep_days: int, now: Optional[float] = None) -> list[Path]:
    """Remove the copies older than ``keep_days``, but always keep the newest ``MIN_KEPT``. Leftovers of an interrupted copy go too."""
    now = time.time() if now is None else now
    gone = []
    for index, path in enumerate(copies(folder)):
        if index >= MIN_KEPT and path.stat().st_mtime < now - keep_days * 86400:
            try:
                path.unlink()
                gone.append(path)
            except OSError as err:
                logger.warning("old backup %s not removed: %s", path, err)
    if folder.is_dir():
        for path in folder.iterdir():
            if path.name.endswith((".part", ".tmp")) and path.name != STATE + ".tmp" and path.stat().st_mtime < now - 3600:
                with contextlib.suppress(OSError):
                    path.unlink()
    return gone


def make(settings, reason: str = "") -> Result:
    """Make a copy of the library now. Returns what happened; never raises."""
    library = os.path.abspath(os.path.expanduser(str(settings.library_path)))
    folder = folder_of(settings)
    try:
        if not os.path.exists(library):
            return Result(False, f"no library at {library}", skipped=True)
        with _single_flight(folder) as mine:
            if not mine:
                return Result(True, "another backup is running", skipped=True)
            return _make(settings, library, folder, reason)
    except Exception as err:  # whatever it is: the caller goes on
        logger.exception("backup failed")
        return Result(False, f"the backup failed: {err}")


def _fail(folder: Path, message: str, source_stamp: list) -> Result:
    state = read_state(folder)
    state.update(attempt=time.time(), error=message)
    _write_state(folder, state)
    return Result(False, message)


def _make(settings, library: str, folder: Path, reason: str) -> Result:
    folder.mkdir(parents=True, exist_ok=True)
    before = stamp(library)
    problem = room_problem(settings, library, folder)
    if problem:
        logger.warning("backup skipped: %s", problem)
        return _fail(folder, problem, before)
    name = PREFIX + time.strftime("%Y%m%d-%H%M%S") + SUFFIX
    raw, part, final = folder / (name[:-3] + ".tmp"), folder / (name + ".part"), folder / name
    try:
        source = sqlite3.connect(f"file:{quote(library)}?mode=ro", uri=True, timeout=60)
        try:
            target = sqlite3.connect(str(raw))
            try:
                source.backup(target)  # one consistent state, whatever is written meanwhile
            finally:
                target.close()
        finally:
            source.close()
        check = sqlite3.connect(f"file:{quote(str(raw))}?mode=ro", uri=True)
        try:
            verdict = [row[0] for row in check.execute("PRAGMA quick_check")]
        finally:
            check.close()
        if verdict != ["ok"]:
            raise sqlite3.DatabaseError("the copy fails PRAGMA quick_check: " + "; ".join(verdict[:3]))
        with open(raw, "rb") as plain, gzip.open(part, "wb", compresslevel=5) as packed:
            shutil.copyfileobj(plain, packed, 1024 * 1024)
        os.replace(part, final)
    except (sqlite3.Error, OSError) as err:
        for leftover in (raw, part):
            with contextlib.suppress(OSError):
                leftover.unlink()
        message = (f"the library cannot be copied whole ({err}): it may be damaged. Stop what writes to it, and see "
                   "docs/guides/maintaining.md (Backups) before anything else; the earlier copies are untouched")
        logger.error("backup failed: %s", message)
        return _fail(folder, message, before)
    finally:
        _remove_database(raw)  # (checking the copy leaves a -wal and a -shm beside it)
    # the stamp is taken after the copy: reading the library may itself touch its files, which would look like a change
    _write_state(folder, {"stamp": stamp(library), "attempt": time.time(), "ok": time.time(), "error": "", "last": final.name})
    gone = prune(folder, settings.backup.keep_days)
    size = final.stat().st_size
    return Result(True, f"{final.name} ({_megabytes(size)}" + (f", {len(gone)} old copy(ies) removed" if gone else "") + ")" + (f" [{reason}]" if reason else ""), str(final))


def _remove_database(path: Path) -> None:
    """A temporary database of ours, with what SQLite puts beside it."""
    for leftover in (path, Path(str(path) + "-wal"), Path(str(path) + "-shm")):
        with contextlib.suppress(OSError):
            leftover.unlink()


def restore(settings, name: str) -> Result:
    """Put the library back as the copy ``name`` (one of :func:`copies`) has it. Returns what happened; never raises.

    In this order, and the library is not touched unless all before it went well: the copy is unpacked and checked (``quick_check``, and not from a newer
    bdnex); the library as it is now is copied (so a restore can be taken back); then the copy is written into the library with SQLite's backup, which
    takes its locks like any other writer (the file is never swapped under those who have it open)."""
    library = os.path.abspath(os.path.expanduser(str(settings.library_path)))
    folder = folder_of(settings)
    chosen = next((p for p in copies(folder) if p.name == name), None)  # (only a listed copy: never a path somebody typed)
    if chosen is None:
        return Result(False, f"no backup named {name} in {folder} (`bdnex backup --list`)")
    if not os.path.exists(library):
        return Result(False, f"no library at {library}")
    raw = folder / (name[:-3] + ".restore.tmp")
    try:
        problem = _unpack(settings, chosen, raw)  # first: making the safety copy prunes old ones, and the chosen one may be old
        if problem:
            return Result(False, f"{name} was not restored, the library is as it was: {problem}")
        safety = make(settings, "before a restore")
        if not safety.ok or safety.skipped:
            return Result(False, f"{name} was not restored, the library is as it was: it could not be copied first ({safety.message})")
        with _single_flight(folder) as mine:
            if not mine:
                return Result(False, f"{name} was not restored, the library is as it was: a backup is running, try again in a minute")
            source = sqlite3.connect(f"file:{quote(str(raw))}?mode=ro", uri=True)
            try:
                target = sqlite3.connect(library, timeout=60)
                try:
                    source.backup(target)
                finally:
                    target.close()
            finally:
                source.close()
        from bdnex.library.database import Library

        Library.for_settings(settings).close()  # a copy made by an older bdnex is brought up to date now
        before = os.path.basename(safety.path)
        return Result(True, f"the library is back as it was in {name}; what it held just before is in {before}", safety.path)
    except Exception as err:
        logger.exception("restore failed")
        return Result(False, f"the restore of {name} failed: {err}. The copy made just before it is in {folder} (`bdnex backup --list`)")
    finally:
        _remove_database(raw)


def _unpack(settings, packed: Path, raw: Path) -> Optional[str]:
    """Unpack a copy to ``raw`` and check it; why it cannot be used, or ``None``."""
    from bdnex.library.database import SCHEMA_VERSION

    try:
        with gzip.open(packed, "rb") as source, open(raw, "wb") as target:
            shutil.copyfileobj(source, target, 1024 * 1024)
        check = sqlite3.connect(f"file:{quote(str(raw))}?mode=ro", uri=True)
        try:
            verdict = [row[0] for row in check.execute("PRAGMA quick_check")]
            version = check.execute("PRAGMA user_version").fetchone()[0]
            tables = {row[0] for row in check.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        finally:
            check.close()
    except (OSError, EOFError, zlib.error, sqlite3.Error) as err:
        return f"the copy cannot be read ({err})"
    if verdict != ["ok"]:
        return "the copy fails PRAGMA quick_check: " + "; ".join(verdict[:3])
    if "files" not in tables:
        return "the copy is not a bdnex library"
    if version > SCHEMA_VERSION:
        return f"the copy was made by a newer bdnex (schema v{version}, this one knows v{SCHEMA_VERSION})"
    return None


def due(settings, now: Optional[float] = None) -> Optional[str]:
    """Why a copy should be made now (``None``: it should not): none exists, or the last is older than ``backup.every_hours`` and the library changed since."""
    if not settings.backup.enabled or os.environ.get(DISABLE_ENV):
        return None
    library = os.path.abspath(os.path.expanduser(str(settings.library_path)))
    try:
        if os.path.getsize(library) < MIN_SIZE:
            return None
    except OSError:
        return None
    now = time.time() if now is None else now
    folder = folder_of(settings)
    state = read_state(folder)
    if now - state.get("attempt", 0) < settings.backup.every_hours * 3600:
        return None  # one try per period, a failing one included: a full disk must not be retried every few minutes
    kept = copies(folder)
    if not kept:
        return "no backup yet"
    if now - kept[0].stat().st_mtime < settings.backup.every_hours * 3600:
        return None
    if state.get("stamp") == stamp(library):
        return None
    return "the library changed since the last backup"


def ensure_first(settings, say=None) -> Optional[Result]:
    """For a command: when the library is real and has no backup at all, make one (and say so: it takes a little while)."""
    try:
        if not settings.backup.enabled or os.environ.get(DISABLE_ENV):
            return None
        library = os.path.abspath(os.path.expanduser(str(settings.library_path)))
        if not os.path.exists(library) or os.path.getsize(library) < MIN_SIZE or copies(folder_of(settings)):
            return None
        if read_state(folder_of(settings)).get("attempt", 0) > time.time() - settings.backup.every_hours * 3600:
            return None  # tried lately and it failed: said then, not at every command
        if say:
            say(f"bdnex: there is no backup of your library yet: making one in {folder_of(settings)} (a minute, once)...")
        result = make(settings, "first backup")
        if say and not result.skipped:
            say(("bdnex: backup " if result.ok else "bdnex: BACKUP FAILED: ") + result.message)
        return result
    except Exception:  # never a reason for a command to stop
        logger.debug("first backup not made", exc_info=True)
        return None


def summary(settings) -> dict:
    """What `bdnex check` and the page can say: the newest copy, and the last error."""
    folder = folder_of(settings)
    kept = copies(folder)
    state = read_state(folder)
    return {"folder": str(folder), "count": len(kept), "newest": kept[0] if kept else None,
            "age_hours": (time.time() - kept[0].stat().st_mtime) / 3600 if kept else None, "error": state.get("error", "")}
