"""SQLite-backed library: files, albums, series, people, genres and a source cache."""

from __future__ import annotations

import contextlib
import dataclasses
import datetime
import json
import logging
import os
import re
import shutil
import sqlite3
import sys
import weakref
import zlib
from typing import Any, Iterable, Optional
from urllib.parse import quote

from bdnex.library.hashing import file_md5
from bdnex.library.query import FROM_JOINS, build_sql, compile_query, fold, register_functions, run_query, split_query
from bdnex.library.series_list import special_kinds
from bdnex.library.models import LEGACY_ROLES, AlbumInfo, SeriesInfo
from bdnex.library.scan import inspect_file, iter_comic_files
from bdnex.library.schema import AUTHOR_IDS_IN, MIGRATIONS, ORIGINAL_NAMES_IN

SCHEMA_VERSION = len(MIGRATIONS)
PAGES_COMPRESSED_IN = 11  # the schema version whose upgrade compresses the stored pages (see `_compress_stored_pages`)

logger = logging.getLogger(__name__)


class SchemaTooNewError(RuntimeError):
    """The database was created by a newer bdnex."""


class BackupError(RuntimeError):
    """The copy kept before an upgrade could not be made: the upgrade is not done."""


class LibraryRootError(RuntimeError):
    """The database holds paths relative to the library folder, but no folder is configured."""


def sqlite_has_wal_reset_bug(version: Optional[tuple] = None) -> bool:
    """Is this SQLite one with the "WAL-reset" bug? A checkpoint racing a write transaction, in write-ahead-log mode with several connections open
    on the file, can silently lose pages and corrupt the database (https://sqlite.org/news.html). It is in every version from 3.7.0 to 3.51.2; fixed in
    3.51.3 and later, and backported to 3.50.7 and 3.44.6. A library kept in WAL mode by an affected SQLite is at risk whenever the web page, an
    import and a command use it together: the rollback journal has no such bug."""
    found = tuple(version if version is not None else sqlite3.sqlite_version_info)
    fixed = found >= (3, 51, 3) or (3, 50, 7) <= found < (3, 51, 0) or (3, 44, 6) <= found < (3, 45, 0)
    return found >= (3, 7, 0) and not fixed


_WAL_BUG_SAID = False


def _say_wal_bug_once() -> None:
    global _WAL_BUG_SAID
    if not _WAL_BUG_SAID:
        _WAL_BUG_SAID = True
        print(f"warning: this Python uses SQLite {sqlite3.sqlite_version}, which has a bug that can corrupt a library in write-ahead-log mode (fixed in 3.51.3): "
              "the library is kept in the rollback journal instead (a little slower when the web page and an import use it together). "
              "The Docker image has a fixed SQLite; elsewhere, install one or use `pysqlite3`/a newer Python.", file=sys.stderr)


class _Inherited:
    """What a library's connection becomes in a process that was forked from the one that opened it (see :func:`_in_the_child`)."""

    def close(self):
        pass

    def __getattr__(self, name):
        raise sqlite3.ProgrammingError("this library was opened before the process was forked: a worker opens its own (Library.for_settings)")


_OPEN = weakref.WeakSet()  # the libraries of this process
_INHERITED: list = []  # connections of the parent, kept (never closed) in a child


def _in_the_child() -> None:
    """After a fork, the child must never use *or close* a connection of its parent. SQLite says so: a connection carried across
    a fork shares the file's locks and its write-ahead log with the parent without knowing it, and closing it in the child (which
    believes it is the last user) can checkpoint and delete the log while the parent still writes. The workers of ``write``, ``move``,
    ``update``, the import and the web page's tasks are forked from a process that holds libraries: here each of them is set aside
    (kept alive, so nothing closes it) and replaced by one that refuses to be used, so a slip is an error, not a corrupted file."""
    for library in list(_OPEN):
        connection = library.__dict__.get("conn")
        if connection is not None and not isinstance(connection, _Inherited):
            _INHERITED.append(connection)
            library.conn = _Inherited()
    _OPEN.clear()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_in_the_child)


def analyse_file(path):
    """``(FileInfo, md5)`` of a comic file: the slow part of registering it (the whole file is read twice). It
    touches no database, so it can run in another process."""
    info = inspect_file(path)
    return info, file_md5(info.path)


def analyse_many(paths: list, workers: int = 1):
    """``(path, (FileInfo, md5) or an Exception)`` for each path, in order. With ``workers`` > 1 the files are
    read in several processes at once (a big collection on a slow disk is mostly waiting)."""
    from bdnex.parallel import map_ordered

    yield from map_ordered(analyse_file, paths, workers)


class _Connection(sqlite3.Connection):
    """A connection whose ``with conn:`` blocks can be held together. Normally each one commits when it ends. Inside :meth:`Library.change`
    they must not (nearly every method of the library has one, and Python's own commits everything, however deep it is): each becomes a
    savepoint, and the one commit comes at the end of the change."""

    changing = False  # inside `Library.change`
    _points = 0

    def __enter__(self):
        if not self.changing:
            return super().__enter__()
        self._points += 1
        self.execute(f"SAVEPOINT part{self._points}")
        return self

    def __exit__(self, kind, value, traceback):
        if not self.changing:
            return super().__exit__(kind, value, traceback)
        point = f"part{self._points}"
        self._points -= 1
        if kind is not None:  # this part is taken back, as its own transaction would have been
            self.execute(f"ROLLBACK TO {point}")
        self.execute(f"RELEASE {point}")
        return False

    def commit(self):
        if not self.changing:
            super().commit()


class Library:
    """Open (and create / migrate if needed) a bdnex library database.

    Use ``":memory:"`` for a throwaway database.

    ``root`` is the library folder (``collection_path`` in the configuration). The paths of files under it
    are stored relative to it, so moving the collection only means changing ``collection_path``; other
    files keep their absolute path. The API always takes and returns absolute paths.
    """

    @classmethod
    def for_settings(cls, settings, readonly=False, sync_sources=True, ephemeral=False) -> "Library":
        """The library of a loaded configuration (its database and its ``collection_path``). ``ephemeral``: an empty library in
        memory instead of the file (a preview of a library that does not exist yet: nothing is created)."""
        from bdnex.config import PLACEHOLDER_COLLECTION

        root = settings.collection_path if settings.collection_path not in ("", PLACEHOLDER_COLLECTION) else None
        library = cls(":memory:" if ephemeral else settings.library_path, root=root, readonly=readonly, wal=settings.library_wal)
        from bdnex import quality

        from bdnex.library import browse, query

        query.configure(browse.strong_of(settings))  # `colour:` in a query is worked out with the same threshold as the review screen
        quality.configure(settings.quality.page_height_in)  # the page a new file's pictures are measured against
        if settings.import_.sources and not readonly and sync_sources:  # files under a source are stored as @alias/…
            for problem in library.sync_sources([(source.alias, source.folder) for source in settings.import_.sources]):
                print(f"warning: {problem}", file=sys.stderr)
        if not readonly and not ephemeral:  # a real library with no backup at all gets one, whichever command opened it first
            from bdnex.library import backup

            backup.ensure_first(settings, lambda text: print(text, file=sys.stderr))
        return library

    def __init__(self, path=":memory:", root=None, readonly=False, wal=True):
        """``readonly``: open the file read-only, changing nothing (no migration, no path rewriting); for servers.
        ``wal``: keep the file in write-ahead-log mode, where readers and the writer do not wait for each other (``library_wal``)."""
        if path != ":memory:":
            path = os.path.expanduser(str(path))
            if not readonly:
                os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.path = path
        self.readonly = readonly
        if readonly:
            # a read-only connection may be closed by another thread than the one that opened it (a web request
            # is set up and torn down in different worker threads)
            # the path is quoted (a `?`, `#` or `%` in it would cut or change the address), and a busy file is waited for (an import commits)
            self.conn = sqlite3.connect(f"file:{quote(os.path.abspath(path))}?mode=ro", uri=True, check_same_thread=False, timeout=30, factory=_Connection)
        else:
            self.conn = sqlite3.connect(path, timeout=30, factory=_Connection)  # several processes may write (see `Organizer.run(workers=)`)
        _OPEN.add(self)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        register_functions(self.conn)
        sql = logging.getLogger("bdnex.sql")
        if sql.isEnabledFor(logging.DEBUG):  # `-vvv`: every statement, with the thread that runs it
            self.conn.set_trace_callback(lambda statement: sql.debug("%s", statement))
        self.root = os.path.abspath(os.path.expanduser(str(root))).rstrip("/") if root else None
        if readonly:
            self.conn.execute("PRAGMA query_only = ON")
            found = self.schema_version
            if found != SCHEMA_VERSION:
                self.conn.close()
                raise SchemaTooNewError(
                    f"{self.path} has schema v{found}, this bdnex needs v{SCHEMA_VERSION}: `ls`, `stats` and `review --list` "
                    "are read-only and never upgrade it; run `bdnex` once instead (it upgrades the library, after keeping a copy of it, "
                    "and changes no file)")
            self._load_roots()
            return
        self._migrate()
        if path != ":memory:":  # after the upgrade and its copy: switching the mode changes the file, and a refused upgrade leaves it as it was
            self.journal_mode = self._set_journal_mode(wal)
        self._load_roots()
        self._adopt_root()

    # ----------------------------------------------------------------- changes
    @property
    def in_change(self) -> bool:
        return self.conn.changing

    @contextlib.contextmanager
    def change(self):
        """Several writes that belong together: all of them are saved, or (an error, a crash, a full disk) none.

        ``with library.change():`` around the calls. Nothing slow inside it (no reading of a comic, no file moved, no network): others
        who want to write wait until it ends."""
        if self.conn.changing:  # already in one: this is a part of it
            with self.conn:
                yield
            return
        if not self.conn.in_transaction:
            self.conn.execute("BEGIN IMMEDIATE")  # the write lock now: waiting for it half way through would fail instead of waiting
        self.conn.changing = True
        try:
            yield
        except BaseException:
            self.conn.changing = False
            self.conn.rollback()
            raise
        self.conn.changing = False
        try:
            self.conn.commit()
        except BaseException:
            self.conn.rollback()
            raise

    # ------------------------------------------------------------------ setup
    @contextlib.contextmanager
    def _migration_lock(self):
        """Only one process migrates a library at a time: a second one (the web page and a command, two commands) waits here, then finds nothing
        left to do. Without it both read the old version, both ran the step, and the second failed on a column that was already there."""
        if self.path == ":memory:":
            yield
            return
        try:
            import fcntl
        except ImportError:  # not a platform with flock: as before
            yield
            return
        try:
            handle = open(self.path, "rb")  # the library file itself: a lock file beside it would be one more thing left on the disk
        except OSError:  # not there yet (a new library): nothing to race for
            yield
            return
        with handle:
            fcntl.flock(handle, fcntl.LOCK_EX)  # (a BSD lock: SQLite's own locks on the same file are another kind and do not clash)
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)

    def _migrate(self):
        with self._migration_lock():
            self._migrate_locked()

    def _migrate_locked(self):
        current = self.conn.execute("PRAGMA user_version").fetchone()[0]
        if current > SCHEMA_VERSION:
            raise SchemaTooNewError(
                f"{self.path} has schema v{current}, this bdnex only knows v{SCHEMA_VERSION}")
        if current and current < SCHEMA_VERSION:
            self._back_up(current)
        for version in range(current, SCHEMA_VERSION):
            logger.info(f"Migrating library schema to v{version + 1}")
            with self.conn:
                self.conn.executescript("BEGIN;" + MIGRATIONS[version])
                self.conn.execute(f"PRAGMA user_version = {version + 1}")
        if current and current < PAGES_COMPRESSED_IN <= SCHEMA_VERSION:
            self._compress_stored_pages()
        if current and current < ORIGINAL_NAMES_IN <= SCHEMA_VERSION:
            self._fill_original_names()
        if current and current < AUTHOR_IDS_IN <= SCHEMA_VERSION:
            self._fill_author_ids()

    def _fill_author_ids(self) -> None:
        """Part of the upgrade to the schema with ``people.bedetheque_id`` (once): every album page already stored says who its credits are (each name links to
        the author's page, whose address holds the id). No request is made."""
        from bdnex.importer.bedetheque.parser import author_ids

        urls = [row["url"] for row in self.conn.execute("SELECT url FROM source_cache WHERE source = 'bedetheque' AND kind = 'album'")]
        found = 0
        with self.conn:
            for url in urls:
                page = self.cache_get("bedetheque", "album", url)
                if page:
                    found += self.note_author_ids(author_ids(page.decode("utf-8", "replace")))
        if found:
            logger.info(f"Found the site's id of {found:,} author(s) in the {len(urls):,} album pages stored")

    def note_author_ids(self, ids: dict[str, int]) -> int:
        """Remember the site's id of the people an album page credits (``{credited name: id}``). Only a person with no id yet takes one, and a name no person
        has (nor an alias of one: a name split between several people says nothing about either) is passed over. How many people took an id."""
        taken = 0
        for name, site_id in ids.items():
            person = self.conn.execute("SELECT id FROM people WHERE name = ?", (name,)).fetchone() \
                or self.conn.execute("SELECT person_id AS id FROM person_aliases WHERE alias = ?", (name,)).fetchone()  # (never makes a person: an old page may name one no longer here)
            if person:
                taken += self.conn.execute("UPDATE people SET bedetheque_id = ? WHERE id = ? AND bedetheque_id IS NULL", (int(site_id), person["id"])).rowcount
        return taken

    def _fill_original_names(self) -> None:
        """Part of the upgrade to the schema with ``files.original_name`` (once): the name each file had before bdnex moved or renamed it,
        where the library still knows it. A name nothing vouches for is left NULL: a name bdnex made itself would be worse than none."""
        names = self._earlier_names()
        found = [(name, row["id"]) for row in self.conn.execute("SELECT id, path FROM files")
                 if (name := names(row["id"], row["path"]))]
        with self.conn:
            self.conn.executemany("UPDATE files SET original_name = ? WHERE id = ?", found)
        if found:
            logger.info(f"Found the original name of {len(found):,} file(s)")

    def _earlier_names(self):
        """A function ``(file id or None, stored path) -> the file name it was imported under, or None``. It goes back through the moves and
        conversions of the undo journal, then to where a copy came from (or where a file in the holding folder did); the name it ends at
        counts only when an import was logged for a file of that name."""
        moves: dict[str, list[tuple[int, str]]] = {}
        for row in self.conn.execute("SELECT id, old_path, new_path FROM operations WHERE undone = 0 AND old_path != new_path ORDER BY id"):
            moves.setdefault(row["new_path"], []).append((row["id"], row["old_path"]))
        sources = {row["file_id"]: row["origin"] for row in self.conn.execute("SELECT file_id, origin FROM staged_files")}
        sources.update((row["file_id"], row["origin"]) for row in self.conn.execute("SELECT file_id, origin FROM origins"))
        imported = {os.path.basename(row[0]) for row in self.conn.execute("SELECT DISTINCT path FROM import_log")}

        def back(path: str) -> str:
            before = float("inf")
            while earlier := [move for move in moves.get(path, ()) if move[0] < before]:
                before, path = earlier[-1]
            return path

        def name(file_id: Optional[int], path: str) -> Optional[str]:
            path = back(path)
            if file_id in sources:
                path = back(sources[file_id])
            found = os.path.basename(path)
            return found if found in imported else None

        return name

    def rename_cover_file(self, old: str, new: str) -> None:
        """The cover cache moved a picture: the albums that use it follow."""
        with self.conn:
            self.conn.execute("UPDATE albums SET cover_file = ? WHERE cover_file = ?", (new, old))

    def restore_original_name(self, path, was_at) -> None:
        """A file that comes back (out of the trash) is registered anew: its name is not a first one. What the records say of the path it
        had, ``was_at``, or nothing."""
        with self.conn:
            self.conn.execute("UPDATE files SET original_name = ? WHERE path = ?",
                              (self._earlier_names()(None, self._store(was_at)), self._store(path)))

    def _compress_stored_pages(self, batch: int = 200) -> None:
        """Part of the upgrade to the schema that stores pages compressed (once): compress the pages stored plain, a few hundred at
        a time (an interruption loses nothing: both kinds are read), then give the room back to the disk."""
        kinds = ",".join("?" * len(self.COMPRESSED_KINDS))
        row = self.conn.execute(f"SELECT COUNT(*), COALESCE(SUM(LENGTH(content)), 0) FROM source_cache WHERE kind IN ({kinds}) "
                                "AND substr(content, 1, 1) != x'78'", self.COMPRESSED_KINDS).fetchone()
        total, size = row[0], row[1]
        if not total:
            return
        print(f"bdnex: compressing the {total:,} stored pages ({size / 2**30:.1f} GiB) once, to a tenth of their size: this takes "
              "a few minutes; the copy of your library is kept as noted above", file=sys.stderr)
        count = after = last = 0
        while True:
            rows = self.conn.execute(f"SELECT rowid, content FROM source_cache WHERE kind IN ({kinds}) AND rowid > ? "
                                     "ORDER BY rowid LIMIT ?", (*self.COMPRESSED_KINDS, last, batch)).fetchall()
            if not rows:
                break
            with self.conn:
                for rowid, content in rows:
                    last = rowid
                    if not isinstance(content, bytes) or content[:1] == b"x":
                        continue  # already compressed, or not a page (a NULL, or text from a very old version): left as it is
                    packed = zlib.compress(content, 6)
                    self.conn.execute("UPDATE source_cache SET content = ? WHERE rowid = ?", (packed, rowid))
                    count, after = count + 1, after + len(packed)
            if count and count % 2000 < batch:
                print(f"bdnex:   {count:,}/{total:,} pages", file=sys.stderr)
        try:
            self.conn.execute("VACUUM")  # the freed pages go back to the file system only now (it needs room to work: it may not have it)
        except sqlite3.Error as err:
            print(f"bdnex: the pages are compressed, but the file could not be shrunk now ({err}); `sqlite3 <library> VACUUM` does it later",
                  file=sys.stderr)
        print(f"bdnex: pages compressed: {size / 2**30:.1f} GiB -> {after / 2**30:.1f} GiB", file=sys.stderr)

    def _back_up(self, version: int) -> None:
        """Before an upgrade changes the file for good (an older bdnex can not open it any more), keep a copy:
        ``<library>.bak-v<version>``. One copy per version; an existing one is never overwritten."""
        if self.path == ":memory:":
            return
        target = f"{self.path}.bak-v{version}"
        if os.path.exists(target):
            if self._backup_is_good(target, version):
                return
            os.replace(target, target + ".unusable")  # an earlier, cut-short copy: never trusted, kept aside, and made again
        free = shutil.disk_usage(os.path.dirname(os.path.abspath(self.path))).free
        if free < os.path.getsize(self.path) * 1.1:
            raise BackupError(f"{self.path} (schema v{version}) must be upgraded to v{SCHEMA_VERSION}, and a copy of it is kept first, but "
                              f"there are only {free / 2**30:.1f} GiB free next to it for the {os.path.getsize(self.path) / 2**30:.1f} GiB copy: "
                              "free some room (nothing was changed)")
        partial = target + ".part"
        try:
            copy = sqlite3.connect(partial)
            try:
                with copy:
                    self.conn.backup(copy)
            finally:
                copy.close()
            os.replace(partial, target)  # whole, or not there at all
        except (sqlite3.Error, OSError) as err:
            with contextlib.suppress(OSError):
                os.remove(partial)
            raise BackupError(f"could not keep a copy of {self.path} before upgrading it ({err}); nothing was changed") from err
        print(f"bdnex: your library (schema v{version}) is being upgraded to v{SCHEMA_VERSION}; the old one is kept "
              f"as {target}", file=sys.stderr)

    def _set_journal_mode(self, wal: bool) -> str:
        """The default mode makes a writer that waits to commit stop every new reader, and a slow reader stop the writer: the web page (one
        request every few seconds) and an import then wait on each other for the 30 s of the timeout and fail with "database is locked". In
        write-ahead-log mode readers read the last committed state while the writer writes. It needs a disk SQLite can map memory on (not a
        network share): when the file cannot be switched, it stays as it is and everything works as before. Returns the mode in force."""
        if wal and sqlite_has_wal_reset_bug():  # (a file that is in WAL mode is switched back: the bug is in WAL mode only)
            _say_wal_bug_once()
            wal = False
        try:
            return str(self.conn.execute(f"PRAGMA journal_mode = {'WAL' if wal else 'DELETE'}").fetchone()[0]).lower()
        except sqlite3.OperationalError:  # another connection holds the file right now, or the disk cannot do it
            logging.getLogger(__name__).info("%s: the journal mode was left as it is", self.path)
            return "unchanged"

    @staticmethod
    def _backup_is_good(target: str, version: int) -> bool:
        """A copy made by an earlier bdnex could have been cut short (a full disk): it must open, and say the schema it was made for."""
        try:
            copy = sqlite3.connect(f"file:{quote(os.path.abspath(target))}?mode=ro", uri=True)
            try:
                return copy.execute("PRAGMA user_version").fetchone()[0] == version and copy.execute("PRAGMA quick_check").fetchone()[0] == "ok"
            finally:
                copy.close()
        except (sqlite3.Error, OSError):
            return False

    # ------------------------------------------------------------------ paths
    def _load_roots(self) -> None:
        self.roots: dict[str, str] = {row["alias"]: row["path"] for row in self.conn.execute("SELECT alias, path FROM roots")}

    def _store(self, path) -> str:
        """The form of ``path`` kept in the database: relative to the collection when under it, ``@alias/…`` when
        under a registered source, absolute otherwise."""
        absolute = os.path.abspath(os.path.expanduser(str(path)))
        if self.root and absolute.startswith(self.root + os.sep):
            return self._relative_form(absolute[len(self.root) + 1:])
        for alias, folder in sorted(self.roots.items(), key=lambda item: -len(item[1])):
            if absolute.startswith(folder + os.sep):
                return f"@{alias}/{absolute[len(folder) + 1:]}"
        return absolute

    @staticmethod
    def _relative_form(relative: str) -> str:
        """A path below the collection as it is stored: a name that starts with `@` (the mark of a source) is written `./@...`."""
        return "./" + relative if relative.startswith("@") else relative

    def _resolve(self, stored: str) -> str:
        """The absolute path of a stored one."""
        if os.path.isabs(stored):
            return stored
        if stored.startswith("@"):
            alias, _, relative = stored[1:].partition("/")
            if alias not in self.roots:
                raise LibraryRootError(f"a file is stored under the source {alias!r}, which is not registered "
                                       "(`import.sources` in the configuration)")
            return os.path.join(self.roots[alias], relative)
        if stored.startswith("./"):
            stored = stored[2:]
        if not self.root:
            raise LibraryRootError(
                "this library stores paths relative to your comics folder, but `collection_path` is not set "
                "in the configuration (`bdnex config --edit`)")
        return os.path.join(self.root, stored)

    # ------------------------------------------------------------- sources (roots)
    def add_root(self, alias: str, path) -> bool:
        """Register a source folder under ``alias``; paths already stored under it become ``@alias/…``.
        Returns ``False`` when the alias is registered for another folder (nothing changes: `bdnex relocate`)."""
        folder = os.path.abspath(os.path.expanduser(str(path))).rstrip("/")
        known = self.roots.get(alias)
        if known is not None:
            return known == folder
        if folder in self.roots.values():  # registered under another name (the folder was renamed): the same source
            return True
        with self.conn:
            self.conn.execute("INSERT INTO roots(alias, path) VALUES (?, ?)", (alias, folder))
            prefix = folder + os.sep
            for table, column in (("files", "path"), ("import_log", "path"), ("trash", "path"),
                                  ("staged_files", "origin"), ("origins", "origin")):
                for row in self.conn.execute(f"SELECT rowid AS rid, {column} AS value FROM {table} "
                                             f"WHERE substr({column}, 1, ?) = ?", (len(prefix), prefix)).fetchall():
                    try:
                        self.conn.execute(f"UPDATE {table} SET {column} = ? WHERE rowid = ?",
                                          (f"@{alias}/{row['value'][len(prefix):]}", row["rid"]))
                    except sqlite3.IntegrityError:
                        logger.warning(f"{row['value']} is registered twice; left as it was")
        self._load_roots()
        return True

    def sync_sources(self, sources: list[tuple[str, str]]) -> list[str]:
        """Register the configured sources ``[(alias, path)]``. Returns a warning per source whose alias is already
        registered for another folder (it was moved: `bdnex relocate OLD NEW`)."""
        problems = []
        for alias, path in sources:
            if not self.add_root(alias, path):
                problems.append(f"the source {alias!r} is registered at {self.roots[alias]} but your configuration says "
                                f"{os.path.abspath(os.path.expanduser(path))}: if the folder moved, run "
                                f"`bdnex relocate {self.roots[alias]} {path}`")
        return problems

    def root_of(self, path) -> Optional[str]:
        """The alias of the registered source a path is under (``None``: not under one)."""
        absolute = os.path.abspath(os.path.expanduser(str(path)))
        for alias, folder in sorted(self.roots.items(), key=lambda item: -len(item[1])):
            if absolute == folder or absolute.startswith(folder + os.sep):
                return alias
        return None

    # ------------------------------------------------------------ origins (copies)
    def record_origin(self, path, origin, size: int, mtime: float) -> None:
        """``path`` is a copy of ``origin`` (a file as it was then: size and date)."""
        row = self.get_file(path)
        if row is None:
            raise KeyError(f"{path} is not in the library")
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO origins(file_id, origin, size, mtime) VALUES (?, ?, ?, ?)",
                              (row["id"], self._store(origin), size, mtime))

    def get_origin(self, origin) -> Optional[dict[str, Any]]:
        """What was copied from this source path: ``{"path": where the copy is now, "size", "mtime", "copied"}``."""
        row = self.conn.execute(
            "SELECT f.path AS path, o.size, o.mtime, o.copied FROM origins o JOIN files f ON f.id = o.file_id "
            "WHERE o.origin = ?", (self._store(origin),)).fetchone()
        if row is None:
            return None
        found = dict(row)
        found["path"] = self._resolve(found["path"])
        return found

    def _file_row(self, row) -> dict[str, Any]:
        record = dict(row)
        if "path" in record and record["path"] is not None:
            record["path"] = self._resolve(record["path"])
        if isinstance(record.get("embedded"), str):
            record["embedded"] = json.loads(record["embedded"])
        return record

    def _adopt_root(self) -> None:
        """Store the paths under the root relative to it; refuse relative ones without a root."""
        if not self.root:
            if self.conn.execute("SELECT 1 FROM files WHERE path NOT LIKE '/%' AND path NOT LIKE '@%' LIMIT 1").fetchone():
                self.conn.close()
                raise LibraryRootError(
                    "this library stores paths relative to your comics folder, but `collection_path` is not set "
                    "in the configuration (`bdnex config --edit`)")
            return
        prefix = self.root + os.sep
        converted = 0
        with self.conn:
            for table in ("files", "import_log"):
                rows = self.conn.execute(
                    f"SELECT rowid AS rid, path FROM {table} WHERE substr(path, 1, ?) = ?", (len(prefix), prefix)).fetchall()
                for row in rows:
                    try:
                        self.conn.execute(f"UPDATE {table} SET path = ? WHERE rowid = ?",
                                          (self._relative_form(row["path"][len(prefix):]), row["rid"]))
                        converted += 1
                    except sqlite3.IntegrityError:  # the relative form is registered already: leave it
                        logger.warning(f"{row['path']} is registered twice; left as it was")
        if converted:
            logger.info(f"Stored {converted} path(s) relative to {self.root}")

    @property
    def schema_version(self) -> int:
        return self.conn.execute("PRAGMA user_version").fetchone()[0]

    def close(self):
        self.conn.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # --------------------------------------------------------------- helpers
    def _get_or_create(self, table: str, name: str) -> int:
        row = self.conn.execute(f"SELECT id FROM {table} WHERE name = ?", (name,)).fetchone()
        if row:
            return row["id"]
        if table == "people":  # a spelling that was merged into another person, or renamed, is that person
            alias = self.conn.execute("SELECT person_id FROM person_aliases WHERE alias = ?", (name,)).fetchone()
            if alias:
                return alias["person_id"]
        return self.conn.execute(f"INSERT INTO {table}(name) VALUES (?)", (name,)).lastrowid

    def _people_ids(self, name: str) -> list[int]:
        """The people a credited name stands for: the person of that name, the one it was merged into (``person_aliases``), the several it was split into
        (``person_splits``), or a new person."""
        row = self.conn.execute("SELECT id FROM people WHERE name = ?", (name,)).fetchone()
        if row:
            return [row["id"]]
        split = [r["person_id"] for r in self.conn.execute("SELECT person_id FROM person_splits WHERE alias = ? ORDER BY person_id", (name,))]
        return split or [self._get_or_create("people", name)]

    # ------------------------------------------------------ what needs pushing
    def mark_written(self, file_ids: list[int]) -> None:
        """These files' tags are now what the library says (`write`, `move`, an import: ``files.written_at``)."""
        self._mark("written_at", file_ids)

    def mark_komga(self, file_ids: list[int]) -> None:
        """These files' books in Komga are now what the library says (`komga push`: ``files.komga_at``)."""
        self._mark("komga_at", file_ids)

    def _mark(self, column: str, file_ids: list[int]) -> None:
        ids = sorted({int(i) for i in file_ids if i is not None})
        with self.conn:
            for start in range(0, len(ids), 500):
                chunk = ids[start:start + 500]
                self.conn.execute(f"UPDATE files SET {column} = strftime('%Y-%m-%d %H:%M:%f', 'now') WHERE id IN ({','.join('?' * len(chunk))})", chunk)

    # ---------------------------------------------------------------- people
    def merge_people(self, keep_id: int, other_ids: list[int]) -> dict[str, int]:
        """Make the people ``other_ids`` the person ``keep_id``: their credits (in every album and role) become his, the name of each is remembered
        as another spelling of him (a later import of that spelling credits him), and they are removed. ``{"merged": people, "credits": rows moved}``."""
        others = sorted({int(i) for i in other_ids} - {int(keep_id)})
        keep = self.conn.execute("SELECT id, name FROM people WHERE id = ?", (keep_id,)).fetchone()
        if keep is None:
            raise LookupError(f"no person {keep_id}")
        moved = 0
        with self.conn:
            for other_id in others:
                other = self.conn.execute("SELECT id, name FROM people WHERE id = ?", (other_id,)).fetchone()
                if other is None:
                    raise LookupError(f"no person {other_id}")
                moved += self.conn.execute("UPDATE OR IGNORE album_credits SET person_id = ? WHERE person_id = ?", (keep["id"], other_id)).rowcount
                self.conn.execute("DELETE FROM album_credits WHERE person_id = ?", (other_id,))  # (the credits he already had: the same album and role twice)
                self.conn.execute("UPDATE OR REPLACE person_aliases SET person_id = ? WHERE person_id = ?", (keep["id"], other_id))
                self.conn.execute("UPDATE OR IGNORE person_splits SET person_id = ? WHERE person_id = ?", (keep["id"], other_id))
                self.conn.execute("DELETE FROM person_splits WHERE person_id = ?", (other_id,))
                self.conn.execute("INSERT OR REPLACE INTO person_aliases(alias, person_id) VALUES (?, ?)", (other["name"], keep["id"]))
                self.conn.execute("UPDATE people SET bedetheque_id = (SELECT bedetheque_id FROM people WHERE id = ?) WHERE id = ? AND bedetheque_id IS NULL",
                                  (other_id, keep["id"]))  # (the merged person's id, when the kept one had none)
                self.conn.execute("DELETE FROM people WHERE id = ?", (other_id,))
            self.conn.execute("DELETE FROM person_aliases WHERE alias = ?", (keep["name"],))  # (his own name needs no alias)
        return {"merged": len(others), "credits": moved}

    def split_person(self, person_id: int, names: list[str]) -> dict[str, Any]:
        """Make one person, who is really several, those people: every credit of his (each album and role) goes to each of ``names`` (a name that is
        already someone's is that person, else a new one), he is removed, and his name is remembered as standing for all of them, so a later import
        or edit that finds it credits them all. ``{"people": [{"id", "name"}], "credits": albums-and-roles that were his}``."""
        wanted: list[str] = []
        for name in names:
            name = " ".join(str(name).split())
            if name and name.casefold() not in {w.casefold() for w in wanted}:
                wanted.append(name)
        if len(wanted) < 2:
            raise ValueError("a split needs at least two different names")
        person = self.conn.execute("SELECT id, name FROM people WHERE id = ?", (person_id,)).fetchone()
        if person is None:
            raise LookupError(f"no person {person_id}")
        with self.conn:
            ids = []
            for name in wanted:
                row = self.conn.execute("SELECT id FROM people WHERE name = ?", (name,)).fetchone()
                found = row["id"] if row else self._get_or_create("people", name)
                if found == person_id:
                    raise ValueError(f"“{name}” is the person being split: give the names they really are")
                ids.append(found)
            credits = self.conn.execute("SELECT album_id, role FROM album_credits WHERE person_id = ?", (person_id,)).fetchall()
            for credit in credits:
                for new_id in ids:
                    self.conn.execute("INSERT OR IGNORE INTO album_credits(album_id, person_id, role) VALUES (?, ?, ?)", (credit["album_id"], new_id, credit["role"]))
            self.conn.execute("DELETE FROM album_credits WHERE person_id = ?", (person_id,))
            old_names = ([r["alias"] for r in self.conn.execute("SELECT alias FROM person_aliases WHERE person_id = ?", (person_id,))]
                          + [r["alias"] for r in self.conn.execute("SELECT alias FROM person_splits WHERE person_id = ?", (person_id,))] + [person["name"]])
            self.conn.execute("DELETE FROM person_aliases WHERE person_id = ?", (person_id,))  # (the spellings that were his now stand for all of them)
            for old in old_names:
                for new_id in ids:
                    self.conn.execute("INSERT OR IGNORE INTO person_splits(alias, person_id) VALUES (?, ?)", (old, new_id))
            self.conn.execute("DELETE FROM person_splits WHERE person_id = ?", (person_id,))
            self.conn.execute("DELETE FROM people WHERE id = ?", (person_id,))
        return {"people": [{"id": i, "name": n} for i, n in zip(ids, wanted)], "credits": len(credits)}

    def looks_joined(self, name: str) -> list[str]:
        """The names a typed name probably is, when it is two people written with a comma: ``Moebius, Giraud`` is not anyone's (and not a spelling that
        was merged or split) but each of its parts is, so ``["Moebius", "Giraud"]``; ``[]`` for a name that is someone's, or whose parts are not all people
        (``Roca, Paco`` is one: ``Roca`` and ``Paco`` are not both there)."""
        name = " ".join(str(name).split())
        if "," not in name or self.conn.execute("SELECT 1 FROM people WHERE name = ? UNION SELECT 1 FROM person_aliases WHERE alias = ? UNION SELECT 1 FROM person_splits WHERE alias = ?",
                                                 (name, name, name)).fetchone():
            return []
        parts = [part.strip() for part in name.split(",")]
        if len(parts) < 2 or not all(parts):
            return []
        known = [self.conn.execute("SELECT name FROM people WHERE name = ? UNION SELECT p.name FROM person_aliases a JOIN people p ON p.id = a.person_id WHERE a.alias = ?", (part, part)).fetchone()
                 for part in parts]
        return [row["name"] for row in known] if all(known) else []

    def rename_person(self, person_id: int, name: str) -> dict[str, Any]:
        """Give the person another name. The old name is remembered as another spelling. When the new name already belongs to someone else, the two
        become one person (under that name): ``{"id": who he is now, "name": his name, "merged": bool}``."""
        name = " ".join(str(name).split())
        if not name:
            raise ValueError("a name cannot be empty")
        person = self.conn.execute("SELECT id, name FROM people WHERE id = ?", (person_id,)).fetchone()
        if person is None:
            raise LookupError(f"no person {person_id}")
        if person["name"] == name:
            return {"id": person["id"], "name": name, "merged": False}
        same = self.conn.execute("SELECT id FROM people WHERE name = ? AND id != ?", (name, person_id)).fetchone()
        if same:
            self.merge_people(same["id"], [person_id])
            return {"id": same["id"], "name": name, "merged": True}
        with self.conn:
            self.conn.execute("UPDATE people SET name = ? WHERE id = ?", (name, person_id))
            self.conn.execute("DELETE FROM person_aliases WHERE alias = ?", (name,))
            self.conn.execute("INSERT OR REPLACE INTO person_aliases(alias, person_id) VALUES (?, ?)", (person["name"], person_id))
        return {"id": person_id, "name": name, "merged": False}

    # ---------------------------------------------------------------- series
    def add_series(self, info: SeriesInfo) -> int:
        """Insert or update a series. What it already holds in ``extra`` and the new values are merged, and
        a summary or address is not erased by a record that lacks one."""
        with self.conn:
            row = self.conn.execute("SELECT extra, summary, url FROM series WHERE source = ? AND source_id = ?",
                                    (info.source, info.source_id)).fetchone()
            extra = {**json.loads(row["extra"]), **info.extra} if row else dict(info.extra)
            if row and info.extra.get("albums") is not None:
                self._date_new_albums(json.loads(row["extra"]).get("albums"), extra["albums"])
            if extra.get("renamed"):  # renamed by hand: the site's name does not come back with the next album of the series
                info = dataclasses.replace(info, name=extra["renamed"])
            self.conn.execute(
                """INSERT INTO series(source, source_id, name, summary, url, extra)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(source, source_id) DO UPDATE SET
                     name = excluded.name, extra = excluded.extra,
                     summary = COALESCE(excluded.summary, series.summary),
                     url = COALESCE(excluded.url, series.url)""",
                (info.source, info.source_id, info.name, info.summary, info.url,
                 json.dumps(extra, ensure_ascii=False, default=str, sort_keys=True)))
        return self.conn.execute("SELECT id FROM series WHERE source = ? AND source_id = ?",
                                 (info.source, info.source_id)).fetchone()["id"]

    @staticmethod
    def _date_new_albums(before: Optional[list], now: list) -> None:
        """Put today's date (``seen``) on the albums a series page lists now and did not before, and keep the date of the others:
        `bdnex missing --new` is what was added since. The first list read has no dates: nothing in it is new."""
        if not before or not all(isinstance(a, dict) and "source_id" in a for a in [*before, *now]):
            return
        known = {str(a["source_id"]): a.get("seen") for a in before}
        today = datetime.date.today().isoformat()
        for album in now:
            key = str(album["source_id"])
            if key in known:
                if known[key]:
                    album["seen"] = known[key]
            else:
                album["seen"] = today

    def set_series_complete(self, series_id: int, complete: bool) -> bool:
        """Say a series is complete (or not). Returns False when there is no such series."""
        with self.conn:
            return self.conn.execute("UPDATE series SET complete = ? WHERE id = ?", (int(complete), series_id)).rowcount > 0

    def series_overview(self, terms: Iterable[str] = (), without: Iterable[str] = ()) -> list[dict[str, Any]]:
        """Every series with what you have of it and, when its page was read, what is missing.

        Rows have ``id``, ``name``, ``url``, ``owned`` (albums with a file), ``known`` (albums the source
        lists, ``None`` when no series page was read), ``missing`` (those you have no file for) and ``extra``
        (what else the series page said).
        ``terms`` must all appear in the name (case and accents ignored). ``without`` (``integrale``, ``hs``, ``other``)
        leaves those specials out of ``owned``, ``known`` and ``missing``.
        """
        wanted = [fold(t) for t in terms]
        without = set(without)
        rows = []
        for series in self.conn.execute("SELECT * FROM series ORDER BY name"):
            if not all(t in fold(series["name"]) for t in wanted):
                continue
            row = self._series_row(series, without)
            if row is not None:
                rows.append(row)
        return rows

    def series_by_site_id(self, source_ids: Iterable[str], source: str = "bedetheque") -> dict[str, dict[str, Any]]:
        """``{site id: the series' row of :meth:`series_overview`}`` for these series of the library (the ones you have something of; the others are
        not in the answer). The same numbers as the Series page: an author's page names series by their id on the site."""
        ids = [str(i) for i in source_ids]
        found = {}
        for series in self.conn.execute(f"SELECT * FROM series WHERE source = ? AND source_id IN ({','.join('?' * len(ids))})", (source, *ids)) if ids else ():
            row = self._series_row(series, set())
            if row is not None:
                found[str(series["source_id"])] = row
        return found

    def _series_row(self, series, without: set) -> Optional[dict[str, Any]]:
        """One row of :meth:`series_overview` (``None``: a series nothing is linked to)."""
        mine = self.conn.execute(
            """SELECT DISTINCT a.source_id, a.volume, a.alternate_number FROM albums a JOIN files f ON f.album_id = a.id
               WHERE a.series_id = ?""", (series["id"],)).fetchall()
        owned = {r["source_id"] for r in mine}
        if not owned and not self.conn.execute(f"SELECT 1 FROM albums WHERE series_id = ? AND id NOT IN ({self.WISHED})", (series["id"],)).fetchone():
            return None  # a series nothing is linked to (an album you only want does not make it yours)
        extra = json.loads(series["extra"])  # once: a series page can list hundreds of albums
        known = extra.get("albums")
        if without:
            left_out = {r["source_id"] for r in mine if special_kinds(r["volume"], r["alternate_number"]) & without}
            if known is not None:
                left_out |= {str(a["source_id"]) for a in known if special_kinds(a.get("volume"), a.get("title")) & without}
                known = [a for a in known if str(a["source_id"]) not in left_out]
            owned -= left_out
        missing = None if known is None else [a for a in known if str(a["source_id"]) not in owned]
        if series["complete"]:  # you said so: nothing is missing, whatever the site lists
            missing = []
        return {"id": series["id"], "name": series["name"], "url": series["url"], "owned": len(owned), "complete": bool(series["complete"]),
                "known": None if known is None else len(known), "missing": missing,
                "extra": {k: v for k, v in extra.items() if k != "albums"}}

    # ---------------------------------------------------------------- albums
    def add_album(self, info: AlbumInfo) -> int:
        """Insert or update an album (identified by source + source_id).

        Values the user changed with :meth:`edit_album` are kept on top of what the source says.
        """
        existing = self.find_album(info.source, info.source_id)
        edits = self._edits_of(existing) if existing is not None else {}
        if edits:
            info = self._apply_edits(info, edits)
        url = info.url
        if existing is not None and url and not self._ends_with_id(url, info.source_id):
            kept = self.conn.execute("SELECT url FROM albums WHERE id = ?", (existing,)).fetchone()["url"]
            if kept and self._ends_with_id(kept, info.source_id):
                url = kept  # the page came through ANOTHER EDITION's address: the album keeps its own
        with self.conn:
            series_id = self.add_series(info.series) if info.series else None
            publisher_id = self._get_or_create("publishers", info.publisher) if info.publisher else None
            self.conn.execute(
                """INSERT INTO albums(kind, series_id, title, volume, alternate_number,
                       publisher_id, isbn, year, month, day, pages, language, format, subseries, collection, cycle, category,
                       summary, rating, cover_url, url, source, source_id, extra)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(source, source_id) DO UPDATE SET
                       kind = excluded.kind, series_id = excluded.series_id,
                       title = excluded.title, volume = excluded.volume,
                       alternate_number = excluded.alternate_number,
                       publisher_id = excluded.publisher_id, isbn = excluded.isbn,
                       year = excluded.year, month = excluded.month, day = excluded.day,
                       pages = excluded.pages, language = excluded.language,
                       format = excluded.format, subseries = excluded.subseries,
                       collection = excluded.collection, cycle = excluded.cycle, category = excluded.category, summary = excluded.summary,
                       rating = excluded.rating, cover_url = excluded.cover_url,
                       url = excluded.url, extra = excluded.extra""",
                (info.kind, series_id, info.title, info.volume, info.alternate_number,
                 publisher_id, info.isbn, info.year, info.month, info.day, info.pages,
                 info.language, info.format, info.subseries, info.collection, info.cycle, info.category, info.summary, info.rating, info.cover_url,
                 url, info.source, info.source_id,
                 json.dumps(info.extra, ensure_ascii=False, default=str, sort_keys=True)))
            album_id = self.conn.execute(
                "SELECT id FROM albums WHERE source = ? AND source_id = ?",
                (info.source, info.source_id)).fetchone()["id"]

            # credits and genres are replaced wholesale: the source is authoritative. Only when they differ: a page read again that says the same
            # must not look like a change (the tags and Komga would be thought out of date: `albums.changed_at`, schema v23)
            credits = {(person_id, role) for role, names in info.credits.items() for name in names for person_id in self._people_ids(name)}
            had = {(r["person_id"], r["role"]) for r in self.conn.execute("SELECT person_id, role FROM album_credits WHERE album_id = ?", (album_id,))}
            if credits != had:
                self.conn.execute("DELETE FROM album_credits WHERE album_id = ?", (album_id,))
                for person_id, role in sorted(credits):
                    self.conn.execute("INSERT OR IGNORE INTO album_credits(album_id, person_id, role) VALUES (?, ?, ?)", (album_id, person_id, role))
            self.note_author_ids({name: site_id for name, site_id in (info.extra.get("auteur_ids") or {}).items() if isinstance(site_id, int)})
            genres = {self._get_or_create("genres", genre) for genre in info.genres}
            had_genres = {r["genre_id"] for r in self.conn.execute("SELECT genre_id FROM album_genres WHERE album_id = ?", (album_id,))}
            if genres != had_genres:
                self.conn.execute("DELETE FROM album_genres WHERE album_id = ?", (album_id,))
                for genre_id in sorted(genres):
                    self.conn.execute("INSERT OR IGNORE INTO album_genres(album_id, genre_id) VALUES (?, ?)", (album_id, genre_id))
        self._absorb_alias_stub(info, album_id)
        return album_id

    @staticmethod
    def _ends_with_id(url: str, source_id) -> bool:
        return bool(re.search(rf"-{re.escape(str(source_id))}\.html$", url or ""))

    def _absorb_alias_stub(self, info: AlbumInfo, album_id: int) -> None:
        """A page read at the address of ANOTHER EDITION says which album it is (``info.source_id``); an album known only from that address
        (a stub made when the file was linked from the list) is the same album under another name. Its files go to the real one and the stub
        goes, so that the file is not left on an empty record while the data sits on the other."""
        match = re.search(r"-(\d+)\.html$", info.url or "") if info.source == "bedetheque" else None
        if match is None or match.group(1) == str(info.source_id):
            return
        stub = self.find_album(info.source, match.group(1))
        if stub is None or stub == album_id or not (self.get_album(stub) or {}).get("extra", {}).get("partial"):
            return
        self.merge_into(stub, album_id)

    def wrong_album_addresses(self) -> list[dict[str, Any]]:
        """The Bédéthèque albums whose stored address is not their own (it ends with another number: the page of another edition)."""
        rows = self.conn.execute("SELECT id, title, source_id, url FROM albums WHERE source = 'bedetheque' AND url IS NOT NULL").fetchall()
        return [dict(r) for r in rows if not self._ends_with_id(r["url"], r["source_id"])]

    def repair_album_addresses(self) -> tuple[int, int]:
        """Give those albums their own address back (from a page of theirs the library has kept), and fold the stub made from the other
        address into them. Returns ``(addresses restored, stubs merged)``."""
        restored = merged = 0
        for row in self.wrong_album_addresses():
            own = self.conn.execute("SELECT url FROM source_cache WHERE source = 'bedetheque' AND kind = 'album' AND url LIKE ? ORDER BY fetched DESC",
                                    (f"%-{row['source_id']}.html",)).fetchone()
            if own is not None:
                with self.conn:
                    self.conn.execute("UPDATE albums SET url = ? WHERE id = ?", (own["url"], row["id"]))
                restored += 1
            match = re.search(r"-(\d+)\.html$", row["url"])
            stub = self.find_album("bedetheque", match.group(1)) if match else None
            if stub is not None and stub != row["id"] and (self.get_album(stub) or {}).get("extra", {}).get("partial"):
                self.merge_into(stub, row["id"])
                merged += 1
        return restored, merged

    def merge_into(self, stub_id: int, album_id: int) -> None:
        """Move every file of ``stub_id`` to ``album_id`` (a spare version when that album already has a main file), keep what points at the
        stub (a decision stored as ``other:<id>``, a parent), and remove the stub when it holds nothing of yours."""
        stub_series = self.series_id_of(stub_id)
        with self.conn:
            has_main = self.conn.execute("SELECT 1 FROM files WHERE album_id = ? AND spare = 0", (album_id,)).fetchone() is not None
            self.conn.execute("UPDATE files SET album_id = ?, review = NULL, edition = NULL, spare = CASE WHEN ? THEN 1 ELSE spare END WHERE album_id = ?",
                              (album_id, has_main, stub_id))
            self.conn.execute("UPDATE file_attrs SET value = ? WHERE key = 'checked' AND value = ?", (f"other:{album_id}", f"other:{stub_id}"))
            self.conn.execute("UPDATE albums SET parent_id = ? WHERE parent_id = ?", (album_id, stub_id))
        self.settle_spare(album_id)  # (the stub's files may all have been spare ones: the album needs a main file)
        self.delete_album_if_unused(stub_id)
        self.delete_series_if_unused(stub_series)

    # ------------------------------------------------------------ hand edits
    EDIT_SCALARS = ("title", "volume", "alternate_number", "publisher", "isbn", "year", "month", "day",
                    "pages", "language", "format", "subseries", "collection", "cycle", "category", "summary")
    EDIT_FIELDS = EDIT_SCALARS + ("series", "credits", "genres")

    def _edits_of(self, album_id: int) -> dict[str, Any]:
        row = self.conn.execute("SELECT extra FROM albums WHERE id = ?", (album_id,)).fetchone()
        return json.loads(row["extra"]).get("edits", {}) if row else {}

    @staticmethod
    def _apply_edits(info: AlbumInfo, edits: dict[str, Any]) -> AlbumInfo:
        """``info`` with the user's edits laid over it (a new object; ``info`` is untouched)."""
        changes: dict[str, Any] = {key: edits[key] for key in Library.EDIT_SCALARS if key in edits}
        if edits.get("kind") == "oneshot":  # made a one-shot by hand: the site's series does not come back with a re-read
            changes["series"] = None
        elif edits.get("kind") == "series" and edits.get("assigned") and edits.get("series"):  # put in a series of its own by hand
            changes["series"] = SeriesInfo("manual", edits["assigned"], edits["series"])
        elif "series" in edits and info.series is not None:
            changes["series"] = dataclasses.replace(info.series, name=edits["series"])
        if "credits" in edits:
            credits = {**info.credits, **edits["credits"]}
            changes["credits"] = {role: names for role, names in credits.items() if names}
        if "genres" in edits:
            changes["genres"] = list(edits["genres"])
        changes["extra"] = {**info.extra, "edits": edits}
        return dataclasses.replace(info, **changes)

    def edit_album(self, album_id: int, changes: dict[str, Any]) -> None:
        """Change an album by hand; the change survives re-imports, ``--fetch --force`` and ``reparse``.

        ``changes`` may hold any of :attr:`EDIT_SCALARS` (``None`` clears a value), ``series`` (renames
        the series, so every album of it), ``credits`` (``{role: [names]}``: the listed roles are
        replaced, an empty list removes the role) and ``genres`` (the complete list).
        """
        album = self.get_album(album_id)
        if album is None:
            raise KeyError(f"no album {album_id}")
        unknown = set(changes) - set(self.EDIT_FIELDS)
        if unknown:
            raise ValueError(f"can not edit: {', '.join(sorted(unknown))}")
        if "series" in changes and album["kind"] != "series":
            raise ValueError("a one-shot has no series to rename")
        edits = dict(album["extra"].get("edits", {}))
        with self.conn:
            columns = {k: changes[k] for k in self.EDIT_SCALARS if k in changes and k != "publisher"}
            if columns:
                self.conn.execute("UPDATE albums SET " + ", ".join(f"{c} = ?" for c in columns) + " WHERE id = ?",
                                  [*columns.values(), album_id])
            if "publisher" in changes:
                name = changes["publisher"]
                self.conn.execute("UPDATE albums SET publisher_id = ? WHERE id = ?",
                                  (self._get_or_create("publishers", name) if name else None, album_id))
            for role, names in (changes.get("credits") or {}).items():
                self.conn.execute(
                    "DELETE FROM album_credits WHERE album_id = ? AND role = ?", (album_id, role))
                for name in names:
                    for person_id in self._people_ids(name):
                        self.conn.execute("INSERT OR IGNORE INTO album_credits(album_id, person_id, role) VALUES (?, ?, ?)", (album_id, person_id, role))
                edits.setdefault("credits", {})[role] = list(names)
            if "genres" in changes:
                self.conn.execute("DELETE FROM album_genres WHERE album_id = ?", (album_id,))
                for genre in changes["genres"]:
                    self.conn.execute("INSERT OR IGNORE INTO album_genres(album_id, genre_id) VALUES (?, ?)",
                                      (album_id, self._get_or_create("genres", genre)))
                edits["genres"] = list(changes["genres"])
            for key in self.EDIT_SCALARS:
                if key in changes:
                    edits[key] = changes[key]
            self._store_edits(album_id, edits)
            if "series" in changes:
                self._rename_series(album, changes["series"])

    def _store_edits(self, album_id: int, edits: dict[str, Any]) -> None:
        row = self.conn.execute("SELECT extra FROM albums WHERE id = ?", (album_id,)).fetchone()
        extra = json.loads(row["extra"])
        extra["edits"] = edits
        self.conn.execute("UPDATE albums SET extra = ? WHERE id = ?",
                          (json.dumps(extra, ensure_ascii=False, default=str, sort_keys=True), album_id))

    def _rename_series(self, album: dict[str, Any], name: str) -> None:
        series_id = self.conn.execute("SELECT series_id FROM albums WHERE id = ?", (album["id"],)).fetchone()[0]
        row = self.conn.execute("SELECT extra FROM series WHERE id = ?", (series_id,)).fetchone()
        extra = {**json.loads(row["extra"]), "renamed": name}  # remembered on the series itself: see add_series
        self.conn.execute("UPDATE series SET name = ?, extra = ? WHERE id = ?", (name, json.dumps(extra, ensure_ascii=False), series_id))
        for row in self.conn.execute("SELECT id FROM albums WHERE series_id = ?", (series_id,)).fetchall():
            self._store_edits(row["id"], {**self._edits_of(row["id"]), "series": name})

    def assign_series(self, album_id: int, name: str) -> None:
        """Put an album in the series called ``name`` (a one-shot becomes a series album; an album of another series moves). The series is
        one of your own, shared by every album given the same name, and the change survives a re-import like any hand edit. Only this
        album moves: the others of its old series stay (``edit --set series=`` is what renames a whole series)."""
        from bdnex.library.manual import MANUAL, series_key

        name = (name or "").strip()
        if not name:
            raise ValueError("a series needs its name")
        album = self.get_album(album_id)
        if album is None:
            raise KeyError(f"no album {album_id}")
        found = self.conn.execute("SELECT source_id, name FROM series WHERE source = ? AND name = ? COLLATE NOCASE",
                                  (MANUAL, name)).fetchone()
        key, name = (found["source_id"], found["name"]) if found else (series_key(name), name)  # the series keeps the name it was given first
        before = self.series_id_of(album_id)
        series_id = self.add_series(SeriesInfo(MANUAL, key, name))
        with self.conn:
            self.conn.execute("UPDATE albums SET kind = 'series', series_id = ? WHERE id = ?", (series_id, album_id))
            edits = {**self._edits_of(album_id), "kind": "series", "series": name, "assigned": key}
            self._store_edits(album_id, edits)
        if before != series_id:
            self.delete_series_if_unused(before)

    def make_oneshot(self, album_id: int) -> None:
        """Make an album a one-shot (it leaves its series); kept across re-imports."""
        if self.get_album(album_id) is None:
            raise KeyError(f"no album {album_id}")
        before = self.series_id_of(album_id)
        with self.conn:
            self.conn.execute("UPDATE albums SET kind = 'oneshot', series_id = NULL WHERE id = ?", (album_id,))
            edits = {k: v for k, v in self._edits_of(album_id).items() if k not in ("series", "assigned")}
            self._store_edits(album_id, {**edits, "kind": "oneshot"})
        self.delete_series_if_unused(before)

    RELATIONS = ("version", "child")

    def set_relation(self, album_id: int, parent_id: Optional[int], relation: Optional[str] = None) -> None:
        """Say that an album is another ``version`` of ``parent_id`` (a black and white scan, an older edition) or its ``child``;
        ``parent_id=None`` removes the link. An album is never its own parent, and the links never make a loop."""
        if parent_id is None:
            relation = None
        elif relation not in self.RELATIONS:
            raise ValueError(f"a relation is one of: {', '.join(self.RELATIONS)}")
        if parent_id is not None:
            if parent_id == album_id:
                raise ValueError("an album can not be its own parent")
            if self.get_album(parent_id) is None:
                raise KeyError(f"no album {parent_id}")
            seen, up = {album_id}, parent_id
            while up is not None:  # walk up from the new parent: meeting the album again would close a loop
                if up in seen:
                    raise ValueError("that link would make a loop")
                seen.add(up)
                row = self.conn.execute("SELECT parent_id FROM albums WHERE id = ?", (up,)).fetchone()
                up = row["parent_id"] if row else None
        with self.conn:
            self.conn.execute("UPDATE albums SET parent_id = ?, relation = ? WHERE id = ?", (parent_id, relation, album_id))

    def related_albums(self, album_id: int) -> dict[str, Any]:
        """The album's ``parent`` (``{id, title, relation}``, or ``None``) and its ``children`` (the same, a list)."""
        album = self.conn.execute("SELECT parent_id, relation FROM albums WHERE id = ?", (album_id,)).fetchone()
        parent = None
        if album is not None and album["parent_id"] is not None:
            row = self.conn.execute("SELECT id, title FROM albums WHERE id = ?", (album["parent_id"],)).fetchone()
            parent = {"id": row["id"], "title": row["title"], "relation": album["relation"]} if row else None
        children = [{"id": r["id"], "title": r["title"], "relation": r["relation"]} for r in self.conn.execute(
            "SELECT id, title, relation FROM albums WHERE parent_id = ? ORDER BY id", (album_id,))]
        return {"parent": parent, "children": children}

    def series_albums(self, album_id: int) -> list[int]:
        """Ids of all the albums in the same series as ``album_id`` (just itself for a one-shot)."""
        rows = self.conn.execute(
            "SELECT id FROM albums WHERE series_id = (SELECT series_id FROM albums WHERE id = ?) "
            "AND series_id IS NOT NULL", (album_id,)).fetchall()
        return [r["id"] for r in rows] or [album_id]

    EDITABLE_ALBUM_COLUMNS = frozenset({"title", "year", "month", "day", "volume", "language", "isbn",
                                        "pages", "summary"})

    def set_album_fields(self, album_id: int, **columns: Any) -> None:
        """Update simple album columns (and ``publisher`` by name), e.g. a value typed at a prompt."""
        publisher = columns.pop("publisher", None)
        unknown = set(columns) - self.EDITABLE_ALBUM_COLUMNS
        if unknown:
            raise ValueError(f"can not edit: {', '.join(sorted(unknown))}")
        with self.conn:
            if columns:
                assignments = ", ".join(f"{c} = ?" for c in columns)
                self.conn.execute(f"UPDATE albums SET {assignments} WHERE id = ?", [*columns.values(), album_id])
            if publisher:
                self.conn.execute("UPDATE albums SET publisher_id = ? WHERE id = ?",
                                  (self._get_or_create("publishers", publisher), album_id))

    def add_credit(self, album_id: int, role: str, name: str) -> None:
        with self.conn:
            for person_id in self._people_ids(name):
                self.conn.execute("INSERT OR IGNORE INTO album_credits(album_id, person_id, role) VALUES (?, ?, ?)", (album_id, person_id, role))

    def prune_orphan_series(self) -> int:
        """Delete series no album refers to (e.g. slug-based placeholders replaced by real ones)."""
        with self.conn:
            return self.conn.execute(
                "DELETE FROM series WHERE id NOT IN (SELECT series_id FROM albums WHERE series_id IS NOT NULL)"
            ).rowcount

    def series_id_of(self, album_id: Optional[int]) -> Optional[int]:
        """The series row an album belongs to (``None``: a one-shot, or no such album)."""
        if album_id is None:
            return None
        row = self.conn.execute("SELECT series_id FROM albums WHERE id = ?", (album_id,)).fetchone()
        return row["series_id"] if row else None

    def delete_series_if_unused(self, series_id: Optional[int]) -> bool:
        """Delete one series no album refers to (an indexed lookup: :meth:`prune_orphan_series` scans every album). Returns whether it went."""
        if series_id is None:
            return False
        with self.conn:
            return self.conn.execute("DELETE FROM series WHERE id = ? AND NOT EXISTS (SELECT 1 FROM albums WHERE series_id = ?)",
                                     (series_id, series_id)).rowcount > 0

    def series_of_album(self, album_id: int) -> Optional[tuple[str, str]]:
        """``(the series' identity at its source, its name)`` for an album of a series; ``None`` for a one-shot."""
        row = self.conn.execute("SELECT s.source_id, s.name FROM albums a JOIN series s ON s.id = a.series_id WHERE a.id = ?",
                                (album_id,)).fetchone()
        return (row["source_id"], row["name"]) if row else None

    def series_record(self, album_id: int) -> Optional[dict[str, Any]]:
        """The series of an album as stored: ``name``, ``summary``, ``url`` and ``extra`` (its page's details, with
        ``albums``: every album the source lists). ``None`` for a one-shot."""
        row = self.conn.execute("SELECT s.* FROM albums a JOIN series s ON s.id = a.series_id WHERE a.id = ?",
                                (album_id,)).fetchone()
        if row is None:
            return None
        record = dict(row)
        record["extra"] = json.loads(record["extra"])
        return record

    def files_for_album(self, album_id: int) -> list[dict[str, Any]]:
        return sorted((self._file_row(r) for r in self.conn.execute(
            "SELECT * FROM files WHERE album_id = ?", (album_id,))), key=lambda r: r["path"])

    def files_matching_album(self, source: str, source_id: str, keys: dict[str, Any],
                             exclude_path: str) -> list[dict[str, Any]]:
        """Files linked to the same album (``source``/``source_id``) or to an album with the same
        ``keys`` values (``series``, ``volume``, ``title``; accents and case ignored)."""
        clauses, params = [], []
        if "series" in keys:
            clauses.append("fold(s.name) = ?")
            params.append(fold(keys["series"]))
        if "volume" in keys:
            clauses.append("a.volume = ?")
            params.append(keys["volume"])
        if "title" in keys:
            clauses.append("fold(a.title) = ?")
            params.append(fold(keys["title"]))
        same_keys = f"({' AND '.join(clauses)})" if clauses else "0"
        sql = ("SELECT f.* FROM files f JOIN albums a ON a.id = f.album_id "
               "LEFT JOIN series s ON s.id = a.series_id "
               f"WHERE f.path != ? AND ((a.source = ? AND a.source_id = ?) OR {same_keys})")
        rows = self.conn.execute(sql, [self._store(exclude_path), source, source_id, *params])
        return sorted((self._file_row(r) for r in rows), key=lambda r: r["path"])

    def files_with_md5(self, md5: str) -> list[dict[str, Any]]:
        return sorted((self._file_row(r) for r in self.conn.execute("SELECT * FROM files WHERE md5 = ?", (md5,))),
                      key=lambda r: r["path"])

    # ------------------------------------------------------- merging a fresh parse
    STRUCTURE = ("volume", "alternate_number")  # what goes with the series of a miscellany that is no series (see `_merged_info`)
    SCALARS = ("title", "volume", "alternate_number", "publisher", "isbn", "year", "month", "day", "pages",
               "language", "format", "summary", "rating", "cover_url", "url")

    def _merged_info(self, old: dict[str, Any], info: AlbumInfo) -> AlbumInfo:
        """``info`` completed with what the library already holds: a fresh parse overrides the values it
        has, and never erases the ones it lacks (e.g. a credit typed at a prompt)."""
        series = info.series
        # An older parser numbered the albums of the `(AUT)`/`(DOC)` miscellanies (`Mœbius` was volume 1984 of `(AUT) Giraud`): a page that was
        # read says they are no series. Anything else keeps what the library has when the parse has none (never erase on a parser's say-so).
        undo = not info.extra.get("partial") and (old.get("series") or "").startswith(("(AUT)", "(DOC)")) and info.series is None
        if series is None and old["kind"] == "series" and not undo:
            row = self.conn.execute(
                "SELECT s.* FROM series s JOIN albums a ON a.series_id = s.id WHERE a.id = ?", (old["id"],)).fetchone()
            series = SeriesInfo(row["source"], row["source_id"], row["name"], row["summary"], row["url"]) if row else None
        kept = {LEGACY_ROLES.get(role, role): names for role, names in old["credits"].items()}  # an old role name
        credits = {**kept, **{role: names for role, names in info.credits.items() if names}}
        extra = {**old["extra"], **info.extra}
        if not info.extra.get("partial"):
            extra.pop("partial", None)  # a full parse replaces a sitemap-only record
        # a number and a special (`INT`, `HS`) never go together in a read page: an older parser's `-82` (a tome written with a minus) must go
        numbered = not info.extra.get("partial") and info.volume is not None and info.alternate_number is None
        values = {key: getattr(info, key) if getattr(info, key) not in (None, "") or ((undo or numbered) and key in self.STRUCTURE) else old.get(key)
                  for key in self.SCALARS}
        merged = AlbumInfo(source=info.source, source_id=info.source_id, series=series, credits=credits,
                           genres=info.genres or old["genres"], extra=extra,
                           publisher=values.pop("publisher"), **values)
        edits = old["extra"].get("edits")
        return self._apply_edits(merged, edits) if edits else merged

    def preview_merge(self, info: AlbumInfo) -> list[str]:
        """What :meth:`merge_album` would change, one short line each (empty when nothing)."""
        album_id = self.find_album(info.source, info.source_id)
        if album_id is None:
            return ["new album"]
        old = self.get_album(album_id)
        new = self._merged_info(old, info)
        changes = []
        for key in self.SCALARS + ("publisher",):
            if getattr(new, key) != old.get(key):
                changes.append(f"{key}: {old.get(key)!r} -> {getattr(new, key)!r}")
        if (new.series.name if new.series else None) != old["series"]:
            changes.append(f"series: {old['series']!r} -> {new.series.name if new.series else None!r}")
        for role in sorted(set(new.credits) | set(old["credits"])):
            if sorted(new.credits.get(role, [])) != sorted(old["credits"].get(role, [])):  # the order of a page is not a change
                changes.append(f"{role}: {', '.join(old['credits'].get(role, [])) or '-'} -> "
                               f"{', '.join(new.credits.get(role, [])) or '-'}")
        if sorted(new.genres) != sorted(old["genres"]):
            changes.append(f"genres: {', '.join(old['genres']) or '-'} -> {', '.join(new.genres) or '-'}")
        added = sorted(set(new.extra) - set(old["extra"]))
        changed = sorted(k for k in set(new.extra) & set(old["extra"]) if new.extra[k] != old["extra"][k])
        removed = sorted(set(old["extra"]) - set(new.extra))
        for label, keys in (("new details", added), ("updated details", changed), ("dropped details", removed)):
            if keys:
                changes.append(f"{label}: {', '.join(keys)}")
        return changes

    def merge_album(self, info: AlbumInfo) -> int:
        """Store a fresh parse of an existing album without erasing anything it does not mention."""
        album_id = self.find_album(info.source, info.source_id)
        if album_id is None:
            return self.add_album(info)
        return self.add_album(self._merged_info(self.get_album(album_id), info))

    def get_album(self, album_id: int) -> Optional[dict[str, Any]]:
        """Return an album as a flat dict with series, publisher, credits and genres."""
        row = self.conn.execute(
            """SELECT a.*, s.name AS series, p.name AS publisher
               FROM albums a
               LEFT JOIN series s ON s.id = a.series_id
               LEFT JOIN publishers p ON p.id = a.publisher_id
               WHERE a.id = ?""", (album_id,)).fetchone()
        if row is None:
            return None
        album = dict(row)
        album["extra"] = json.loads(album["extra"])
        album.pop("series_id"), album.pop("publisher_id")
        credits: dict[str, list[str]] = {}
        for r in self.conn.execute(
                """SELECT c.role, pe.name FROM album_credits c
                   JOIN people pe ON pe.id = c.person_id
                   WHERE c.album_id = ? ORDER BY c.role, pe.name""", (album_id,)):
            role = LEGACY_ROLES.get(r["role"], r["role"])  # an album not re-read since the role was renamed (`Encrage`)
            names = credits.setdefault(role, [])
            if r["name"] not in names:
                names.append(r["name"])
        album["credits"] = credits
        album["genres"] = [r["name"] for r in self.conn.execute(
            """SELECT g.name FROM album_genres ag JOIN genres g ON g.id = ag.genre_id
               WHERE ag.album_id = ? ORDER BY g.name""", (album_id,))]
        return album

    # ------------------------------------------------------------------ your own marks (`bdnex mark`)
    ATTR_NAME = re.compile(r"[a-z][a-z0-9_]{0,31}\Z")  # (`$` would also let a trailing newline through)

    def _attr_table(self, kind: str) -> tuple[str, str]:
        if kind not in ("file", "album"):
            raise ValueError(f"marks are on files or albums, not {kind!r}")
        return f"{kind}_attrs", f"{kind}_id"

    def set_attr(self, kind: str, target_id: int, name: str, value: str = "") -> None:
        """Mark a file or an album: ``name`` (lower case letters, digits, ``_``) with a text ``value`` (up to 200 characters)."""
        if not self.ATTR_NAME.match(name) or not value.isprintable():
            raise ValueError(f"{name!r} is not a mark name (lower case letters, digits and _, starting with a letter, up to 32), "
                             "or its value has a control character")
        if len(value) > 200:
            raise ValueError("a mark's value is at most 200 characters")
        table, column = self._attr_table(kind)
        with self.conn:
            self.conn.execute(
                f"INSERT INTO {table}({column}, key, value) VALUES (?, ?, ?) "
                f"ON CONFLICT({column}, key) DO UPDATE SET value = excluded.value", (target_id, name, value))
            if kind == "file" and name == "checked" and value != "unlink":  # you looked at it: it no longer waits for a review
                self.conn.execute("UPDATE files SET review = NULL WHERE id = ?", (target_id,))

    def remove_attr(self, kind: str, target_id: int, name: str) -> bool:
        table, column = self._attr_table(kind)
        with self.conn:
            return self.conn.execute(f"DELETE FROM {table} WHERE {column} = ? AND key = ?", (target_id, name)).rowcount > 0

    def attrs_of(self, kind: str, target_id: int) -> dict[str, str]:
        table, column = self._attr_table(kind)
        return {r["key"]: r["value"] for r in self.conn.execute(
            f"SELECT key, value FROM {table} WHERE {column} = ? ORDER BY key", (target_id,))}

    def file_marks(self, key: str) -> dict[str, str]:
        """``{path: value}`` of every file with the attribute ``key`` (one query: what a screen would otherwise ask file by file)."""
        return {self._resolve(r["path"]): r["value"] for r in self.conn.execute(
            "SELECT f.path, t.value FROM file_attrs t JOIN files f ON f.id = t.file_id WHERE t.key = ?", (key,))}

    def file_stamp(self) -> Optional[tuple]:
        """Changes whenever the library file (or its write-ahead log) is written: the date and size of both. ``None`` for an in-memory library."""
        stamps = []
        for suffix in ("", "-wal"):
            try:
                info = os.stat(f"{self.path}{suffix}")
                stamps.append((info.st_mtime_ns, info.st_size))
            except OSError:
                if not suffix:
                    return None
                stamps.append(0)
        return (str(self.path), *stamps)

    def known_facts(self, source: str) -> dict[str, dict[str, Any]]:
        """What the albums whose page was read say, by their id at the source: ``{source_id: {year, publisher,
        series, credits: {role: [names]}}}``. Three queries for the whole library (matching reads it once, before
        its workers fork), so a file can be ranked against the year and the authors of the albums that are known."""
        facts: dict[str, dict[str, Any]] = {}
        by_id: dict[int, dict[str, Any]] = {}
        for r in self.conn.execute(
                """SELECT a.id, a.source_id, a.year, p.name AS publisher, s.name AS series FROM albums a
                   LEFT JOIN publishers p ON p.id = a.publisher_id LEFT JOIN series s ON s.id = a.series_id
                   WHERE a.source = ? AND COALESCE(json_extract(a.extra, '$.partial'), 0) = 0""", (source,)):
            by_id[r["id"]] = facts[r["source_id"]] = {"year": r["year"], "publisher": r["publisher"],
                                                      "series": r["series"], "credits": {}}
        for r in self.conn.execute(
                """SELECT c.album_id, c.role, pe.name FROM album_credits c JOIN people pe ON pe.id = c.person_id
                   JOIN albums a ON a.id = c.album_id WHERE a.source = ?""", (source,)):
            if r["album_id"] in by_id:
                by_id[r["album_id"]]["credits"].setdefault(r["role"], []).append(r["name"])
        return facts

    def find_album(self, source: str, source_id: str) -> Optional[int]:
        row = self.conn.execute("SELECT id FROM albums WHERE source = ? AND source_id = ?",
                                (source, source_id)).fetchone()
        return row["id"] if row else None

    # ----------------------------------------------------------------- files
    def add_file(self, path, album_id: Optional[int] = None, original_name: Optional[str] = None) -> int:
        """Inspect, hash and register a file (update it if the path is known). ``original_name``: what it was called before it got to
        ``path``, when that differs; only a file that is new to the library takes it."""
        info, md5 = analyse_file(path)
        return self.add_analysed(info, md5, album_id, original_name)

    def record_unmatched(self, path) -> bool:
        """A file an import looked at and did not link (skipped, a duplicate, failed) still belongs in the library, with no album, so that it shows
        where you look to finish the job (the Library, ``ls --unmatched``, the review screen) and ``check`` does not call it unknown. Only a file of
        the collection that is not recorded yet, and only what the disk entry says (nothing is read). Returns whether a row was added."""
        absolute = os.path.abspath(os.path.expanduser(str(path)))
        if not (self.root and absolute.startswith(self.root + os.sep) and os.path.isfile(absolute)):
            return False  # a source's file stays the source's, and a file that is gone has nothing to record
        if self.get_file(absolute) is not None:
            return False
        self.add_unread_file(absolute)
        return True

    def add_unread_file(self, path, album_id: Optional[int] = None) -> int:
        """Register a file without reading it (no hash, no page count): what is known from the disk entry, so that a link can be written
        at once. The ``md5`` is a placeholder that matches nothing; the import that follows (``add_analysed``) fills in the rest."""
        stat = os.stat(path)
        with self.conn:
            self.conn.execute(
                "INSERT INTO files(path, album_id, md5, size, format, mtime, original_name) VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(path) DO NOTHING",
                (self._store(path), album_id, f"unread:{self._store(path)}", stat.st_size,
                 os.path.splitext(str(path))[1].lstrip(".").lower() or "unknown", stat.st_mtime, os.path.basename(str(path))))
        return self.conn.execute("SELECT id FROM files WHERE path = ?", (self._store(path),)).fetchone()["id"]

    def add_analysed(self, info, md5: str, album_id: Optional[int] = None, original_name: Optional[str] = None) -> int:
        """Register a file that was already inspected and hashed (see :func:`analyse_file`)."""
        with self.conn:
            self.conn.execute(
                """INSERT INTO files(path, album_id, md5, size, format, page_count,
                                     corrupted, has_metadata, mtime, embedded, dpi, original_name)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(path) DO UPDATE SET
                       review = CASE WHEN excluded.album_id IS NOT NULL AND excluded.album_id IS NOT files.album_id
                                     THEN NULL ELSE files.review END,
                       edition = CASE WHEN excluded.album_id IS NOT NULL AND excluded.album_id IS NOT files.album_id
                                      THEN NULL ELSE files.edition END,
                       album_id = COALESCE(excluded.album_id, files.album_id),
                       md5 = excluded.md5, size = excluded.size, format = excluded.format,
                       page_count = excluded.page_count, corrupted = excluded.corrupted,
                       has_metadata = excluded.has_metadata, mtime = excluded.mtime,
                       embedded = excluded.embedded, dpi = excluded.dpi, checked = CURRENT_TIMESTAMP""",
                (self._store(info.path), album_id, md5, info.size, info.format, info.page_count,
                 int(info.corrupted), int(info.has_metadata), info.mtime,
                 json.dumps(info.embedded, ensure_ascii=False) if info.embedded else None, getattr(info, "dpi", None),
                 original_name or os.path.basename(str(info.path))))
        return self.conn.execute("SELECT id FROM files WHERE path = ?",
                                 (self._store(info.path),)).fetchone()["id"]

    def set_dpi(self, path, dpi: Optional[int]) -> None:
        """The measured sharpness of a file (``bdnex check --quality``)."""
        with self.conn:
            self.conn.execute("UPDATE files SET dpi = ? WHERE path = ?", (dpi, self._store(path)))

    def flag_review(self, path, reason: str) -> None:
        """Mark a file for `bdnex review`, with the reason."""
        with self.conn:  # a file you confirmed is not flagged again (an unlink is not a confirmation)
            self.conn.execute("UPDATE files SET review = ? WHERE path = ? AND NOT EXISTS (SELECT 1 FROM file_attrs x WHERE x.file_id = files.id "
                              "AND x.key = 'checked' AND x.value != 'unlink')", (reason, self._store(path)))

    def clear_review(self, path) -> None:
        with self.conn:
            self.conn.execute("UPDATE files SET review = NULL WHERE path = ?", (self._store(path),))

    def set_cover_file(self, album_id: int, cover_file: Optional[str]) -> None:
        """Record where the album's cover is kept (a path below ``cover.dir``; ``None`` forgets it)."""
        with self.conn:
            self.conn.execute("UPDATE albums SET cover_file = ? WHERE id = ?", (cover_file, album_id))

    def file_by_id(self, file_id: int) -> Optional[dict[str, Any]]:
        row = self.conn.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
        return self._file_row(row) if row else None

    def get_file(self, path) -> Optional[dict[str, Any]]:
        row = self.conn.execute("SELECT * FROM files WHERE path = ?", (self._store(path),)).fetchone()
        return self._file_row(row) if row else None

    def refresh_file(self, path) -> int:
        """Recompute size/md5/... after a file was modified (e.g. tags written)."""
        return self.add_file(path)

    def move_file(self, old_path, new_path, analysed=None) -> None:
        """Record that a file moved/was renamed, and refresh its checksum. ``analysed``: ``analyse_file(new_path)``, when the caller
        read it already (to keep that slow part out of a :meth:`change`)."""
        old_path, new_path = os.path.abspath(old_path), os.path.abspath(new_path)
        if self.get_file(old_path) is None:
            raise KeyError(f"{old_path} is not in the library")
        info, md5 = analysed or analyse_file(new_path)
        with self.change():
            self.conn.execute("UPDATE files SET path = ? WHERE path = ?", (self._store(new_path), self._store(old_path)))
            self.add_analysed(info, md5)
            if self.root and new_path.startswith(self.root + os.sep):
                self.unstage_file(new_path)  # it is in the library now: nothing is waiting to be moved

    def repoint_file(self, old_path, new_path) -> None:
        """The same bytes now live at ``new_path`` (a move or copy that changed nothing in the file): only the stored path changes, nothing is read again."""
        with self.conn:
            cur = self.conn.execute("UPDATE files SET path = ? WHERE path = ?", (self._store(os.path.abspath(new_path)), self._store(os.path.abspath(old_path))))
        if cur.rowcount == 0:
            raise KeyError(f"{old_path} is not in the library")

    def set_file_album(self, path, album_id: Optional[int]) -> None:
        stored = self._store(path)
        with self.conn:
            before = self.conn.execute("SELECT album_id FROM files WHERE path = ?", (stored,)).fetchone()
            # an edition belongs to its album, and so does a cover score: one left from the old album says "compared already" and the new
            # one is never looked at. (An unlink keeps the score: it is why the file was unlinked.)
            self.conn.execute("UPDATE files SET album_id = ?, review = NULL, "
                              "edition = CASE WHEN album_id IS ? THEN edition ELSE NULL END, "
                              "cover_score = CASE WHEN ? IS NULL OR album_id IS ? THEN cover_score ELSE NULL END WHERE path = ?",
                              (album_id, album_id, album_id, album_id, stored))
            if before is not None and before["album_id"] is not None and before["album_id"] != album_id:
                self.settle_spare(before["album_id"])  # the file left its album: if it was the main one, a spare version takes its place

    def remove_file(self, path) -> None:
        stored = self._store(path)
        with self.conn:
            before = self.conn.execute("SELECT album_id FROM files WHERE path = ?", (stored,)).fetchone()
            self.conn.execute("DELETE FROM files WHERE path = ?", (stored,))
            if before is not None and before["album_id"] is not None:
                self.settle_spare(before["album_id"])

    def settle_spare(self, album_id: Optional[int]) -> Optional[str]:
        """An album that has files has one main file: the others are spare versions (``bdnex move`` puts a spare file in the spare versions folder).
        When the main file leaves the album (it is linked to another album, unlinked, trashed, gone) the files left are all spare, and the only copy of
        a book would be sent to the spare versions folder. One of them becomes the main file again: a readable one, with the most pages, then the
        biggest. Returns the path of the file promoted, or ``None`` (nothing to do). Called inside the change that caused it."""
        if album_id is None:
            return None
        rows = self.conn.execute("SELECT id, path, spare FROM files WHERE album_id = ? ORDER BY corrupted, page_count DESC, size DESC, id", (album_id,)).fetchall()
        if not rows or any(not row["spare"] for row in rows):
            return None
        self.conn.execute("UPDATE files SET spare = 0 WHERE id = ?", (rows[0]["id"],))
        return self._resolve(rows[0]["path"])

    def orphan_spares(self) -> list[dict[str, Any]]:
        """Files marked as spare versions on an album that has no main file (or no album at all): what an older bdnex left when a main file went
        away. ``{"id", "path", "album_id"}`` for each."""
        found = self.conn.execute(
            "SELECT f.id, f.path, f.album_id FROM files f WHERE f.spare = 1 AND (f.album_id IS NULL OR NOT EXISTS "
            "(SELECT 1 FROM files g WHERE g.album_id = f.album_id AND g.spare = 0)) ORDER BY f.path").fetchall()
        return [{"id": r["id"], "path": self._resolve(r["path"]), "album_id": r["album_id"]} for r in found]

    def scan(self, root) -> dict[str, int]:
        """Register every comic file under ``root``; return counters."""
        counts = {"added": 0, "updated": 0, "corrupted": 0}
        for path in iter_comic_files(root):
            known = self.get_file(path) is not None
            self.add_file(path)
            counts["updated" if known else "added"] += 1
            if self.get_file(path)["corrupted"]:
                counts["corrupted"] += 1
        return counts

    def duplicate_files(self) -> list[list[dict[str, Any]]]:
        """Groups of files sharing the same checksum."""
        groups = []
        for row in self.conn.execute(
                "SELECT md5 FROM files GROUP BY md5 HAVING COUNT(*) > 1 ORDER BY md5"):
            groups.append(sorted((self._file_row(r) for r in self.conn.execute(
                "SELECT * FROM files WHERE md5 = ?", (row["md5"],))), key=lambda r: r["path"]))
        return groups

    # ---------------------------------------------------------------- query
    def query(self, terms: list[str], files: bool = False, limit: int | None = None, light: bool = False) -> list[dict[str, Any]]:
        """Albums (or files with ``files=True``) matching the query terms, at most ``limit``. See ``library.query``.
        ``light`` (files only): ``authors`` and ``genres`` are left ``None``, which makes a listing of every file about three times faster."""
        rows = run_query(self.conn, terms, files_mode=files, light=light and files)
        if files:
            rows = [self._file_row(r) for r in rows]
            if not split_query(terms)[1]:  # stored paths do not sort like real ones (unless the query sorts)
                rows.sort(key=lambda r: r["path"])
        return rows[:limit] if limit else rows

    def page(self, terms: list[str], files: bool = False, limit: int = 100, offset: int = 0) -> tuple[int, list[dict[str, Any]]]:
        """``(how many match, one window of them)``. Albums are windowed in SQL (only the window's rows are built); files
        are sorted by their real paths unless the query sorts, which SQL can not do, so they are cut after sorting."""
        if files and not split_query(terms)[1]:
            rows = self.query(terms, files=True, light=True)  # every match is sorted by its real path: cheap rows for that...
            window = rows[offset:offset + limit]
            if not window:
                return len(rows), []
            ids = [r["file_id"] for r in window]
            sql, params = build_sql([], True, file_ids=ids)
            full = {r["file_id"]: r for r in (self._file_row(dict(x)) for x in self.conn.execute(sql, params))}
            return len(rows), [full[i] for i in ids if i in full]
        sql, params = build_sql(terms, files)
        total = self.conn.execute(f"SELECT COUNT(*) FROM ({sql})", params).fetchone()[0]
        rows = [dict(r) for r in self.conn.execute(f"{sql} LIMIT ? OFFSET ?", [*params, limit, offset])]
        return total, [self._file_row(r) for r in rows] if files else rows

    def album_matches(self, album_id: int, terms: list[str]) -> bool:
        """Does this album satisfy all the query ``terms`` (same syntax as ``bdnex ls``)?"""
        compiled = compile_query(terms)
        sql = (f"SELECT 1 FROM albums a {FROM_JOINS} WHERE a.id = ? AND ({compiled.where})")
        return self.conn.execute(sql, [album_id, *compiled.params]).fetchone() is not None

    # ----------------------------------------------------------- source cache
    COMPRESSED_KINDS = ("album", "series", "letter", "bdgest_top", "author")  # pages: about a tenth of their size once compressed (a whole catalogue is tens of GB)

    def cache_put(self, source: str, kind: str, url: str, content: bytes | str) -> None:
        if isinstance(content, str):
            content = content.encode("utf-8")
        if kind in self.COMPRESSED_KINDS:
            content = zlib.compress(content, 6)  # `cache_get` reads both: pages stored before this stay readable
        with self.conn:
            self.conn.execute(
                """INSERT INTO source_cache(source, kind, url, content) VALUES (?, ?, ?, ?)
                   ON CONFLICT(source, kind, url) DO UPDATE SET
                       content = excluded.content, fetched = CURRENT_TIMESTAMP""",
                (source, kind, url, content))

    # -- the series pages of bdtheque.com (`bdnex.importer.bdtheque`), compressed in their own table
    def bdtheque_put(self, url: str, page: str) -> None:
        with self.conn:
            self.conn.execute(
                """INSERT INTO bdtheque_pages(url, content) VALUES (?, ?)
                   ON CONFLICT(url) DO UPDATE SET content = excluded.content, fetched = CURRENT_TIMESTAMP""",
                (url, zlib.compress(page.encode("utf-8"), 6)))

    def bdtheque_get(self, url: str) -> Optional[str]:
        row = self.conn.execute("SELECT content FROM bdtheque_pages WHERE url = ?", (url,)).fetchone()
        return None if row is None else zlib.decompress(row["content"]).decode("utf-8")

    # -- the letter index of a source: every series by name (`bdnex init`)
    def series_index_replace(self, source: str, rows: list[tuple[str, str, str, str, str, str]]) -> None:
        """Put ``(series_id, name, folded, url, country, letter)`` rows in the index (a series already there is updated)."""
        with self.conn:
            self.conn.executemany(
                """INSERT INTO series_index(source, series_id, name, folded, url, country, letter) VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(source, series_id) DO UPDATE SET name = excluded.name, folded = excluded.folded,
                       url = excluded.url, country = excluded.country, letter = excluded.letter""",
                [(source, *row) for row in rows])

    def series_index_all(self, source: str) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT series_id, name, folded, url, country, letter FROM series_index WHERE source = ? ORDER BY folded, series_id",
            (source,)).fetchall()

    def series_index_count(self, source: str) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM series_index WHERE source = ?", (source,)).fetchone()[0]

    def cache_get(self, source: str, kind: str, url: str) -> Optional[bytes]:
        row = self.conn.execute(
            "SELECT content FROM source_cache WHERE source = ? AND kind = ? AND url = ?",
            (source, kind, url)).fetchone()
        if row is None:
            return None
        content = row["content"]
        if kind in self.COMPRESSED_KINDS and content[:1] == b"x":  # zlib's first byte; HTML starts with `<` or whitespace
            try:
                return zlib.decompress(content)
            except zlib.error:
                pass
        return content

    def cache_fetched(self, source: str, kind: str, url: str) -> Optional[str]:
        """When a stored page was fetched (UTC, ``YYYY-MM-DD HH:MM:SS``); ``None`` when there is none."""
        row = self.conn.execute("SELECT fetched FROM source_cache WHERE source = ? AND kind = ? AND url = ?", (source, kind, url)).fetchone()
        return row["fetched"] if row else None

    def album_states(self, source: str) -> dict[str, tuple[bool, bool, Optional[str]]]:
        """``source_id -> (page not read, has a saved cover, cover address)`` of every album of ``source`` (``bdnex mirror``)."""
        return {r["source_id"]: (bool(r["partial"]), bool(r["cover_file"]), r["cover_url"]) for r in self.conn.execute(
            "SELECT source_id, json_extract(extra, '$.partial') AS partial, cover_file, cover_url FROM albums WHERE source = ?",
            (source,))}

    def cache_has(self, source: str, kind: str, url: str) -> bool:
        """Is the page stored (without reading it)?"""
        return self.conn.execute("SELECT 1 FROM source_cache WHERE source = ? AND kind = ? AND url = ?",
                                 (source, kind, url)).fetchone() is not None

    def cache_delete(self, source: str, kind: str, url: str) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM source_cache WHERE source = ? AND kind = ? AND url = ?", (source, kind, url))

    def cache_clear(self, source: str, kind: Optional[str] = None) -> int:
        """Drop cached entries (the ``--fetch --force`` option). Returns rows removed."""
        sql, params = "DELETE FROM source_cache WHERE source = ?", [source]
        if kind:
            sql, params = sql + " AND kind = ?", params + [kind]
        with self.conn:
            return self.conn.execute(sql, params).rowcount

    # ------------------------------------------------------------ import log
    def log_import(self, path, outcome: str, score: Optional[float] = None,
                   album_id: Optional[int] = None, note: Optional[str] = None) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO import_log(path, outcome, score, album_id, note) VALUES (?, ?, ?, ?, ?)",
                (self._store(path), outcome, score, album_id, (note or None) and note[:300]))

    def last_import_id(self, path) -> int:
        """The id of the newest import-log row of a file (0: none yet)."""
        return self.conn.execute("SELECT COALESCE(MAX(id), 0) FROM import_log WHERE path = ?", (self._store(path),)).fetchone()[0]

    def forget_imports_since(self, path, last_kept: int) -> None:
        """Delete the import-log rows of a file newer than ``last_kept`` (an id from :meth:`last_import_id`): everything an import wrote."""
        with self.conn:
            self.conn.execute("DELETE FROM import_log WHERE path = ? AND id > ?", (self._store(path), last_kept))

    def forget_last_import(self, path) -> None:
        """Delete the newest import-log row of a file (used to take a decision back)."""
        with self.conn:
            self.conn.execute("DELETE FROM import_log WHERE id = (SELECT MAX(id) FROM import_log WHERE path = ?)",
                              (self._store(path),))

    def album_is_unused(self, album_id: int) -> bool:
        """No file is linked to the album and it holds nothing of yours (no hand edit, no mark) and no spare version hangs on it: it can be forgotten."""
        if self.conn.execute("SELECT 1 FROM files WHERE album_id = ?", (album_id,)).fetchone():
            return False
        if self.conn.execute("SELECT 1 FROM album_attrs WHERE album_id = ?", (album_id,)).fetchone():
            return False
        if self.conn.execute("SELECT 1 FROM albums WHERE parent_id = ?", (album_id,)).fetchone():
            return False
        return not self._edits_of(album_id)

    def delete_album_if_unused(self, album_id: int) -> bool:
        """Delete an album no file is linked to, and that holds nothing of yours (a hand edit, a mark). Returns whether it was deleted."""
        with self.conn:
            if self.conn.execute("SELECT 1 FROM files WHERE album_id = ?", (album_id,)).fetchone():
                return False
            if self._edits_of(album_id) or self.conn.execute("SELECT 1 FROM album_attrs WHERE album_id = ?", (album_id,)).fetchone():
                return False  # the cascade would erase them for good
            if self.conn.execute("SELECT 1 FROM albums WHERE parent_id = ?", (album_id,)).fetchone():
                return False  # a spare version hangs on it
            return self.conn.execute("DELETE FROM albums WHERE id = ?", (album_id,)).rowcount > 0

    def last_import(self, path) -> Optional[dict[str, Any]]:
        row = self.conn.execute(
            "SELECT * FROM import_log WHERE path = ? ORDER BY id DESC LIMIT 1",
            (self._store(path),)).fetchone()
        return self._file_row(row) if row else None

    def last_imports(self) -> dict[str, dict[str, Any]]:
        """The last import log row of every path, in one query (``{path: row}``): what asking `last_import` file by file costs on a whole library."""
        return {row["path"]: row for row in (self._file_row(r) for r in self.conn.execute(
            """SELECT l.* FROM import_log l JOIN (SELECT path, MAX(id) AS last FROM import_log GROUP BY path) m ON m.last = l.id"""))}

    # ------------------------------------------- files without an album, moved files
    def unmatched(self, terms: Iterable[str] = ()) -> list[dict[str, Any]]:
        """Files with no album: registered but not linked, or skipped / failed at the last import.

        ``terms`` must all appear in the path (case and accents ignored). Rows have ``path``,
        ``outcome`` (``untagged``, ``skipped`` or ``failed``), ``score`` (best match, when known)
        and ``at``.
        """
        rows = [self._file_row(r) for r in self.conn.execute(
            """SELECT l.path, l.outcome, l.score, l.at FROM import_log l
               JOIN (SELECT path, MAX(id) AS last FROM import_log GROUP BY path) m ON m.last = l.id
               WHERE l.outcome IN ('skipped', 'failed')
                 AND NOT EXISTS (SELECT 1 FROM files f WHERE f.path = l.path AND f.album_id IS NOT NULL)""")]
        seen = {r["path"] for r in rows}
        for r in self.conn.execute("SELECT path, checked AS at FROM files WHERE album_id IS NULL"):
            path = self._resolve(r["path"])
            if path not in seen:
                rows.append({"path": path, "outcome": "untagged", "score": None, "at": r["at"]})
        wanted = [fold(t) for t in terms]
        rows = [r for r in rows if all(t in fold(r["path"]) for t in wanted)]
        return sorted(rows, key=lambda r: r["path"])

    def missing_files(self) -> list[dict[str, Any]]:
        """Registered files that are no longer on disk (moved, renamed or deleted outside bdnex)."""
        rows = (self._file_row(r) for r in self.conn.execute("SELECT * FROM files"))
        return sorted((r for r in rows if not os.path.exists(r["path"])), key=lambda r: r["path"])

    def relink(self, folders: list[str], apply: bool = True, workers: int = 1) -> dict[str, Any]:
        """Find files that were moved or renamed outside bdnex: look in ``folders`` for a file with the same
        content (size, then md5) as each missing one and point the library at it. Returns
        ``{"found": [(old, new)], "lost": [old...], "ambiguous": [(old, [new...])]}``; a file whose copy is
        already registered, or that has several copies, is left alone."""
        missing = self.missing_files()
        by_size: dict[int, list[dict[str, Any]]] = {}
        for row in missing:
            by_size.setdefault(row["size"], []).append(row)
        registered = {row["path"] for row in (self._file_row(r) for r in self.conn.execute("SELECT path FROM files"))}
        candidates: dict[str, list[str]] = {}  # md5 -> paths on disk
        same_size = []
        for folder in folders:
            for path in iter_comic_files(os.path.abspath(os.path.expanduser(folder))):
                if path in registered:
                    continue
                try:
                    if os.path.getsize(path) in by_size:
                        same_size.append(path)
                except OSError:
                    continue
        from bdnex.parallel import map_ordered

        for path, digest in map_ordered(file_md5, same_size, workers):  # only files of a size a missing one had are read
            if not isinstance(digest, Exception):
                candidates.setdefault(digest, []).append(path)
        result: dict[str, Any] = {"found": [], "lost": [], "ambiguous": []}
        for row in missing:
            paths = sorted(set(candidates.get(row["md5"], [])))
            if not paths:
                result["lost"].append(row["path"])
            elif len(paths) > 1:
                result["ambiguous"].append((row["path"], paths))
            else:
                result["found"].append((row["path"], paths[0]))
        if apply:
            used = set()
            for old, new in result["found"]:
                if new in used:  # two missing rows with the same content: the first one takes the file
                    continue
                used.add(new)
                with self.conn:
                    self.conn.execute("UPDATE files SET path = ? WHERE path = ?", (self._store(new), self._store(old)))
                    self.conn.execute("UPDATE import_log SET path = ? WHERE path = ?", (self._store(new), self._store(old)))
        return result

    def relocate(self, old: str, new: str, apply: bool = True) -> dict[str, Any]:
        """Replace the folder prefix ``old`` by ``new`` in every file path (and the import log).

        Files under the library root are stored relative to it and follow it when ``collection_path``
        changes, so this is for the others (and for databases kept with absolute paths). Returns
        ``{"files": n, "log": n, "collisions": [...], "moved": [(old, new), ...]}`` in absolute paths.
        Nothing is changed when a new path is already registered (``collisions``) or when ``apply``
        is false.
        """
        old, new = os.path.abspath(os.path.expanduser(old)), os.path.abspath(os.path.expanduser(new))
        for alias, folder in self.roots.items():  # a registered source: its files follow one changed row
            if folder == old.rstrip("/"):
                if not os.path.isdir(new):  # a typo would point every file of the source at a folder that is not there
                    return {"files": 0, "log": 0, "collisions": [], "moved": [], "source": alias, "error": f"{new} is not a folder"}
                if new.rstrip("/") in self.roots.values():
                    return {"files": 0, "log": 0, "collisions": [], "moved": [], "source": alias,
                            "error": f"{new} is already the folder of another source"}
                if apply:
                    with self.conn:
                        self.conn.execute("UPDATE roots SET path = ? WHERE alias = ?", (new.rstrip("/"), alias))
                    self._load_roots()
                count = self.conn.execute("SELECT COUNT(*) FROM files WHERE path LIKE ?", (f"@{alias}/%",)).fetchone()[0]
                return {"files": count, "log": 0, "collisions": [], "moved": [], "source": alias}

        def rewrite(path: str) -> Optional[str]:
            if path == old:
                return new
            return new + path[len(old):] if path.startswith(old.rstrip("/") + "/") else None

        files = [(r["path"], self._resolve(r["path"])) for r in self.conn.execute("SELECT path FROM files")]
        moved = [(stored, rewrite(path)) for stored, path in files if rewrite(path)]
        moving = {stored for stored, _ in moved}
        taken = {stored for stored, _ in files} - moving
        collisions = [target for _, target in moved if self._store(target) in taken]
        logged = [(r["id"], rewrite(self._resolve(r["path"]))) for r in self.conn.execute("SELECT id, path FROM import_log")
                  if rewrite(self._resolve(r["path"]))]
        # the other places that remember a path: the trash (where a file was, and where its copy is), the runs `undo` can take back,
        # the files waiting to be moved in, and where copies came from. Without them `trash --restore` and `undo` recreate the old folders.
        others = []
        for table, column, stored in (("trash", "path", True), ("trash", "trash_path", True), ("operations", "old_path", True),
                                      ("operations", "new_path", True), ("origins", "origin", True), ("staged_files", "origin", False)):
            for row in self.conn.execute(f"SELECT rowid AS rid, {column} AS value FROM {table}").fetchall():
                try:
                    target = rewrite(self._resolve(row["value"]) if stored else row["value"])
                except LibraryRootError:
                    continue
                if target:
                    others.append((table, column, row["rid"], self._store(target) if stored else target))
        shown = [(self._resolve(stored), target) for stored, target in moved]
        result = {"files": len(moved), "log": len(logged), "collisions": collisions, "moved": shown, "other": len(others)}
        if apply and not collisions:
            with self.conn:
                for stored, target in moved:
                    self.conn.execute("UPDATE files SET path = ? WHERE path = ?", (self._store(target), stored))
                for log_id, target in logged:
                    self.conn.execute("UPDATE import_log SET path = ? WHERE id = ?", (self._store(target), log_id))
                for table, column, rid, value in others:
                    self.conn.execute(f"UPDATE {table} SET {column} = ? WHERE rowid = ?", (value, rid))
        return result

    # ---------------------------------------------------- spare versions, staging
    FILE_FIELDS = frozenset({"spare", "cover_hash", "cover_score", "edition"})

    def set_file_fields(self, path, **fields: Any) -> None:
        """Set ``spare`` (an extra version of its album), ``cover_hash`` or ``cover_score``."""
        unknown = set(fields) - self.FILE_FIELDS
        if unknown:
            raise ValueError(f"can not set: {', '.join(sorted(unknown))}")
        if not fields:
            return
        with self.conn:
            cur = self.conn.execute("UPDATE files SET " + ", ".join(f"{c} = ?" for c in fields) + " WHERE path = ?",
                                    [*fields.values(), self._store(path)])
        if cur.rowcount == 0:
            raise KeyError(f"{path} is not in the library")

    def stage_file(self, path, origin: Optional[str] = None) -> None:
        """Remember that a registered file was imported where it is and still has to be moved in."""
        row = self.get_file(path)
        if row is None:
            raise KeyError(f"{path} is not in the library")
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO staged_files(file_id, origin) VALUES (?, ?)",
                              (row["id"], os.path.abspath(origin or path)))

    def unstage_file(self, path) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM staged_files WHERE file_id = (SELECT id FROM files WHERE path = ?)",
                              (self._store(path),))

    def staged_files(self) -> list[dict[str, Any]]:
        """Files imported without being moved into the library, with the path they came from."""
        rows = self.conn.execute(
            "SELECT f.*, s.origin, s.staged FROM staged_files s JOIN files f ON f.id = s.file_id")
        return sorted((self._file_row(r) for r in rows), key=lambda r: r["path"])

    # ------------------------------------------------------------------ trash
    def add_trash(self, path, trash_path, reason: str, album_id: Optional[int] = None, md5: Optional[str] = None,
                  size: Optional[int] = None, fmt: Optional[str] = None) -> int:
        """Record a file that was moved to the trash (``trash_path`` is where it is now)."""
        with self.conn:
            return self.conn.execute(
                "INSERT INTO trash(path, trash_path, album_id, md5, size, format, reason) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (self._store(path), self._store(trash_path), album_id, md5, size, fmt, reason)).lastrowid

    def trash_entries(self, older_than_days: Optional[int] = None) -> list[dict[str, Any]]:
        sql, params = "SELECT * FROM trash", []
        if older_than_days is not None:
            sql += " WHERE trashed <= datetime('now', ?)"
            params.append(f"-{int(older_than_days)} days")
        rows = self.conn.execute(sql + " ORDER BY id", params)
        entries = []
        for row in rows:
            entry = dict(row)
            entry["path"], entry["trash_path"] = self._resolve(entry["path"]), self._resolve(entry["trash_path"])
            entries.append(entry)
        return entries

    def get_trash(self, trash_id: int) -> Optional[dict[str, Any]]:
        return next((e for e in self.trash_entries() if e["id"] == trash_id), None)

    def delete_trash(self, trash_id: int) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM trash WHERE id = ?", (trash_id,))

    # ------------------------------------------------------------- moves (undo)
    def record_move(self, batch: str, old_path, new_path) -> None:
        with self.conn:
            self.conn.execute("INSERT INTO operations(batch, old_path, new_path) VALUES (?, ?, ?)",
                              (batch, self._store(old_path), self._store(new_path)))

    def record_change(self, batch: str, kind: str, old_path, new_path, before: Optional[bytes] = None,
                      after: Optional[bytes] = None, trash_id: Optional[int] = None) -> None:
        """Remember a ``write`` (the ComicInfo.xml it replaced and the one it wrote) or a ``convert`` (the trash entry of the original)."""
        with self.conn:
            self.conn.execute("INSERT INTO operations(batch, old_path, new_path, kind, before, after, trash_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
                              (batch, self._store(old_path), self._store(new_path), kind, before, after, trash_id))

    def batches(self) -> list[dict[str, Any]]:
        """The runs that changed files, newest first: ``batch``, ``at``, ``moves`` (every kind) and ``undone`` counts, and ``kinds`` (kind -> count)."""
        rows = self.conn.execute(
            "SELECT batch, MIN(at) AS at, COUNT(*) AS moves, SUM(undone) AS undone FROM operations "
            "GROUP BY batch ORDER BY MAX(id) DESC")
        batches = [dict(row) for row in rows]
        kinds: dict[str, dict[str, int]] = {}
        for row in self.conn.execute("SELECT batch, kind, COUNT(*) AS n FROM operations WHERE undone = 0 GROUP BY batch, kind"):
            kinds.setdefault(row["batch"], {})[row["kind"]] = row["n"]
        for batch in batches:
            batch["kinds"] = kinds.get(batch["batch"], {})
        return batches

    def moves_of(self, batch: str, pending_only: bool = True) -> list[dict[str, Any]]:
        """The moves of one run, newest first (the order to take them back in), with absolute paths."""
        sql = "SELECT * FROM operations WHERE batch = ?" + (" AND undone = 0" if pending_only else "") + " ORDER BY id DESC"
        moves = []
        for row in self.conn.execute(sql, (batch,)):
            move = dict(row)
            move["old_path"], move["new_path"] = self._resolve(move["old_path"]), self._resolve(move["new_path"])
            moves.append(move)
        return moves

    def mark_undone(self, operation_id: int) -> None:
        with self.conn:
            self.conn.execute("UPDATE operations SET undone = 1 WHERE id = ?", (operation_id,))

    # ------------------------------------------------------------------- meta
    def get_meta(self, key: str) -> Optional[str]:
        row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None

    def set_meta(self, key: str, value: Optional[str] = None) -> None:
        """Store a value (the current UTC time, as the import log writes it, when ``value`` is None)."""
        with self.conn:
            self.conn.execute(
                "INSERT INTO meta(key, value) VALUES (?, COALESCE(?, CURRENT_TIMESTAMP)) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))

    def delete_meta(self, key: str) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM meta WHERE key = ?", (key,))

    # ------------------------------------------------------------------ reset
    def reset(self, apply: bool = True) -> dict[str, int]:
        """Forget everything about your collection, keep what was downloaded.

        Deletes the files, albums, series, credits, genres, publishers (with your hand edits), the import
        log, **and everything else that describes your collection**: the trash records, the journal of
        moves, writes and conversions (what ``bdnex undo`` reads), where files were copied from, the
        import source folders and the saved view of the review screen. The ``source_cache`` (sitemaps,
        album and series pages, covers), the letter index of series and the bdtheque.com pages stay, so
        importing again needs no network for what was already fetched. Files on disk (the trash folder
        included) are not touched. Returns what is (or would be) deleted, by table.

        A table added later that holds records of your files must be listed here: records of a
        collection that is gone (a test copy, say) would otherwise be shown as if they were this one's.
        """
        tables = ("operations", "trash", "staged_files", "origins", "import_log", "file_attrs", "album_attrs", "files", "album_genres",
                  "album_credits", "albums", "series", "genres", "people", "publishers", "roots")  # children first
        counts = {t: self.conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}
        if apply:
            with self.conn:
                for table in tables:
                    self.conn.execute(f"DELETE FROM {table}")
                self.conn.execute("DELETE FROM meta WHERE key LIKE 'review.%'")  # the saved view names this collection's folders
            self.roots.clear()
            self.conn.execute("VACUUM")
        return counts

    def cache_summary(self) -> dict[str, tuple[int, int]]:
        """Cached entries by kind: ``{"sitemap": (count, bytes), ...}``."""
        return {r["kind"]: (r["n"], r["size"] or 0) for r in self.conn.execute(
            "SELECT kind, COUNT(*) AS n, SUM(LENGTH(content)) AS size FROM source_cache GROUP BY kind")}

    def backup_to(self, destination) -> str:
        """A consistent copy of the whole database (cache included) at ``destination``."""
        destination = os.path.expanduser(str(destination))
        copy = sqlite3.connect(destination)
        try:
            self.conn.backup(copy)
        finally:
            copy.close()
        return destination

    # ----------------------------------------------------------------- stats
    def category_counts(self) -> list[dict[str, Any]]:
        """The categories in use (the hand-set one of an album: Manga, Comics, BD...) with the number of albums of each, most used first.
        Spelled exactly as stored: `Manga` and `manga` are two rows, so the page can warn about the second."""
        rows = self.conn.execute("SELECT category AS value, COUNT(*) AS albums FROM albums WHERE category IS NOT NULL AND category != '' "
                                 "GROUP BY category ORDER BY albums DESC, category COLLATE NOCASE").fetchall()
        return [{"value": r["value"], "albums": r["albums"]} for r in rows]

    def people_summary(self, text: str = "", limit: int = 100, offset: int = 0) -> dict[str, Any]:
        """The people credited in the library (each name is one row of ``people``), most albums first, with the albums
        they have by role. ``text`` filters by name (case and accents do not matter)."""
        words = [w for w in re.split(r"[\s,]+", fold(text)) if w] or [""]  # (every word must be in the name, in any order: "paolo serp" finds "Serpieri, Paolo Eleuteri")
        likes = ["%" + w.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%" for w in words]
        where = "WHERE " + " AND ".join("fold(p.name) LIKE ? ESCAPE '\\'" for _ in likes)
        total = self.conn.execute(f"SELECT COUNT(*) FROM people p {where} AND EXISTS (SELECT 1 FROM album_credits c WHERE c.person_id = p.id)",
                                  likes).fetchone()[0]
        rows = self.conn.execute(
            f"SELECT p.id, p.name, p.bedetheque_id, COUNT(DISTINCT c.album_id) AS albums FROM people p JOIN album_credits c ON c.person_id = p.id {where} "
            "GROUP BY p.id ORDER BY albums DESC, p.name LIMIT ? OFFSET ?", (*likes, limit, offset)).fetchall()
        items = [{"id": r["id"], "name": r["name"], "bedetheque_id": r["bedetheque_id"], "albums": r["albums"], "roles": {}, "also": []} for r in rows]
        by_id = {item["id"]: item for item in items}
        if by_id:
            marks = ",".join("?" * len(by_id))
            for r in self.conn.execute(f"SELECT person_id, alias FROM person_aliases WHERE person_id IN ({marks}) ORDER BY alias", list(by_id)):
                by_id[r["person_id"]]["also"].append(r["alias"])
            for r in self.conn.execute(f"SELECT person_id, role, COUNT(*) AS n FROM album_credits WHERE person_id IN ({marks}) GROUP BY person_id, role", list(by_id)):
                by_id[r["person_id"]]["roles"][r["role"]] = r["n"]
        return {"count": total, "items": items}

    # An album you only WANT (the wishlist: `bdnex/wishlist.py`) is a record with no file; it is not part of the library yet, so the counts and the Series
    # page leave it out. The same fragment everywhere, so they agree.
    WISHED = "SELECT album_id FROM album_attrs WHERE key = 'wanted'"

    def wished_ids(self) -> set[int]:
        return {r[0] for r in self.conn.execute(self.WISHED)}

    def stats(self) -> dict[str, int]:
        q = lambda sql: self.conn.execute(sql).fetchone()[0]  # noqa: E731
        held = f"id NOT IN ({self.WISHED})"
        return {
            "files": q("SELECT COUNT(*) FROM files"),
            "corrupted": q("SELECT COUNT(*) FROM files WHERE corrupted = 1"),
            "untagged": q("SELECT COUNT(*) FROM files WHERE album_id IS NULL"),
            "albums": q(f"SELECT COUNT(*) FROM albums WHERE {held}"),
            "series": q(f"SELECT COUNT(*) FROM series s WHERE NOT EXISTS (SELECT 1 FROM albums a WHERE a.series_id = s.id) "
                        f"OR EXISTS (SELECT 1 FROM albums a WHERE a.series_id = s.id AND a.{held})"),
            "oneshots": q(f"SELECT COUNT(*) FROM albums WHERE kind = 'oneshot' AND {held}"),
            "people": q("SELECT COUNT(*) FROM people"),
        }
