"""A bootstrap to give to someone else: what bdnex downloaded about albums, and nothing about the collection that downloaded it.

Everything here is chosen by name. The database is a new, empty one into which the listed rows are copied, so a table, a kind of page or a
setting added later stays out until someone decides it can be shared (and no deleted row is left behind in the file, as it could be in a
copy that was emptied). The same for the covers: the covers folder also holds pictures of the pages of the user's own files.
"""

from __future__ import annotations

import io
import os
import re
import sqlite3
import tarfile
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import quote

from bdnex import fileops
from bdnex.formatting import human_size
from bdnex.library.database import Library

SOURCE = "bedetheque"
PAGES = ("sitemap", "index", "letter", "series", "album")  # kinds of `source_cache` of SOURCE: the album list and the public pages
TABLES = (  # (table, columns, which rows)
    ("source_cache", "source, kind, url, content, fetched", f"source = '{SOURCE}' AND kind IN {PAGES}"),
    ("series_index", "source, series_id, name, folded, url, country, letter", f"source = '{SOURCE}'"),
    ("bdtheque_pages", "url, content, fetched", "1"),
    ("meta", "key, value", "key IN ('sitemaps_at', 'sitemap_albums')"),
)
COVER = re.compile(r"(cover|ed-[A-Za-z0-9._-]+)\.(jpg|png|webp|gif)")  # what `covers.save_cover` and `save_edition_cover` write
DATABASE = "bdnex.sqlite"
README = """\
A bootstrap for bdnex (https://github.com/lbesnard/bdnex): the album list, album and series pages{covers} already downloaded, so that
importing comics does not need to fetch them. There is nobody's collection in it.

To start from it, on a bdnex that has no library yet:
  1. put bdnex.sqlite where your library file goes (`library` in the configuration; in Docker: the /data volume)
  2. put what is in covers/ into your covers folder (`cover.dir`; in Docker: the /covers volume)
  3. import your comics as usual

Never put it in place of a library you already use: it would replace it.
"""


def _anonymous(entry: tarfile.TarInfo) -> tarfile.TarInfo:
    """A tar records who owns each file, by name: that is the user's login, and nobody else's business."""
    entry.uid = entry.gid = 0
    entry.uname = entry.gname = ""
    entry.mode = 0o644
    return entry


@dataclass
class Summary:
    albums: int
    series: int
    covers: int
    cover_bytes: int


def cover_files(settings) -> list[Path]:
    folder = Path(settings.cover_path) / SOURCE
    if not folder.is_dir():
        return []
    return sorted(f for album in folder.iterdir() if album.is_dir() and not album.is_symlink()
                  for f in album.iterdir() if COVER.fullmatch(f.name) and f.is_file() and not f.is_symlink())


def look(settings, covers: bool = True) -> Summary:
    """What an export would hold. Reads only."""
    with Library(settings.library_path, readonly=True) as library:
        counts = dict(library.conn.execute("SELECT kind, COUNT(*) FROM source_cache WHERE source = ? GROUP BY kind", (SOURCE,)).fetchall())
    files = cover_files(settings) if covers else []
    return Summary(counts.get("album", 0), counts.get("series", 0), len(files), sum(f.stat().st_size for f in files))


def _database(source: str, target: str) -> None:
    Library(target, wal=False).close()  # a new library of this version, empty
    conn = sqlite3.connect(f"file:{quote(target)}", uri=True, timeout=30)
    try:
        conn.execute("ATTACH DATABASE ? AS mine", (f"file:{quote(os.path.abspath(source))}?mode=ro",))
        with conn:  # one transaction: one consistent state of the library, even while something writes to it
            for table, columns, which in TABLES:
                conn.execute(f"INSERT OR REPLACE INTO main.{table} ({columns}) SELECT {columns} FROM mine.{table} WHERE {which}")
    finally:
        conn.close()


def write(settings, dest, *, covers: bool = True, say: Callable[[str], None] = print) -> None:
    """Make the .tar.gz at ``dest``. The library and the covers are only read; nothing is written over."""
    source = os.path.abspath(os.path.expanduser(str(settings.library_path)))
    files = cover_files(settings) if covers else []

    def make(tmp: str) -> None:
        with tempfile.TemporaryDirectory(dir=os.path.dirname(tmp), prefix=".bdnex-export-") as work:
            say("Copying the album list and the pages…")
            database = os.path.join(work, DATABASE)
            _database(source, database)
            say(f"Compressing the database ({human_size(os.path.getsize(database))})…")
            with open(tmp, "wb") as raw, tarfile.open(fileobj=raw, mode="w:gz", compresslevel=1) as out:  # (no name in the gzip header; pages and pictures are compressed already)
                readme = README.format(covers=" and covers" if files else "").encode()
                entry = _anonymous(tarfile.TarInfo("README.txt"))
                entry.size, entry.mtime = len(readme), int(time.time())
                out.addfile(entry, io.BytesIO(readme))
                out.add(database, DATABASE, filter=_anonymous)
                if files:
                    say(f"Adding {len(files)} covers…")
                for f in files:
                    out.add(f, f"covers/{SOURCE}/{f.parent.name}/{f.name}", recursive=False, filter=_anonymous)

    fileops.build(dest, make, settings=settings)
