"""Series and albums: adding what a source says, edits made by hand, your own marks.

A part of :class:`~bdnex.library.database.Library` (the only class that uses it)."""

from __future__ import annotations

import dataclasses
import datetime
import json
import os
import re
from typing import Any, Iterable, Optional

from bdnex.library.models import AlbumInfo, LEGACY_ROLES, SeriesInfo
from bdnex.library.query import fold
from bdnex.library.series_list import special_kinds

SERIES_FACTS = ("status", "genres", "origin", "language")  # what the head of a series page says, kept in `series.extra` (`parser.series_facts`)


class AlbumsStore:
    """Series and albums: adding what a source says, edits made by hand, your own marks."""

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
            if row:
                self._status_changed(info, json.loads(row["extra"]).get("status"), extra.get("status"))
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

    def _status_changed(self, series: SeriesInfo, before: Optional[str], now: Optional[str]) -> None:
        """A status is sent to Komga: its albums are out of date there when it changes (no trigger sees it, it is in ``extra``)."""
        if before != now:
            self.conn.execute("UPDATE albums SET changed_at = strftime('%Y-%m-%d %H:%M:%f', 'now') WHERE series_id = (SELECT id FROM series WHERE source = ? AND source_id = ?)",
                              (series.source, series.source_id))

    def store_series_facts(self, series_id: int, facts: dict[str, Any]) -> None:
        """Keep what the head of a series page says (:data:`SERIES_FACTS`); a fact that is not in ``facts`` goes."""
        row = self.conn.execute("SELECT source, source_id, name, extra FROM series WHERE id = ?", (series_id,)).fetchone()
        old = json.loads(row["extra"])
        extra = {**{k: v for k, v in old.items() if k not in SERIES_FACTS}, **{k: facts[k] for k in SERIES_FACTS if facts.get(k)}}
        if extra != old:
            self.conn.execute("UPDATE series SET extra = ? WHERE id = ?", (json.dumps(extra, ensure_ascii=False, default=str, sort_keys=True), series_id))
            self._status_changed(SeriesInfo(row["source"], row["source_id"], row["name"]), old.get("status"), extra.get("status"))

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
            if info.series and info.series.source == "manual":
                self._follow_the_site(series_id)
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
        changes: dict[str, Any] = {key: edits[key] for key in AlbumsStore.EDIT_SCALARS if key in edits}
        if edits.get("kind") == "oneshot":  # made a one-shot by hand: the site's series does not come back with a re-read
            changes["series"] = None
        elif edits.get("kind") == "series" and edits.get("assigned") and edits.get("series"):  # put in a series of its own by hand
            changes["series"] = SeriesInfo(edits.get("assigned_source") or "manual", edits["assigned"], edits["series"])
            site = info.site_series or (info.series.url if info.series is not None and info.series.source != "manual" else None)
            if site:
                info = dataclasses.replace(info, extra={**info.extra, "site_series": site})  # see `_site_of_own_series`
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

    # A series of your own (`assign_series`) is your name over a series of the site: each of its albums remembers which (`extra.site_series`, the address).
    def _store_site_series(self, album_id: int, url: str) -> None:
        self.conn.execute("UPDATE albums SET extra = json_set(extra, '$.site_series', ?) WHERE id = ?", (url, album_id))

    def _site_of_own_series(self, series_id: int, addresses: Optional[dict[int, str]] = None) -> tuple[Optional[str], dict[str, Any]]:
        """The address and the facts (``summary``, :data:`SERIES_FACTS`) a series of your own takes from the site: those of the series its albums come from. When they come from several, the
        one that has the name you gave; ``(None, {})`` when none has (no one text is right for all). ``addresses``: by album id, those not noted yet."""
        found, named = set(), set()
        for row in self.conn.execute("""SELECT a.id, s.name, json_extract(a.extra, '$.site_series') AS site, json_extract(a.extra, '$."Série"') AS site_name
                                        FROM albums a JOIN series s ON s.id = a.series_id WHERE a.series_id = ?""", (series_id,)):
            url = row["site"] or (addresses or {}).get(row["id"])
            if url:
                found.add(url)
                if fold(str(row["site_name"] or "")) == fold(row["name"]):
                    named.add(url)
        found = found if len(found) == 1 else named
        if len(found) != 1:
            return None, {}
        url = found.pop()
        return url, self._facts_at(url)

    def _site_series_on_page(self, album_url: Optional[str]) -> Optional[str]:
        """The address of the series the stored page of an album gives it (``None``: no page, or no series). An album with no number is a one-shot for bdnex
        and has none in the library, yet its page names one."""
        from bdnex.importer.bedetheque.parser import build_album_info, parse_album_page

        page = self.cache_get("bedetheque", "album", album_url) if album_url else None
        if not page:
            return None
        fields, href = parse_album_page(page.decode("utf-8", "replace") if isinstance(page, bytes) else page, album_url)
        return build_album_info(fields, href).site_series if len(fields) > 1 else None  # (one: a page with no album in it)

    def _facts_at(self, url: str) -> dict[str, Any]:
        """What is known of the series at this address: its stored page says it, else a series of the library that has this address."""
        from bdnex.importer.bedetheque.parser import series_facts

        page = self.cache_get("bedetheque", "series", url)
        if page:
            return series_facts(page.decode("utf-8", "replace") if isinstance(page, bytes) else page)
        row = self.conn.execute("SELECT summary, extra FROM series WHERE url = ? ORDER BY summary IS NULL", (url,)).fetchone()
        return {"summary": row["summary"], **{k: v for k, v in json.loads(row["extra"]).items() if k in SERIES_FACTS}} if row else {}

    def _follow_the_site(self, series_id: Optional[int]) -> None:
        """Give a series of your own the address, summary and facts of :meth:`_site_of_own_series` (nothing for a series of the site, or one that is gone)."""
        if self.conn.execute("SELECT 1 FROM series WHERE id = ? AND source = 'manual'", (series_id,)).fetchone():
            url, facts = self._site_of_own_series(series_id)
            self.conn.execute("UPDATE series SET url = ?, summary = ? WHERE id = ?", (url, facts.get("summary"), series_id))
            self.store_series_facts(series_id, facts)

    def _series_to_join(self, album_id: int) -> Optional[dict[str, Any]]:
        """The site's series of the library that has the name of the series of your own this album is in, when it is the same one: a name alone is not enough
        (`Deep` and `Deep (Mathieu)`, called `Deep` by hand, are two). It stays apart when its page names another series and they have no author in common; an album written by hand has no
        page to say otherwise. Of several, the one the page names, then the one with the most albums. ``None``: the album stays where it is."""
        album = self.conn.execute("""SELECT a.url, json_extract(a.extra, '$.site_series') AS site, s.name FROM albums a JOIN series s ON s.id = a.series_id
                                     WHERE a.id = ? AND s.source = 'manual'""", (album_id,)).fetchone()
        same = self.conn.execute("""SELECT s.id, s.source, s.source_id, s.name, s.url, (SELECT COUNT(*) FROM albums a WHERE a.series_id = s.id) AS albums
                                    FROM series s WHERE s.source != 'manual' AND fold(s.name) = ? ORDER BY albums DESC, s.id""", (fold(album["name"]),)).fetchall() if album else []
        same = [row for row in same if row["albums"]]
        if not same:
            return None
        site = album["site"] or self._site_series_on_page(album["url"])
        mine = {r[0] for r in self.conn.execute("SELECT person_id FROM album_credits WHERE album_id = ?", (album_id,))}
        for row in sorted(same, key=lambda row: not (site and row["url"] == site)):  # (a stable sort: the others keep their order)
            theirs = {r[0] for r in self.conn.execute("SELECT c.person_id FROM album_credits c JOIN albums a ON a.id = c.album_id WHERE a.series_id = ?", (row["id"],))}
            if not site or row["url"] == site or mine & theirs:
                return dict(row)
        return None

    def join_same_series(self, album_id: int) -> bool:
        """Move an album from a series of your own to the site's series of the same name (:meth:`_series_to_join`), so that one series is not two in the
        library. Kept across re-imports. Returns whether it moved."""
        series = self._series_to_join(album_id)
        if series is None:
            return False
        before = self.series_id_of(album_id)
        with self.conn:
            self.conn.execute("UPDATE albums SET series_id = ? WHERE id = ?", (series["id"], album_id))
            edits = self._edits_of(album_id)
            if edits.get("assigned"):
                self._store_edits(album_id, {**edits, "series": series["name"], "assigned": series["source_id"], "assigned_source": series["source"]})
            self._follow_the_site(before)
        self.delete_series_if_unused(before)
        return True

    def _rename_series(self, album: dict[str, Any], name: str) -> None:
        series_id = self.conn.execute("SELECT series_id FROM albums WHERE id = ?", (album["id"],)).fetchone()[0]
        row = self.conn.execute("SELECT extra FROM series WHERE id = ?", (series_id,)).fetchone()
        extra = {**json.loads(row["extra"]), "renamed": name}  # remembered on the series itself: see add_series
        self.conn.execute("UPDATE series SET name = ?, extra = ? WHERE id = ?", (name, json.dumps(extra, ensure_ascii=False), series_id))
        for row in self.conn.execute("SELECT id FROM albums WHERE series_id = ?", (series_id,)).fetchall():
            self._store_edits(row["id"], {**self._edits_of(row["id"]), "series": name})

    def assign_series(self, album_id: int, name: str) -> None:
        """Put an album in the series called ``name`` (a one-shot becomes a series album; an album of another series moves). The series is
        one of your own, shared by every album given the same name, and the change survives a re-import like any hand edit. It keeps the
        address and summary of the site's series its albums come from (:meth:`_site_of_own_series`). When the library already has that series from the
        site, the album joins it instead (:meth:`join_same_series`). Only this album moves: the others of its old series stay
        (``edit --set series=`` is what renames a whole series)."""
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
        row = self.conn.execute("SELECT url FROM series WHERE id = ? AND source != ?", (before, MANUAL)).fetchone()
        site = (row["url"] if row else None) or album["extra"].get("site_series") or self._site_series_on_page(album["url"])
        series_id = self.add_series(SeriesInfo(MANUAL, key, name))
        with self.conn:
            self.conn.execute("UPDATE albums SET kind = 'series', series_id = ? WHERE id = ?", (series_id, album_id))
            edits = {**self._edits_of(album_id), "kind": "series", "series": name, "assigned": key}
            edits.pop("assigned_source", None)
            self._store_edits(album_id, edits)
            if site:
                self._store_site_series(album_id, site)
            self._follow_the_site(series_id)
            self._follow_the_site(before)
        if before != series_id:
            self.delete_series_if_unused(before)
        self.join_same_series(album_id)

    def make_oneshot(self, album_id: int) -> None:
        """Make an album a one-shot (it leaves its series); kept across re-imports."""
        if self.get_album(album_id) is None:
            raise KeyError(f"no album {album_id}")
        before = self.series_id_of(album_id)
        with self.conn:
            self.conn.execute("UPDATE albums SET kind = 'oneshot', series_id = NULL WHERE id = ?", (album_id,))
            edits = {k: v for k, v in self._edits_of(album_id).items() if k not in ("series", "assigned", "assigned_source")}
            self._store_edits(album_id, {**edits, "kind": "oneshot"})
            self._follow_the_site(before)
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
                           genres=info.genres or old["genres"], extra=extra, site_series=info.site_series,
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
        if new.series:
            row = self.conn.execute("SELECT id, url, summary, extra FROM series WHERE source = ? AND source_id = ?", (new.series.source, new.series.source_id)).fetchone()
            had = {**json.loads(row["extra"]), "summary": row["summary"]} if row else {}
            facts = {**new.series.extra, "summary": new.series.summary}
            if row and new.series.source == "manual":  # a series of your own: what the site says, under your name
                url, facts = self._site_of_own_series(row["id"])
                if url != row["url"]:
                    changes.append(f"series address: {row['url']!r} -> {url!r}")
            for key in ("summary", *SERIES_FACTS):  # a record without one erases nothing (`add_series`), so it is no change
                if facts.get(key) and facts[key] != had.get(key):
                    changes.append(f"series {key}: {had.get(key)!r} -> {facts[key]!r}")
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
                self.conn.execute("DELETE FROM file_attrs WHERE file_id = ? AND key = 'ai_suggests'", (target_id,))  # (nor for an answer to what the AI suggests)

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
