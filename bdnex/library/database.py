"""SQLite-backed library: files, albums, series, people, genres and a source cache."""

from __future__ import annotations

import contextlib
import logging
import os
import re
import shutil
import sqlite3
import sys
import weakref
import zlib
from typing import Any, Optional
from urllib.parse import quote

from bdnex.library.common import LibraryRootError, analyse_file  # noqa: F401  (both are asked of this module by others)
from bdnex.library import reading
from bdnex.library.query import FROM_JOINS, build_sql, compile_query, fold, register_functions, run_query, split_query
from bdnex.library.store_paths import PathsStore
from bdnex.library.store_people import PeopleStore
from bdnex.library.store_albums import AlbumsStore
from bdnex.library.store_files import FilesStore
from bdnex.library.store_pages import PagesStore
from bdnex.library.schema import AUTHOR_IDS_IN, IMPORT_FILES_IN, MIGRATIONS, ORIGINAL_NAMES_IN

SCHEMA_VERSION = len(MIGRATIONS)
SUMMARIES_FILLED = "series_summaries_filled"  # the `meta` mark of `Library.repair_series_summaries`: done, never again
UNKNOWN_LAYOUT_AFTER = 50  # stored series pages without one summary among them: a layout bdnex does not know, rather than 50 series without a text
PAGES_COMPRESSED_IN = 11  # the schema version whose upgrade compresses the stored pages (see `_compress_stored_pages`)

logger = logging.getLogger(__name__)


class SchemaTooNewError(RuntimeError):
    """The database was created by a newer bdnex."""


class BackupError(RuntimeError):
    """The copy kept before an upgrade could not be made: the upgrade is not done."""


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


class Library(PathsStore, PeopleStore, AlbumsStore, FilesStore, PagesStore):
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

        query.configure(browse.strong_of(settings))  # `colour:` in a query is worked out with the same threshold as the Library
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
        reading.register(self.conn, path)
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

    def writable_within(self, seconds: float) -> bool:
        """Whether a write could start within ``seconds``: ``False`` while someone else holds the file for longer (nothing is written).
        For a caller that would rather queue its change than keep a person waiting for the lock."""
        usual = self.conn.execute("PRAGMA busy_timeout").fetchone()[0]
        self.conn.execute(f"PRAGMA busy_timeout = {int(seconds * 1000)}")
        try:
            self.conn.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as err:
            if "locked" not in str(err) and "busy" not in str(err):
                raise
            return False
        finally:
            self.conn.execute(f"PRAGMA busy_timeout = {usual}")
        self.conn.rollback()
        return True

    @contextlib.contextmanager
    def snapshot(self):
        """Several reads that belong together: all of them see the library as it was at the first one, whatever is saved meanwhile.

        Only with a write-ahead log: without one an open read would hold up everyone who wants to save, so the reads are left as they are."""
        if self.conn.in_transaction or str(self.conn.execute("PRAGMA journal_mode").fetchone()[0]).lower() != "wal":
            yield
            return
        self.conn.execute("BEGIN")
        try:
            yield
        finally:
            self.conn.rollback()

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
        if current and current < IMPORT_FILES_IN <= SCHEMA_VERSION:
            self._fill_import_files()
        if not current:  # a new library: nothing was read by the parser that missed them
            self.set_meta(SUMMARIES_FILLED)

    def summaries_to_repair(self) -> bool:
        """Whether :meth:`repair_series_summaries` has still to be run on this library."""
        return self.get_meta(SUMMARIES_FILLED) is None

    def repair_series_summaries(self, apply: bool = True, tick=lambda done, total: None) -> dict[str, int]:
        """What the bdnex that did not know where www.bedetheque.com keeps a series' summary left wrong (#593), put right from the stored pages, with no request; once
        (the mark is in ``meta``). Only this is touched: a series with no summary whose page has one; a series without the status its
        page gives (`Série finie`; with its genres, origin and language); a series of your own, which takes the address and
        summary of the site's series its albums come from (an older bdnex forgot which: :meth:`_site_of_own_series`), or is joined to it when
        the library has both under one name (:meth:`join_same_series`); an album read
        from its page that has none of its own, which takes the series' text as an import does; and an album where the series' text was put before
        its own, which keeps its own. What you typed (``edits``) is never changed.

        Returns ``pages`` (looked at), ``series`` and ``albums`` (put right, or that would be), ``statuses`` (series), ``joined`` (albums), and ``done``: 0 when many pages were read and not one
        had a summary or a status. That is a layout this bdnex does not know, not a collection without summaries: no mark is left, so a later bdnex tries again."""
        from bdnex.importer.bedetheque.parser import series_facts

        lacking = self.conn.execute("""SELECT id, url, COALESCE(summary, '') = '' AS bare FROM series WHERE source = 'bedetheque' AND url IS NOT NULL
                                       AND (COALESCE(summary, '') = '' OR json_extract(extra, '$.status') IS NULL)""").fetchall()
        texts, statuses, pages = {}, {}, 0
        for number, row in enumerate(lacking, start=1):  # read before anything is written: the slow part holds nobody up
            page = self.cache_get("bedetheque", "series", row["url"])
            page = page.decode("utf-8", "replace") if isinstance(page, bytes) else page or ""
            pages += bool(page)
            facts = series_facts(page)
            if row["bare"] and facts.get("summary"):
                texts[row["id"]] = facts["summary"]
            if facts.get("status"):
                statuses[row["id"]] = facts
            tick(number, len(lacking))
        mine, addresses = self._albums_of_own_series(), {}  # (the series of your own: no address of theirs, so not among `lacking`)
        for album_id, (series_id, url) in mine.items():
            addresses.setdefault(series_id, {})[album_id] = url
        texts.update({ident: text for ident, urls in addresses.items() if (text := self._site_of_own_series(ident, urls)[1].get("summary"))})
        site_texts = {url: self._facts_at(url).get("summary") for _, url in mine.values()}
        own_texts = {album_id: site_texts[url] for album_id, (_, url) in mine.items()}
        joining = [row["id"] for row in self.conn.execute("SELECT a.id FROM albums a JOIN series s ON s.id = a.series_id WHERE s.source = 'manual' ORDER BY a.id").fetchall()
                   if self._series_to_join(row["id"])]
        found = {"pages": pages, "series": len(texts), "albums": 0, "statuses": len(statuses), "joined": len(joining), "done": int(bool(texts or statuses) or pages < UNKNOWN_LAYOUT_AFTER)}
        if not apply:
            return {**found, "albums": len(self._albums_to_repair(texts, own_texts))}
        with self.change():
            albums = self._albums_to_repair(texts, own_texts)
            self.conn.executemany("UPDATE series SET summary = ? WHERE id = ? AND COALESCE(summary, '') = ''", [(text, ident) for ident, text in texts.items()])
            self.conn.executemany("UPDATE albums SET summary = ? WHERE id = ?", [(text, ident) for ident, text in albums.items()])
            for series_id, facts in statuses.items():
                self.store_series_facts(series_id, facts)
            for album_id, (_, url) in mine.items():
                self._store_site_series(album_id, url)
            for series_id in addresses:
                self._follow_the_site(series_id)
            for album_id in joining:
                self.join_same_series(album_id)
            if found["done"]:
                self.set_meta(SUMMARIES_FILLED)
        return {**found, "albums": len(albums)}

    def _albums_of_own_series(self) -> dict[int, tuple[int, str]]:
        """``{album id: (its series, the address of the site's series)}`` for the albums put in a series of your own that do not remember it: their stored page says it."""
        rows = self.conn.execute(
            """SELECT a.id, a.series_id, a.url FROM albums a JOIN series s ON s.id = a.series_id
               WHERE a.source = 'bedetheque' AND s.source = 'manual' AND json_extract(a.extra, '$.site_series') IS NULL""").fetchall()
        return {row["id"]: (row["series_id"], url) for row in rows if (url := self._site_series_on_page(row["url"]))}

    def _albums_to_repair(self, texts: dict[int, str], own_texts: dict[int, Optional[str]]) -> dict[int, str]:
        """``{album id: its right summary}`` for those that have another; ``texts``: the summaries just read, by series id; ``own_texts``: the text of the
        site's series by album id, for those in a series of your own (which has none when it mixes several)."""
        rows = self.conn.execute(
            """SELECT a.id, a.summary, a.series_id, s.summary AS series_summary, json_extract(a.extra, '$.description') AS own
               FROM albums a JOIN series s ON s.id = a.series_id
               WHERE a.source = 'bedetheque' AND s.source IN ('bedetheque', 'manual')
                 AND json_extract(a.extra, '$.partial') IS NULL AND json_type(a.extra, '$.edits.summary') IS NULL
                 AND json_extract(a.extra, '$.album_url') IS NOT NULL""").fetchall()  # (`album_url`: its page was read)
        found = {}
        for row in rows:
            if row["own"]:
                wanted = row["own"] if (row["summary"] or "").endswith(f"\n {row['own']}") else row["summary"]
            else:
                wanted = row["summary"] or own_texts.get(row["id"]) or row["series_summary"] or texts.get(row["series_id"])
            if wanted and wanted != row["summary"]:
                found[row["id"]] = wanted
        return found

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
                    found += self.note_author_ids(author_ids(page.decode("utf-8", "replace") if isinstance(page, bytes) else page))  # (a page stored as text by a very old version is read as it is)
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

    def _fill_import_files(self) -> None:
        """Part of the upgrade to the schema with ``import_log.file_id`` (once): the import lines of the files that moved since. A file with none under its own path takes
        those written, for the album it has, under a path the records say it had: before its moves, in the import folder it waits from or was copied from; else, when no
        other file claims them, under its first name at the top of an import folder. (Another album: you chose the one it has, and no import scored it.)"""
        self._load_roots()  # (an import folder's paths are stored under its alias)
        lines: dict[tuple[str, int], list[int]] = {}
        for row in self.conn.execute("SELECT id, path, album_id FROM import_log WHERE file_id IS NULL AND album_id IS NOT NULL"):
            lines.setdefault((row["path"], row["album_id"]), []).append(row["id"])
        back = self._earlier_path()
        origins: dict[int, list[str]] = {}
        for table in ("staged_files", "origins"):
            for row in self.conn.execute(f"SELECT file_id, origin FROM {table}"):
                origins.setdefault(row["file_id"], []).append(row["origin"] if row["origin"].startswith("@") else self._store(row["origin"]))
        files = self.conn.execute("SELECT id, path, album_id, original_name FROM files f WHERE album_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM import_log l WHERE l.file_id = f.id)").fetchall()
        known = {row["id"]: [back(row["path"]), *(back(origin) for origin in origins.get(row["id"], ()))] for row in files}
        named = {row["id"]: [f"@{alias}/{row['original_name']}" for alias in self.roots] for row in files if row["original_name"]}
        found: dict[int, int] = {}  # import line -> file
        taken: set[int] = set()
        for paths in (known, named):  # what a record says first, a name last
            claims: dict[tuple[str, int], list[int]] = {}
            for row in files:
                if row["id"] not in taken:
                    for path in dict.fromkeys(paths.get(row["id"], ())):
                        claims.setdefault((path, row["album_id"]), []).append(row["id"])
            for key, claimed in claims.items():
                if len(claimed) == 1:
                    found.update({line: claimed[0] for line in lines.pop(key, ())})
            taken = set(found.values())
        with self.conn:
            self.conn.executemany("UPDATE import_log SET file_id = ? WHERE id = ?", [(file_id, line) for line, file_id in found.items()])
        if found:
            logger.info(f"Found the import score of {len(taken):,} file(s) that moved since")

    def _earlier_path(self):
        """A function ``stored path -> the stored path the file had before the moves and conversions of the undo journal``."""
        moves: dict[str, list[tuple[int, str]]] = {}
        for row in self.conn.execute("SELECT id, old_path, new_path FROM operations WHERE undone = 0 AND old_path != new_path ORDER BY id"):
            moves.setdefault(row["new_path"], []).append((row["id"], row["old_path"]))

        def back(path: str) -> str:
            before = float("inf")
            while earlier := [move for move in moves.get(path, ()) if move[0] < before]:
                before, path = earlier[-1]
            return path

        return back

    def _earlier_names(self):
        """A function ``(file id or None, stored path) -> the file name it was imported under, or None``. It goes back through the moves and
        conversions of the undo journal, then to where a copy came from (or where a file in the holding folder did); the name it ends at
        counts only when an import was logged for a file of that name."""
        back = self._earlier_path()
        sources = {row["file_id"]: row["origin"] for row in self.conn.execute("SELECT file_id, origin FROM staged_files")}
        sources.update((row["file_id"], row["origin"]) for row in self.conn.execute("SELECT file_id, origin FROM origins"))
        imported = {os.path.basename(row[0]) for row in self.conn.execute("SELECT DISTINCT path FROM import_log")}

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
        import source folders and the saved view. The ``source_cache`` (sitemaps,
        album and series pages, covers), the letter index of series and the bdtheque.com pages stay, so
        importing again needs no network for what was already fetched. Files on disk (the trash folder
        included) are not touched. Returns what is (or would be) deleted, by table.

        A table added later that holds records of your files must be listed here: records of a
        collection that is gone (a test copy, say) would otherwise be shown as if they were this one's.
        """
        tables = ("undo_log", "operations", "trash", "staged_files", "origins", "import_log", "file_attrs", "album_attrs", "files", "album_genres",
                  "album_credits", "albums", "series", "genres", "people", "publishers", "roots")  # children first
        counts = {t: self.conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}
        if apply:
            with self.conn:
                for table in tables:
                    self.conn.execute(f"DELETE FROM {table}")
                # the saved view and the folders marked fine name this collection's folders; the rest points at its files
                self.conn.execute("DELETE FROM meta WHERE key LIKE 'review.%' OR key IN ('dupes.resolved', 'folders.fine', 'import_aborted')")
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

    def wished_by_source_id(self) -> dict[str, int]:
        """``{id on the site: album id}`` of the albums you want: what a series page lists has only the first."""
        return {str(r[0]): r[1] for r in self.conn.execute(f"SELECT source_id, id FROM albums WHERE id IN ({self.WISHED})")}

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
