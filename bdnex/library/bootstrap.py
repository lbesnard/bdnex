"""Reading a file made by ``bdnex export`` into a library: an empty one is filled, one in use is merged with it.

The file comes from somebody else, so nothing in it is trusted: only the members and the tables named here are read, the database is
opened read-only, a cover must be a picture. Only downloads are touched: a page that is new is added, a page both have keeps the copy
that was downloaded last, a cover is added where there is none. Nothing about the collection is read or changed. Running it twice, or
again after it was stopped, is the same as running it once.
"""

from __future__ import annotations

import contextlib
import datetime
import os
import shutil
import sqlite3
import tarfile
import tempfile
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator, Optional
from urllib.parse import quote

from bdnex.formatting import human_size
from bdnex.library import SCHEMA_VERSION
from bdnex.library.database import Library
from bdnex.library.export import COVER, DATABASE, PAGES, SOURCE

MAX_COVER = 20 * 1024 * 1024
BATCH = 500  # rows saved together: others can write in between


class BootstrapError(Exception):
    """Said to the person as it is."""


@dataclass
class Summary:
    albums: int = 0          # album pages that were not here
    series: int = 0          # series pages that were not here
    newer: int = 0           # pages that were here, older
    listed: int = 0          # series of the index that were not here
    covers: int = 0          # covers that were not here
    refused: int = 0         # covers that are not pictures
    backup: Optional[str] = None

    @property
    def nothing(self) -> bool:
        return not (self.albums or self.series or self.newer or self.listed or self.covers)


@contextlib.contextmanager
def _theirs(path: str) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(f"file:{quote(path)}?mode=ro&immutable=1", uri=True)
    try:
        conn.execute("PRAGMA trusted_schema = OFF")
        conn.execute("PRAGMA query_only = ON")
        yield conn
    finally:
        conn.close()


def _tables(conn: sqlite3.Connection) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}  # (tables: a view under a known name is not read)


def _check_database(path: str) -> None:
    try:
        with _theirs(path) as conn:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            tables = _tables(conn)
    except sqlite3.DatabaseError as err:
        raise BootstrapError(f"the database in this file can not be read ({err})") from err
    if version > SCHEMA_VERSION:
        raise BootstrapError(f"this file was made by a newer bdnex (schema v{version}, this one knows v{SCHEMA_VERSION}): update bdnex first")
    if version < 1 or not {"source_cache", "meta"} <= tables:
        raise BootstrapError(f"{DATABASE} in this file is not a bdnex database")


def _merge_database(path: str, library: Optional[Library], write: bool, found: Summary) -> None:
    """Add to ``found`` what the database at ``path`` brings to ``library`` (``None``: there is none yet), and with ``write`` bring it."""
    mine: dict[tuple[str, str], str] = {}
    listed: set[str] = set()
    if library is not None:
        mine = {(r[0], r[1]): r[2] for r in library.conn.execute("SELECT kind, url, fetched FROM source_cache WHERE source = ?", (SOURCE,))}
        listed = {r[0] for r in library.conn.execute("SELECT series_id FROM series_index WHERE source = ?", (SOURCE,))}
    had_list = any(kind == "sitemap" for kind, _ in mine)
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    sitemaps = 0

    def save(sql: str, rows: list[tuple]) -> None:
        if write and rows:
            with library.change():
                library.conn.executemany(sql, rows)
        rows.clear()

    with _theirs(path) as conn:
        upsert = """INSERT INTO source_cache(source, kind, url, content, fetched) VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(source, kind, url) DO UPDATE SET content = excluded.content, fetched = excluded.fetched
                    WHERE excluded.fetched > source_cache.fetched"""
        rows: list[tuple] = []
        for kind, url, fetched in conn.execute("SELECT kind, url, fetched FROM source_cache WHERE source = ?", (SOURCE,)).fetchall():
            if kind not in PAGES or not isinstance(url, str) or not isinstance(fetched, str) or (kind == "index" and had_list):
                continue  # (the parsed album list is rebuilt from the sitemaps: theirs is only right for a library that had none)
            fetched = min(fetched, now)  # a date in the future would win against every later download
            have = mine.get((kind, url))
            if have is not None and have >= fetched:
                continue
            content = conn.execute("SELECT content FROM source_cache WHERE source = ? AND kind = ? AND url = ?", (SOURCE, kind, url)).fetchone()[0]
            if not isinstance(content, bytes):
                continue
            if have is not None:
                found.newer += 1
            elif kind == "album":
                found.albums += 1
            elif kind == "series":
                found.series += 1
            sitemaps += kind == "sitemap"
            rows.append((SOURCE, kind, url, content, fetched))
            if len(rows) >= BATCH:
                save(upsert, rows)
        save(upsert, rows)

        tables = _tables(conn)
        if "series_index" in tables:
            for row in conn.execute("SELECT series_id, name, folded, url, country, letter FROM series_index WHERE source = ?", (SOURCE,)):
                if row[0] in listed or not all(isinstance(v, str) for v in row):
                    continue
                found.listed += 1
                rows.append((SOURCE, *row))
            save("INSERT OR IGNORE INTO series_index(source, series_id, name, folded, url, country, letter) VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
        if "bdtheque_pages" in tables and write:
            for url, content, fetched in conn.execute("SELECT url, content, fetched FROM bdtheque_pages"):
                if isinstance(url, str) and isinstance(content, bytes) and isinstance(fetched, str):
                    rows.append((url, content, min(fetched, now)))
            save("""INSERT INTO bdtheque_pages(url, content, fetched) VALUES (?, ?, ?)
                    ON CONFLICT(url) DO UPDATE SET content = excluded.content, fetched = excluded.fetched WHERE excluded.fetched > bdtheque_pages.fetched""", rows)
        count = conn.execute("SELECT value FROM meta WHERE key = 'sitemap_albums'").fetchone()

    if write:
        with library.change():
            theirs = int(count[0]) if count and str(count[0]).isdigit() else 0
            if theirs > int(library.get_meta("sitemap_albums") or 0):
                library.set_meta("sitemap_albums", str(theirs))
            if sitemaps:
                library.set_meta("sitemaps_at")  # files that were skipped before get another chance, as after `bdnex init`


def _cover(settings, name: str, read: Callable[[], bytes], write: bool, found: Summary) -> None:
    from bdnex.importer import covers

    parts = name.split("/")
    if len(parts) != 4 or parts[:2] != ["covers", SOURCE] or not COVER.fullmatch(parts[3]) or covers._safe(parts[2]) != parts[2]:
        return
    album, stem = parts[2], parts[3].rsplit(".", 1)[0]
    edition = stem[3:] if stem.startswith("ed-") else None
    here = (covers.find_edition_cover(settings.cover_path, SOURCE, album, edition) if edition is not None
            else covers.find_cover(settings.cover_path, SOURCE, album))
    if here:
        return
    if write:
        data = read()
        try:
            covers.check_cover_image(data)
        except covers.CoverError:
            found.refused += 1
            return
        if edition is not None:
            covers.save_edition_cover(settings.cover_path, SOURCE, album, edition, data)
        else:
            covers.save_cover(settings.cover_path, SOURCE, album, data)
    found.covers += 1


def load(settings, path, *, pretend: bool = False, say: Callable[[str], None] = print) -> Summary:
    """Bring what the file at ``path`` has into the library of ``settings``. ``pretend``: only count it, change nothing."""
    target = Path(settings.library_path)
    found = Summary()
    database_seen = False
    where = target.parent if target.parent.is_dir() else None  # the database is unpacked beside the library: that disk has to hold it anyway
    with tempfile.TemporaryDirectory(dir=where, prefix=".bdnex-bootstrap-") as work:
        try:
            with tarfile.open(os.path.expanduser(str(path)), mode="r|gz") as tar:
                for member in tar:
                    if not member.isfile():
                        continue  # links, folders, devices: nothing we want
                    if member.name == DATABASE and not database_seen:
                        need, free = member.size * (1 if pretend else 3), shutil.disk_usage(work).free
                        if need > free:
                            raise BootstrapError(f"not enough room: about {human_size(need)} is needed beside the library, {human_size(free)} is free")
                        say(f"Unpacking the database ({human_size(member.size)})…")
                        unpacked = os.path.join(work, DATABASE)
                        with open(unpacked, "wb") as out:
                            shutil.copyfileobj(tar.extractfile(member), out)
                        _check_database(unpacked)
                        database_seen = True
                        if pretend:
                            if target.exists():
                                with Library(target, readonly=True) as library:
                                    _merge_database(unpacked, library, False, found)
                            else:
                                _merge_database(unpacked, None, False, found)
                        else:
                            with Library.for_settings(settings) as library:
                                stats = library.stats()
                                if stats["albums"] or stats["files"]:
                                    found.backup = library.backup_to(f"{target}.before-bootstrap-{datetime.datetime.now():%Y%m%d-%H%M%S}")
                                    say(f"Your library is in use, so a copy was made first: {found.backup}")
                                say("Adding the album list and the pages…")
                                _merge_database(unpacked, library, True, found)
                    elif member.name.startswith("covers/") and member.size <= MAX_COVER:
                        if not database_seen:
                            break
                        _cover(settings, member.name, lambda: tar.extractfile(member).read(), not pretend, found)
        except (tarfile.TarError, EOFError, zlib.error, OSError) as err:
            if isinstance(err, OSError) and err.errno is not None:
                raise BootstrapError(str(err)) from err
            raise BootstrapError(f"the file can not be read to its end ({err}): is the download complete?") from err
        except sqlite3.DatabaseError as err:
            raise BootstrapError(f"the database in this file can not be read ({err})") from err
    if not database_seen:
        raise BootstrapError("this is not a file made by `bdnex export`: there is no bdnex.sqlite at its start")
    return found
