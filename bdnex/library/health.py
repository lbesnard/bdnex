"""What `bdnex check` and `bdnex duplicates` look at: the consistency of the library and the files it points to."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from bdnex import fileops
from bdnex.importer import covers
from bdnex.library.database import Library

TMP_SUFFIXES = (".bdnex-tmp", ".part")  # what an interrupted write or cover download leaves behind
OWN_TMP = (".bdnex-tmp",)  # in your collection only bdnex's own: a `.part` there may be a download of yours that is still going on
MOST_GONE = 0.5  # `--fix` forgets records of files that are gone only while less than this share of them is: more means a disk that is not mounted
SHOWN = 5  # examples listed per finding


@dataclass
class Finding:
    key: str
    problem: str                     # one line
    items: list[str] = field(default_factory=list)
    advice: str = ""
    fixable: bool = False            # `bdnex check --fix` can settle it
    data: Any = None                 # what `fix` needs (for `matches`: the paths to flag, with the reason)
    facet: str = ""                  # the web page's Library filter that lists exactly these files (``Group:value``), when there is one

    @property
    def group(self) -> str:
        return GROUP_OF.get(self.key, "other")


# The checks come in groups, so that the web page can run one at a time (the one that reads the disk takes a while on a big library).
# `bdnex check --only GROUP` does the same. A key that is not here is in no group and runs with all of them.
GROUPS = {
    "database": ("The database", "its own integrity check, the links between tables, the backups. Quick."),
    "files": ("The files on disk", "files that are gone, changed, damaged or linked to no album, comic files the library does not know, leftovers of "
                                    "an interrupted write. Looks at every file on the disk: slow on a big library."),
    "matches": ("Matches", "the matches that wait for your review or were confirmed but are still marked. Quick; the box below also weighs "
                           "every match against its album page (`bdnex check --matches`), which is slower."),
    "albums": ("Albums and series", "albums with no file, empty series, spare versions that stand alone. Quick."),
    "covers": ("Covers", "covers that are gone, covers bdnex did not make, the old layout. Looks at the covers folder."),
    "trash": ("Trash and undo", "trash records whose file is gone, undo entries that point nowhere. Quick."),
}
GROUP_OF = {
    "integrity": "database", "references": "database", "backup": "database",
    "missing": "files", "changed": "files", "damaged": "files", "unmatched": "files", "unimported": "files", "unimported-duplicate": "files", "unimported-skipped": "files",
    "leftovers": "files", "source-missing": "files",
    "matches": "matches", "review": "matches", "confirmed-flagged": "matches",
    "spare-orphans": "albums", "spare-editions": "albums", "albums-without-file": "albums", "empty-series": "albums", "album-address": "albums",
    "cover-missing": "covers", "cover-orphans": "covers", "cover-layout": "covers",
    "trash-dead": "trash", "undo-stale": "trash",
}


def doubtful_matches(library: Library, terms: list[str] | None = None) -> list[tuple[str, str, Any]]:
    """The matches that look wrong, weighed against their album's page: ``[(path, album label, evidence)]``.

    Offline, and no file is read. Files already flagged are left out, and so are albums whose page was not read (there
    is nothing to weigh them with). The folder is consulted too: an album of another series than most of its folder.
    """
    from bdnex.importer import confirm
    from bdnex.describe import label

    albums: dict[int, dict] = {}
    weighed = []
    for row in library.query(list(terms or []), files=True, light=True):
        file = library.get_file(row["path"])
        if file is None or file["album_id"] is None or file["review"]:
            continue
        album = albums.get(file["album_id"]) or albums.setdefault(file["album_id"], library.get_album(file["album_id"]))
        if album and not album["extra"].get("partial"):
            weighed.append((row["path"], album, file["embedded"] or None))
    outliers = confirm.folder_outliers([(path, album) for path, album, _ in weighed])
    judged = [(path, label(album), confirm.judge(path, album, embedded, outliers.get(path))) for path, album, embedded in weighed]
    return [entry for entry in judged if confirm.worth_a_look(entry[2])]


def _backup_findings(settings) -> list[Finding]:
    """The copies of the library file: none yet, the last try failed (a library that cannot be copied whole may be damaged), or the newest is old."""
    from bdnex.library import backup

    try:
        if not settings.backup.enabled or os.environ.get(backup.DISABLE_ENV) or not os.path.exists(str(settings.library_path)):
            return []
        info = backup.summary(settings)
    except Exception:  # a help, never a reason for `check` to stop
        return []
    if info["error"]:
        return [Finding("backup", "the last backup of the library failed", [info["error"]],
                        "the copies already kept are untouched. If it says the library cannot be copied whole, stop what writes to it and read "
                        "the guide (maintaining, Backups) before anything else")]
    if not info["count"]:
        return [Finding("backup", "the library has no backup", [info["folder"]],
                        "`bdnex backup` makes one now; `bdnex serve` and the first command that changes the library make them by themselves "
                        "(`backup.enabled`)")]
    if info["age_hours"] > settings.backup.keep_days * 24:
        return [Finding("backup", f"the newest backup of the library is {info['age_hours'] / 24:.0f} days old", [str(info["newest"])],
                        "`bdnex serve` makes a copy every `backup.every_hours` when the library changed; `bdnex backup` makes one now")]
    return []


def check(library: Library, settings, matches: bool = False, terms: list[str] | None = None, only: Any = None) -> list[Finding]:
    """Everything that looks wrong, most serious first. Reads the library and looks at the disk; changes nothing.

    ``matches`` also weighs every match against its album's page (:func:`doubtful_matches`): slower, so asked for.
    ``only``: the names of the groups to look at (:data:`GROUPS`); nothing else is read, so a quick group stays quick. None: all of them."""
    conn = library.conn
    found: list[Finding] = []
    wanted = set(GROUPS) if only is None else set(only)
    unknown = wanted - set(GROUPS)
    if unknown:
        raise ValueError(f"no such group of checks: {', '.join(sorted(unknown))} (they are {', '.join(GROUPS)})")
    if matches and "matches" in wanted:
        from bdnex.importer import confirm

        doubtful = doubtful_matches(library, terms)
        if doubtful:
            found.append(Finding(
                "matches", f"{len(doubtful)} match(es) look wrong", [line for path, name, ev in doubtful for line in (path, f"    {name}", f"    {ev.reason}")],
                "`bdnex check --matches --fix` flags them for `bdnex review`, which shows both covers; "
                "`bdnex candidates --low` lists the other albums each could be", fixable=True,
                data=[(path, confirm.review_reason(ev)) for path, _, ev in doubtful]))

    if "database" in wanted:
        integrity = [row[0] for row in conn.execute("PRAGMA integrity_check")]
        if integrity != ["ok"]:
            found.append(Finding("integrity", "the database file is damaged", integrity[:SHOWN],
                                 "restore a copy (`<library>.bak-v<N>` or your own backup)"))
        broken = [f"{row[0]}: row {row[1]} points to a missing row of {row[2]}" for row in conn.execute("PRAGMA foreign_key_check")]
        if broken:
            found.append(Finding("references", f"{len(broken)} link(s) between tables point nowhere", broken[:SHOWN]))
        found.extend(_backup_findings(settings))

    if "albums" in wanted:
        found.extend(_spare_findings(library))
    if wanted & {"files", "matches"}:
        found.extend(_file_findings(library, settings, wanted))
    if "albums" in wanted:
        found.extend(_album_findings(library))
    if "files" in wanted:
        found.extend(_source_findings(library))
    if "covers" in wanted:
        found.extend(_cover_findings(library, settings))
    if "trash" in wanted:
        found.extend(_trash_findings(library))
    if "files" in wanted:
        leftovers = _leftovers(settings, library)
        if leftovers:
            found.append(Finding("leftovers", f"{len(leftovers)} temporary file(s) left by an interrupted write", leftovers[:SHOWN],
                                 "safe to delete", fixable=True))
    return found


def _spare_findings(library: Library) -> list[Finding]:
    conn, found = library.conn, []
    orphans = library.orphan_spares()
    if orphans:
        with_album = [o for o in orphans if o["album_id"] is not None]
        found.append(Finding(
            "spare-orphans", f"{len(orphans)} file(s) are marked as spare versions but no other file holds their album",
            [o["path"] for o in orphans[:SHOWN]],
            "`bdnex move` would put each of them in the spare versions folder, though it is the only copy of its book (the main file of the album "
            "went away: it was linked elsewhere, unlinked or trashed). `bdnex check --fix` makes each one the main file of its album" +
            (f"; {len(orphans) - len(with_album)} have no album: link them first" if len(orphans) > len(with_album) else ""),
            fixable=bool(with_album), data=sorted({o["album_id"] for o in with_album})))

    from bdnex.library import editions

    another = [row["path"] for row in (library._file_row(r) for r in conn.execute("SELECT * FROM files WHERE spare = 1 AND edition IS NOT NULL"))
               if editions.is_another_book(library, row)]
    if another:
        found.append(Finding(
            "spare-editions", f"{len(another)} spare version(s) are another edition than the main file of their album", another[:SHOWN],
            "a different edition is another book, not a spare copy: `bdnex move` would put it in the spare versions folder. `bdnex check --fix` makes each "
            "one a main file (the edition goes in its name with `$edition` in `paths`)", fixable=True, data=another))
    return found


def _file_findings(library: Library, settings, wanted: set) -> list[Finding]:
    """The files: gone, changed, damaged, linked to no album, unknown to the library (group ``files``); the matches waiting for a look (``matches``)."""
    conn, found = library.conn, []
    rows = [library._file_row(r) for r in conn.execute("SELECT * FROM files")]
    if "files" in wanted:
        found.extend(_disk_findings(library, settings, rows))
    if "matches" in wanted:
        found.extend(_review_findings(library, rows))
    return found


def _disk_findings(library: Library, settings, rows: list[dict]) -> list[Finding]:
    found = []
    missing = [r["path"] for r in rows if not os.path.exists(r["path"])]
    if missing:
        found.append(Finding("missing", f"{len(missing)} file(s) are in the library but not on disk", missing[:SHOWN],
                             "`bdnex relocate --find <folder>` finds them if they were only moved or renamed"))
    gone = set(missing)
    changed = [r["path"] for r in rows if r["path"] not in gone and _changed(r)]
    if changed:
        found.append(Finding("changed", f"{len(changed)} file(s) changed on disk since they were recorded", changed[:SHOWN],
                             "`bdnex import --as-is --force <folder>` records them again"))
    damaged = [r["path"] for r in rows if r.get("corrupted") and r["path"] not in gone]
    if damaged:
        found.append(Finding("damaged", f"{len(damaged)} file(s) did not open cleanly when they were read", damaged[:SHOWN],
                             "`bdnex repair` rebuilds the ones that can be saved (the original goes to the trash); `bdnex ls --files corrupted:true` lists them all, "
                             "and so does the Library's \"Other: damaged\" filter", facet="Other:damaged"))
    unlinked = [r["path"] for r in rows if r["album_id"] is None]
    if unlinked:
        found.append(Finding("unmatched", f"{len(unlinked)} file(s) are in the library but linked to no album", unlinked[:SHOWN],
                             "no match was found yet, or you unlinked them: `bdnex import --select tagged:false` matches them, `bdnex ls --unmatched` lists them"))
    found.extend(_unimported_findings(library, _unimported(settings, {r["path"] for r in rows})))
    return found


def _review_findings(library: Library, rows: list[dict]) -> list[Finding]:
    conn, found = library.conn, []
    stale = [library._resolve(r[0]) for r in conn.execute(
        "SELECT f.path FROM files f WHERE f.review IS NOT NULL AND EXISTS (SELECT 1 FROM file_attrs x WHERE x.file_id = f.id "
        "AND x.key = 'checked' AND x.value != 'unlink')")]
    if stale:
        found.append(Finding("confirmed-flagged", f"{len(stale)} file(s) you already confirmed are still marked \"to review\"", stale[:SHOWN],
                             "that mark is what lists a file in the Review page; an older version set it again after you chose their album, so it is stale: `bdnex check --fix` takes it off",
                             fixable=True, data=stale))
    stale_set = set(stale)
    waiting = [r["path"] for r in rows if r.get("review") and r["path"] not in stale_set]
    if waiting:
        found.append(Finding("review", f"{len(waiting)} match(es) wait for a review", waiting[:SHOWN], "`bdnex review`"))
    return found


def _album_findings(library: Library) -> list[Finding]:
    conn, found = library.conn, []
    empty_rows = conn.execute("SELECT id, title FROM albums WHERE id NOT IN (SELECT album_id FROM files WHERE album_id IS NOT NULL)").fetchall()
    if empty_rows:
        # leftovers of a file linked to another album, or unlinked: the record stays. Those that hold nothing of yours (no hand edit, no mark,
        # no spare version hanging on them) can go: their pages stay cached, so a later import builds them again without the network
        removable = [row["id"] for row in empty_rows if library.album_is_unused(row["id"])]
        found.append(Finding("albums-without-file", f"{len(empty_rows)} album(s) are in the library but linked to no file", [row["title"] for row in empty_rows[:SHOWN]],
                             "left behind when a file was linked to another album or unlinked (the album record stays); harmless. "
                             f"`bdnex check --fix` forgets the {len(removable)} that hold nothing of yours (no hand edit, no mark); their pages stay cached"
                             if removable else "harmless: they hold something of yours (a hand edit, a mark), so `--fix` keeps them",
                             fixable=bool(removable), data=removable))
    series = [row["name"] for row in conn.execute(
        "SELECT name FROM series WHERE id NOT IN (SELECT series_id FROM albums WHERE series_id IS NOT NULL)")]
    if series:
        found.append(Finding("empty-series", f"{len(series)} series have no album", series[:SHOWN], fixable=True))

    wrong = library.wrong_album_addresses()
    if wrong:
        found.append(Finding("album-address", f"{len(wrong)} album(s) are stored under the address of another edition",
                             [f"{r['title']} ({r['source_id']})" for r in wrong[:SHOWN]],
                             "a file linked to the empty record of that other address looks unfetched; `--fix` gives the album its own address back "
                             "and moves the files to it", fixable=True))
    return found


def _source_findings(library: Library) -> list[Finding]:
    found = []
    gone_sources = [f"{alias}: {folder}" for alias, folder in library.roots.items() if not os.path.isdir(folder)]
    if gone_sources:
        found.append(Finding("source-missing", f"{len(gone_sources)} import source folder(s) do not exist", gone_sources[:SHOWN],
                             "the folder moved? `bdnex relocate OLD NEW`; or a disk that is not mounted"))
    return found


def _cover_findings(library: Library, settings) -> list[Finding]:
    conn, found = library.conn, []
    covers_dir = settings.cover_path
    kept = {row["cover_file"] for row in conn.execute("SELECT cover_file FROM albums WHERE cover_file IS NOT NULL")}
    lost = sorted(name for name in kept if not (covers_dir / name).exists())
    if lost:
        found.append(Finding("cover-missing", f"{len(lost)} album(s) point to a cover file that is gone", lost[:SHOWN],
                             "`bdnex import --fetch` downloads them again", fixable=True))
    if covers_dir.is_dir():
        # `<source>/<id>/cover.<ext>` is bdnex's own cache of a cover (also of an album that is not in the library: a candidate it compared, or a
        # reset): reused when needed, no news. What is not that was not made by bdnex.
        orphans = sorted(str(p.relative_to(covers_dir)) for p in covers_dir.rglob("*")
                         if p.is_file() and not p.name.endswith(TMP_SUFFIXES) and str(p.relative_to(covers_dir)) not in kept
                         and not _is_cached_cover(p.relative_to(covers_dir)))
        if orphans:
            found.append(Finding("cover-orphans", f"{len(orphans)} file(s) in the covers folder are not covers bdnex keeps", orphans[:SHOWN],
                                 "bdnex did not make them (a cover is `<source>/<id>/cover.jpg`): delete them by hand if unwanted"))

    flat = [str(p.relative_to(covers_dir)) for p in covers_dir.glob("*/*")
            if p.is_file() and p.suffix.lower() in covers.IMAGE_EXTENSIONS] if covers_dir.is_dir() else []
    if flat:
        found.append(Finding("cover-layout", f"{len(flat)} cover file(s) are in the old layout (one folder for all)",
                             flat[:SHOWN], "they are moved into a folder per album by the next import, or by `--fix`",
                             fixable=True))
    return found


def _trash_findings(library: Library) -> list[Finding]:
    found = []
    dead = [f"#{e['id']} {e['path']}" for e in library.trash_entries() if not Path(e["trash_path"]).exists()]
    if dead:
        found.append(Finding("trash-dead", f"{len(dead)} trash record(s) say a file was trashed, but it is not in the trash folder", dead[:SHOWN],
                             "usually records of another collection folder (a test copy): `bdnex check --fix` forgets the records, no file is touched", fixable=True))

    stale = _stale_operations(library)
    if stale:
        found.append(Finding("undo-stale", f"{len(stale)} undo journal entr(ies) point at files that are not there, at either path", [f"#{i}  {old}  ->  {new}" for i, old, new in stale[:SHOWN]],
                             "`bdnex undo` could not take them back (a library used with another collection folder, or files moved by hand); `--fix` forgets "
                             "them, no file is touched", fixable=True, data=[i for i, _, _ in stale]))
    return found


def _is_cached_cover(relative: Path) -> bool:
    """``<source>/<id>/cover.<picture extension>``: how bdnex stores a cover it downloaded (and the small pictures it keeps, see below)."""
    parts = relative.parts
    if parts and parts[0] in ("files", "thumbs"):  # the small pictures bdnex makes of files' first pages and of covers (`filecovers`, `thumbs`)
        return True
    return len(parts) == 3 and Path(parts[2]).stem == "cover" and relative.suffix.lower() in covers.IMAGE_EXTENSIONS


def _unimported_findings(library: Library, unimported: list[str]) -> list[Finding]:
    """Files on disk that the library has no row for, told apart by what the last import said about them: an import records only what it
    matched, so `--auto=all` leaves out the files it was not sure of (**skipped**) and a second copy of an album it already has (**duplicate**)."""
    if not unimported:
        return []
    last = library.last_imports()
    groups: dict[str, list[str]] = {"duplicate": [], "skipped": [], "never": []}
    for path in unimported:
        outcome = (last.get(path) or {}).get("outcome")
        groups["duplicate" if outcome == "duplicate" else "skipped" if outcome in ("skipped", "failed") else "never"].append(path)
    out = []
    if groups["duplicate"]:
        out.append(Finding("unimported-duplicate", f"{len(groups['duplicate'])} comic file(s) are on your disk but not in the library: a second copy of an album already linked to another file",
                           groups["duplicate"][:SHOWN],
                           "an import without `--auto=all` asks what to do with a duplicate (keep both as a spare version, replace, skip); `bdnex duplicates` shows the "
                           "pairs you have already; set `duplicates.action: keep_both` to keep every copy"))
    if groups["skipped"]:
        out.append(Finding("unimported-skipped", f"{len(groups['skipped'])} comic file(s) are on your disk but not in the library: an import skipped them (no match it was sure of) or failed on them",
                           groups["skipped"][:SHOWN],
                           "`bdnex import --skipped` goes through them again and asks; `bdnex import --as-is` records them without an album"))
    if groups["never"]:
        out.append(Finding("unimported", f"{len(groups['never'])} comic file(s) are on your disk but not in the library: no import has seen them",
                           groups["never"][:SHOWN], "`bdnex import --as-is` records them, `bdnex import` matches them"))
    return out


def _unimported(settings, known: set[str]) -> list[str]:
    """Comic files under ``collection_path`` that the library does not know (nothing when it is not set or not there)."""
    from bdnex.config import ConfigError
    from bdnex.library.scan import iter_comic_files

    try:
        root = settings.require_collection()
    except ConfigError:
        return []
    if not os.path.isdir(root):
        return []
    return sorted(path for path in iter_comic_files(str(root)) if os.path.abspath(path) not in known)


def _changed(row: dict[str, Any]) -> bool:
    try:
        stat = os.stat(row["path"])
    except OSError:
        return False
    return stat.st_size != row["size"]


def _leftovers(settings, library: Library) -> list[str]:
    roots = {settings.cover_path}
    if library.root:
        roots.add(Path(library.root))
    found: list[str] = []
    for root in roots:
        suffixes = TMP_SUFFIXES if root == settings.cover_path else OWN_TMP
        if root.is_dir():
            found.extend(str(p) for p in root.rglob("*") if p.is_file() and p.name.endswith(suffixes)
                         and not any(part.startswith(".") for part in p.relative_to(root).parts[:-1]))
    return sorted(found)


def _stale_operations(library: Library) -> list[tuple[int, str, str]]:
    """``[(id, old path, new path)]`` of the undo journal entries (not undone yet) whose files are at neither path: nothing is left to take back."""
    stale = []
    for row in library.conn.execute("SELECT id, old_path, new_path FROM operations WHERE undone = 0 ORDER BY id"):
        old, new = library._resolve(row["old_path"]), library._resolve(row["new_path"])
        if not os.path.exists(old) and not os.path.exists(new):
            stale.append((row["id"], row["old_path"], row["new_path"]))
    return stale


def _disk_is_there(library: Library) -> bool:
    """The collection is mounted: its folder exists and most of the files the library lists are on it (a sample of them). Records whose files
    are all missing mean something only then; without that evidence (a library that lists no file, files that are away too) they say that the
    disk is away, and nothing is forgotten."""
    if library.root and not Path(library.root).is_dir():
        return False
    sample = [row[0] for row in library.conn.execute("SELECT path FROM files ORDER BY RANDOM() LIMIT 200")]
    return bool(sample) and sum(os.path.exists(library._resolve(path)) for path in sample) >= len(sample) / 2


def _mostly_gone(gone: int, total: int) -> bool:
    """Most of what is recorded is not there: that is a disk that is not mounted (or a mistyped folder), not a few files lost."""
    return total >= 10 and gone > total * MOST_GONE


def fix(library: Library, settings, findings: list[Finding]) -> list[str]:
    """Settle the findings that are safe to settle. Returns what was done, in words."""
    done = []
    keys = {f.key for f in findings if f.fixable}
    if "spare-orphans" in keys:
        albums = [finding.data for finding in findings if finding.key == "spare-orphans"][0]
        with library.conn:
            promoted = [path for album in albums if (path := library.settle_spare(album))]
        done.append(f"made {len(promoted)} spare file(s) the main file of their album (they were alone: `bdnex move` no longer sends them to the spare versions folder)")
    if "spare-editions" in keys:
        paths = [finding.data for finding in findings if finding.key == "spare-editions"][0]
        with library.conn:
            for path in paths:
                library.set_file_fields(path, spare=0)
        done.append(f"made {len(paths)} spare version(s) that are another edition a main file (another book: `bdnex move` no longer sends them to the spare versions folder)")
    if "empty-series" in keys:
        done.append(f"removed {library.prune_orphan_series()} empty series")
    if "album-address" in keys:
        restored, merged = library.repair_album_addresses()
        done.append(f"gave {restored} album(s) their own address back and merged {merged} empty record(s) into them")
    if "cover-layout" in keys:
        done.append(f"moved {covers.migrate_flat_covers(library, settings.cover_path)} cover file(s) into a folder per album")
    if "cover-missing" in keys:
        count = library.conn.execute("SELECT cover_file FROM albums WHERE cover_file IS NOT NULL").fetchall()
        gone = [r[0] for r in count if not (settings.cover_path / r[0]).exists()]
        if not settings.cover_path.is_dir() or _mostly_gone(len(gone), len(count)):
            done.append(f"kept the {len(gone)} cover record(s) whose files are not found: {settings.cover_path} is missing or almost empty "
                        "(a disk that is not mounted?). Nothing was forgotten")
        else:
            with library.conn:
                for name in gone:
                    library.conn.execute("UPDATE albums SET cover_file = NULL WHERE cover_file = ?", (name,))
            done.append(f"forgot {len(gone)} cover file(s) that are gone (the next `import --fetch` downloads them)")
    if "undo-stale" in keys:
        ids = [finding.data for finding in findings if finding.key == "undo-stale"][0]
        if not _disk_is_there(library):
            done.append(f"kept the {len(ids)} undo journal entr(ies) whose files are not found: the collection folder is not there, or most of "
                        "your files are not (a disk that is not mounted?). Nothing was forgotten")
        else:
            with library.conn:
                library.conn.executemany("DELETE FROM operations WHERE id = ?", [(i,) for i in ids])
            done.append(f"forgot {len(ids)} undo journal entr(ies) whose files are not there (no file was touched)")
    if "albums-without-file" in keys:
        ids = [finding.data for finding in findings if finding.key == "albums-without-file"][0]
        if not _disk_is_there(library):  # no file of the library is found: a library that lists none, or a disk that is away, makes every album look unlinked
            done.append(f"kept the {len(ids)} album(s) no file is linked to: the files the library lists are not found on the disk (not mounted?), so this "
                        "says nothing about the albums. Nothing was forgotten")
        else:
            gone = sum(1 for album_id in ids if library.delete_album_if_unused(album_id))
            library.prune_orphan_series()
            done.append(f"forgot {gone} album(s) no file is linked to (nothing of yours was in them; a later import builds them again from the cached pages)")
    if "trash-dead" in keys:
        entries = library.trash_entries()
        dead = [e for e in entries if not Path(e["trash_path"]).exists()]
        # all of them gone is no sign of an unmounted disk when the library's own files are there: records of a test copy are really dead
        if (library.root and not Path(library.root).is_dir()) or (_mostly_gone(len(dead), len(entries)) and not _disk_is_there(library)):
            done.append(f"kept the {len(dead)} trash record(s) whose files are not found: {library.root} is not there, or almost nothing of "
                        "the trash is (a disk that is not mounted?). Nothing was removed, so `bdnex trash --restore` still has them")
        else:
            for entry in dead:
                library.delete_trash(entry["id"])
            done.append(f"removed {len(dead)} dead trash record(s)")
    if "confirmed-flagged" in keys:
        paths = [finding.data for finding in findings if finding.key == "confirmed-flagged"][0]
        for path in paths:
            library.clear_review(path)
        done.append(f"took the review flag off {len(paths)} file(s) you had confirmed")
    if "matches" in keys:
        flagged = [finding.data for finding in findings if finding.key == "matches"][0]
        for path, reason in flagged:
            library.flag_review(path, reason)
        done.append(f"flagged {len(flagged)} match(es) for `bdnex review`")
    if "leftovers" in keys:
        files = _leftovers(settings, library)
        for path in files:
            fileops.delete(path)
        done.append(f"deleted {len(files)} temporary file(s)")
    return done


# --------------------------------------------------------------------------- duplicates
def duplicates(library: Library, compute_covers: bool = False, progress=None, workers: int = 1, fit_memory: bool = False) -> list[dict[str, Any]]:
    """Groups of files that look like the same book: ``{"why": ..., "files": [rows]}``.

    * ``identical``: the same bytes (checksum) at several paths;
    * ``album``: several files linked to one album that are not marked as spare versions;
    * ``cover``: the first pages look alike (perceptual hash). Only the hashes the library already knows are used,
      unless ``compute_covers``: then the missing ones are worked out (the first page of every file is read).
    """
    # only what the groups and the report need: `SELECT *` would parse every file's embedded-metadata JSON for nothing
    rows = [library._file_row(r) for r in library.conn.execute(
        "SELECT id, path, album_id, md5, size, format, page_count, spare, cover_hash, edition FROM files")]
    if compute_covers:
        missing = [row for row in rows if not row.get("cover_hash") and os.path.exists(row["path"])]
        from bdnex.parallel import map_ordered, workers_for

        if fit_memory and workers > 1:  # (not for a number you set) a first page is decoded and its file may be read whole: the biggest one counts
            workers = min(workers, workers_for(0, max((row.get("size") or 0 for row in missing), default=0)))

        # the first page of each file is read in several processes at once; the library is written here, in order
        hashes = map_ordered(lambda row: covers.path_cover_hash(row["path"], row["format"]), missing, workers)
        stored: list[tuple[str, str]] = []

        def flush() -> None:  # a commit per file would be one disk sync each: a few hundred at a time
            if stored:
                with library.conn:
                    library.conn.executemany("UPDATE files SET cover_hash = ? WHERE path = ?", stored)
                stored.clear()

        for number, (row, value) in enumerate(hashes, start=1):
            if progress:
                progress(f"[{number}/{len(missing)}] {os.path.basename(row['path'])}")
            if isinstance(value, Exception) or value is None:
                continue
            row["cover_hash"] = covers.format_hash(value)
            stored.append((row["cover_hash"], library._store(row["path"])))
            if len(stored) >= 200:
                flush()
        flush()
    groups: list[dict[str, Any]] = []
    seen: set[frozenset] = set()

    def add(why: str, files: list[dict[str, Any]]) -> None:
        key = frozenset(f["path"] for f in files)
        if len(files) > 1 and not any(key <= done for done in seen):
            seen.add(key)
            groups.append({"why": why, "files": sorted(files, key=lambda f: f["path"])})

    by_md5: dict[str, list] = {}
    for row in rows:
        by_md5.setdefault(row["md5"], []).append(row)
    for files in by_md5.values():
        add("identical content", files)

    by_album: dict[int, list] = {}
    for row in rows:
        if row["album_id"] is not None and not row["spare"]:
            by_album.setdefault(row["album_id"], []).append(row)
    for files in by_album.values():
        add("same album", files)

    # a spare version has its album's cover by design, and a flat page (blank, white) has the same hash as every other flat page
    hashed = [(covers.parse_hash(row["cover_hash"]), row) for row in rows if row.get("cover_hash") and not row["spare"]]
    hashed = [(value, row) for value, row in hashed if not flat_hash(value)]
    for near in similar_covers(hashed):
        add("similar cover", near)
    return groups


flat_hash = covers.flat_hash  # (it lives with the hash it judges)


def similar_covers(hashed: list[tuple[int, dict[str, Any]]]) -> list[list[dict[str, Any]]]:
    """Groups of rows whose hashes are within ``covers.SAME_COVER_DISTANCE`` bits of the first of the group (in the order of
    ``hashed``). Two hashes that differ by at most D bits are equal in at least one of D + 1 blocks of their bits, so only
    the rows sharing a block are compared (the same groups as comparing every pair, a few times faster)."""
    distance = covers.SAME_COVER_DISTANCE
    blocks = distance + 1
    width = 64 // blocks + 1
    mask = (1 << width) - 1
    buckets: list[dict[int, list[int]]] = [{} for _ in range(blocks)]
    for index, (value, _) in enumerate(hashed):
        for block in range(blocks):
            buckets[block].setdefault((value >> (block * width)) & mask, []).append(index)
    used = bytearray(len(hashed))
    found = []
    for index, (value, row) in enumerate(hashed):
        if used[index]:
            continue
        candidates: set[int] = set()
        for block in range(blocks):
            candidates.update(buckets[block][(value >> (block * width)) & mask])
        near = sorted(j for j in candidates if j > index and not used[j] and (value ^ hashed[j][0]).bit_count() <= distance)
        if near:
            used[index] = 1
            for j in near:
                used[j] = 1
            found.append([row] + [hashed[j][1] for j in near])
    return found
