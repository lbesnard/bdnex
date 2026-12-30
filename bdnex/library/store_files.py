"""Files: registering them, those without an album or moved, spare versions, the trash and the record of moves.

A part of :class:`~bdnex.library.database.Library` (the only class that uses it)."""

from __future__ import annotations

import json
import os
from typing import Any, Iterable, Optional

from bdnex.library.common import LibraryRootError, analyse_file
from bdnex.library.hashing import file_md5
from bdnex.library.query import fold
from bdnex.library.scan import iter_comic_files

class FilesStore:
    """Files: registering them, those without an album or moved, spare versions, the trash and the record of moves."""

    # ----------------------------------------------------------------- files
    def add_file(self, path, album_id: Optional[int] = None, original_name: Optional[str] = None) -> int:
        """Inspect, hash and register a file (update it if the path is known). ``original_name``: what it was called before it got to
        ``path``, when that differs; only a file that is new to the library takes it."""
        info, md5 = analyse_file(path)
        return self.add_analysed(info, md5, album_id, original_name)

    def record_unmatched(self, path) -> bool:
        """A file an import looked at and did not link (skipped, a duplicate, failed) still belongs in the library, with no album, so that it shows
        where you look to finish the job (the Library, ``ls --unmatched``) and ``check`` does not call it unknown. Only a file of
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
            new = self._is_new(path)
            self.conn.execute(
                "INSERT INTO files(path, album_id, md5, size, format, mtime, original_name) VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(path) DO NOTHING",
                (self._store(path), album_id, f"unread:{self._store(path)}", stat.st_size,
                 os.path.splitext(str(path))[1].lstrip(".").lower() or "unknown", stat.st_mtime, os.path.basename(str(path))))
            return self._recorded(path, new)

    def _is_new(self, path) -> bool:
        return self.conn.execute("SELECT 1 FROM files WHERE path = ?", (self._store(path),)).fetchone() is None

    def _recorded(self, path, new: bool) -> int:
        """The number of the file just written at ``path``; one that is ``new`` takes what an import logged there before it was recorded."""
        file_id = self.conn.execute("SELECT id FROM files WHERE path = ?", (self._store(path),)).fetchone()["id"]
        if new:
            self._own_imports(file_id, self._store(path))
        return file_id

    def add_analysed(self, info, md5: str, album_id: Optional[int] = None, original_name: Optional[str] = None) -> int:
        """Register a file that was already inspected and hashed (see :func:`analyse_file`)."""
        with self.conn:
            new = self._is_new(info.path)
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
            return self._recorded(info.path, new)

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
            if before is not None and before["album_id"] != album_id:  # what a language model said was about the album it had
                self.conn.execute("DELETE FROM file_attrs WHERE (key IN ('ai_matched', 'ai_suggests') OR (key = 'ai_asked' AND ? IS NOT NULL)) AND file_id = (SELECT id FROM files WHERE path = ?)",
                                  (album_id, stored))  # (you unlinked what it chose: it would only say the same again, so it is not asked again)
            if before is not None and before["album_id"] is not None and before["album_id"] != album_id:
                self.settle_spare(before["album_id"])  # the file left its album: if it was the main one, a spare version takes its place

    def remove_file(self, path) -> None:
        stored = self._store(path)
        with self.conn:
            before = self.conn.execute("SELECT album_id FROM files WHERE path = ?", (stored,)).fetchone()
            self.conn.execute("DELETE FROM files WHERE path = ?", (stored,))
            if before is not None and before["album_id"] is not None:
                self.settle_spare(before["album_id"])

    def stored_paths(self) -> list[str]:
        """The path of every file as it is stored: relative to the collection for the files in it."""
        return [row[0] for row in self.conn.execute("SELECT path FROM files")]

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


    # ------------------------------------------- files without an album, moved files
    def files_since(self, when: float) -> list[int]:
        """The numbers of the files recorded, or decided about by an import, since ``when`` (seconds, as ``time.time()``). (Both: a skipped file put in the holding folder is a
        new row, while its log line keeps the path it had in the import folder.)"""
        return [row[0] for row in self.conn.execute(
            "SELECT id FROM files WHERE checked >= datetime(?1, 'unixepoch') UNION "
            "SELECT l.file_id FROM import_log l WHERE l.file_id IS NOT NULL AND l.at >= datetime(?1, 'unixepoch') ORDER BY 1", (int(when),))]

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

    def mark_corrupted(self, path) -> None:
        """Say a file is damaged: something read it later than the import and found its archive bad (a page failing its checksum). `bdnex update` or a
        repair reads it again and sets the flag as it finds it."""
        with self.conn:
            self.conn.execute("UPDATE files SET corrupted = 1 WHERE path = ?", (self._store(path),))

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
                  size: Optional[int] = None, fmt: Optional[str] = None, import_id: Optional[int] = None) -> int:
        """Record a file that was moved to the trash (``trash_path`` is where it is now; ``import_id``: its newest import-log line)."""
        with self.conn:
            return self.conn.execute(
                "INSERT INTO trash(path, trash_path, album_id, md5, size, format, reason, import_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (self._store(path), self._store(trash_path), album_id, md5, size, fmt, reason, import_id)).lastrowid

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

    def made_from_trashed(self, entries: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
        """For the trash entries that hold the original of a conversion or a repair, the file that was made from it now: ``{trash id: file row}``.
        An entry with no answer (a plain trashing, or a file that is gone or cannot be told from its album's others) is not in the result.

        Found by the undo journal first (it knows the new path of a conversion), then, when the file has been moved since, by the album's CBZ file of
        that name, or the album's only CBZ. A file repaired in place is the file at the same path."""
        journal = {row[0]: row[1] for row in self.conn.execute("SELECT trash_id, new_path FROM operations WHERE trash_id IS NOT NULL")}
        made: dict[int, dict[str, Any]] = {}
        for entry in entries:
            reason = entry.get("reason") or ""
            if reason.startswith("damaged original, repaired in place"):
                row = self.get_file(entry["path"])
            elif reason.startswith(("converted to ", "repaired as ")):
                row = self.get_file(self._resolve(journal[entry["id"]])) if entry["id"] in journal else None
                if row is None and entry.get("album_id") is not None:
                    name = reason.split(" ", 2)[2] if reason.startswith("converted to ") else reason.removeprefix("repaired as ")
                    cbz = [r for r in self.files_for_album(entry["album_id"]) if r["format"] == "cbz"]
                    named = [r for r in cbz if os.path.basename(r["path"]) == name]
                    row = named[0] if named else cbz[0] if len(cbz) == 1 else None
            else:
                continue
            if row is not None and row.get("size"):
                made[entry["id"]] = row
        return made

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
