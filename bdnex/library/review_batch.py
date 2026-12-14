"""Check the doubtful matches a batch at a time, and remember each decision as it is made.

The batch is the next ``size`` files that need a look and have not been checked: a match something contradicts or nothing
confirms (``bdnex review --auto``'s verdicts, offline), and, when asked, the files that have no album. A decision is
written to the library at once (a ``checked`` mark, the flag, the link), so stopping at any moment loses nothing and the
next call continues with the files not checked yet.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Optional

from bdnex.library import Library
from bdnex.library.recheck import UNCONFIRMED, WRONG, _cover_against_saved, weak_matches

CHECKED = "checked"  # the mark: keep | unlink | other:ID | leave
ACTIONS = ("keep", "unlink", "other", "leave")


@dataclass
class Row:
    path: str
    folder: str  # the last two folders of the path: they often say the series, the collection or the language
    album: Optional[str]  # what the file is linked to now (``None``: no album)
    album_id: Optional[int]
    album_url: Optional[str]
    score: Optional[float]  # the match score of the import that linked it
    cover: Optional[float]  # the cover match with the album's saved cover (0-100), when it could be told
    kind: str  # ``wrong`` | ``unconfirmed`` | ``unmatched`` | ``ok`` (nothing says it is doubtful: shown with ``everything``)
    why: list[str] = field(default_factory=list)  # what contradicts it, what confirms it, what is missing
    file_id: Optional[int] = None
    status: str = ""  # what was decided in this session: ``keep``, ``unlinked``, ``linked``, ``left``, ``skipped``
    message: str = ""  # what happened when it was decided (a refusal, for one)
    busy: bool = False  # a link is being made for it (the screen waits)
    busy_what: str = ""  # what it is waiting for, when it is not the link itself (``fetching the page``)
    link_id: int = 0  # bumped by every decision: the answer of a background job of an older one is ignored
    pending: bool = False  # linked at once; its page and cover are still to come
    queued_at: float = 0.0  # when it was queued (the state column counts the seconds)
    started_at: float = 0.0  # when its page and cover started to be fetched (0: still waiting for the ones before)
    facts: str = ""  # what the album says (year, credits, pages) next to what the file is: to judge a match by eye
    previous: str = ""  # an earlier decision (the ``checked`` mark), shown when files already checked are asked for again
    dest: str = ""  # where `bdnex move` would put the file, relative to the collection (``""``: no album, or not worked out)
    album_kind: str = ""  # ``series`` | ``oneshot`` ("" = not read yet: the screen asks the library when it draws the row)
    volume: Optional[int] = None
    category: str = ""
    spare: bool = False
    corrupted: bool = False  # the archive did not open cleanly when it was read (`bdnex repair` rebuilds it)
    link: str = ""  # how it was linked: auto matched | medium match | doubtful | no album | manual ("" = worked out by the screen from `kind`)
    format: str = ""  # cbz | cbr | pdf ...
    edition: Optional[str] = None  # the site edition chosen for this file (None: the original's facts)
    rating: Optional[float] = None  # the source's score of the album, out of 5 (``None``: none, or 0 = nobody rated it)
    votes: Optional[int] = None  # how many votes it rests on
    weighted: Optional[float] = None  # that rating pulled toward the library's mean by how few votes it has (``ratings.weighted``)
    stored_folder: str = ""  # the whole folder as the library stores it: what the tree and a folder selection go by (set by `browse`)


def is_confirmed(row: "Row") -> bool:
    """Did you confirm the file (kept its match, linked it, or said it has no album online): this session, or in an earlier run. An unlink is not one."""
    if row.status:
        return row.status in ("keep", "linked", "left")
    return (row.previous or "").split(":")[0] in ("keep", "leave", "other")


def unconfirm(library: Library, row: "Row") -> None:
    """Take your confirmation back: the file is as it was before you decided (its link and flag are left as they are)."""
    if row.file_id is None:
        row.file_id = (library.get_file(row.path) or {}).get("id")
    if row.file_id is not None:
        library.remove_attr("file", row.file_id, CHECKED)
    row.status, row.previous = "", ""


def destination_of(library: Library, settings, file: dict, album_id: Optional[int]) -> str:
    """Where ``bdnex move`` would put the file, relative to the collection: the template of the album's kind (or the first matching
    rule), the extension it would have. Offline and read-only; ``""`` when there is no album or no collection, ``"?"`` when the template
    needs an answer only a question could give (a missing field), and the reason in brackets when the path template refuses the file."""
    if album_id is None or not file:
        return ""
    from bdnex.config import ConfigError

    try:
        from bdnex.organizer.organizer import FileResult, Organizer, _Deferring

        organizer = Organizer(library, settings, prompter=_Deferring(), pretend=True)
        dest = organizer._destination(file["path"], file.get("format") or "cbz", album_id, "move", bool(file.get("spare")))
        if isinstance(dest, FileResult):
            return f"({dest.note})"
        root = str(settings.require_collection())
        return os.path.relpath(dest, root) if dest.startswith(root.rstrip("/") + "/") else dest
    except ConfigError:
        return "(no collection_path set)"
    except Exception:  # a question (Deferred): a column is a help, never the reason a batch fails
        return "?"


def facts_of(album: Optional[dict], file: Optional[dict]) -> str:
    """One line each for the album (year, credits) and the file (pages, format, size): the two to compare by eye."""
    from bdnex.formatting import human_size
    from bdnex.ui.describe import credits_line

    lines = []
    if album:
        lines.append(" · ".join(part for part in (str(album["year"]) if album.get("year") else "", credits_line(album),
                                                  f"{album['pages']} pages" if album.get("pages") else "") if part))
    if file:
        lines.append("file: " + " · ".join(part for part in (
            (file.get("format") or "").upper(), f"{file['page_count']} pages" if file.get("page_count") else "",
            human_size(file["size"]) if file.get("size") else "") if part))
    return "\n".join(line for line in lines if line)


def folder_of(path: str, depth: int = 2) -> str:
    parts = os.path.dirname(path).split(os.sep)
    return os.sep.join(parts[-depth:]) if parts else ""


class Batch(list):
    """The rows of one batch, and ``total``: about how many files there are to check in all (a batch is ``size`` of them)."""

    total: int = 0


def next_batch(library: Library, settings, size: int = 50, terms: tuple[str, ...] | list[str] = (),
               unmatched: bool = False, everything: bool = False, again: bool = False,
               skip: frozenset[str] | set[str] = frozenset()) -> "Batch":
    """The next ``size`` files to check, in this order: the contradicted (lowest cover first), the unconfirmed, then, with
    ``unmatched`` (or ``everything``), the files without album, then, with ``everything``, all the other files of the query.
    Files already checked are left out unless ``again``, and so are the ``skip`` paths (the ones a screen already showed:
    a file passed over, or left without album, is not shown again by the next batch of the same run)."""
    from bdnex.ui.describe import label

    exclude = [] if again else [f"^attr:{CHECKED}"]
    verdicts = [v for v in weak_matches(library, settings, [*terms, *exclude], compare=False, store=False,
                                        flagged=True, weak=True) if v.kind in (WRONG, UNCONFIRMED) and v.path not in skip]
    verdicts.sort(key=lambda v: (v.kind != WRONG, v.cover if v.cover is not None else 101.0, v.path))
    marks = library.file_marks(CHECKED)  # one query, not one per file

    def unchecked(found) -> bool:  # the files the loops below would show: not checked (unless asked again), not passed over
        return found["path"] not in skip and (again or not marks.get(found["path"]))

    extra = len([f for f in library.unmatched(list(terms)) if unchecked(f)]) if (unmatched or everything) else 0
    total = (len([f for f in library.query([*terms, *exclude], files=True, light=True) if f["path"] not in skip]) if everything
             else len(verdicts)) + extra
    rows = Batch()
    rows.total = total
    for verdict in verdicts[:size]:
        file = library.get_file(verdict.path) or {}
        album = library.get_album(verdict.album_id) or {}
        cover = verdict.cover
        if cover is None:  # the saved cover of the album against the file's first page: offline, for these files only
            cover = _cover_against_saved(library, settings, verdict.path, album, file) if album else None
        why = [*(f"- {text}" for text in verdict.against), *(f"+ {text}" for text in verdict.for_)]
        if verdict.note:
            why.append(f"? {verdict.note}")
        if file.get("review"):
            why.insert(0, f"flagged: {file['review']}")
        rows.append(Row(verdict.path, folder_of(verdict.path), label(album) if album else verdict.album, verdict.album_id,
                        album.get("url"), verdict.score, cover, verdict.kind, why, file.get("id"),
                        facts=facts_of(album, file), dest=destination_of(library, settings, file, verdict.album_id),
                        previous=marks.get(verdict.path, "")))
    if (unmatched or everything) and len(rows) < size:
        for found in sorted(library.unmatched(list(terms)), key=lambda r: r["path"]):
            previous = marks.get(found["path"], "")
            if (previous and not again) or found["path"] in skip:
                continue
            file = library.get_file(found["path"]) or {}
            rows.append(Row(found["path"], folder_of(found["path"]), None, None, None, found.get("score"), None, "unmatched",
                            [f"last import: {found.get('outcome')}"], file.get("id"),
                            facts=facts_of(None, file), previous=previous))
            if len(rows) >= size:
                break
    if everything and len(rows) < size:
        taken = {row.path for row in rows}
        for found in sorted(library.query([*terms, *exclude], files=True, light=True), key=lambda r: r["path"]):
            if found["path"] in taken or found["path"] in skip or found.get("id") is None:
                continue
            file = library.get_file(found["path"]) or {}
            album = library.get_album(found["id"]) or {}
            last = library.last_import(found["path"])
            rows.append(Row(found["path"], folder_of(found["path"]), label(album) if album else None, found["id"],
                            album.get("url"), last["score"] if last else None, file.get("cover_score"), "ok", [],
                            file.get("id"), facts=facts_of(album, file), previous=marks.get(found["path"], ""),
                            dest=destination_of(library, settings, file, found["id"])))
            if len(rows) >= size:
                break
    strong = float(getattr(getattr(settings, "match", None), "strong_threshold", 90))
    for row in rows:  # how each was linked, in the words of the Link column
        row.link = ("no album" if row.kind == "unmatched" else "doubtful" if row.kind == "wrong" else "medium match" if row.kind == "unconfirmed"
                    else "manual" if row.score is None else "auto matched" if row.score >= strong else "medium match")
    rank = {"wrong": 0, "unconfirmed": 1, "unmatched": 2, "ok": 3}  # in one folder, the files in most doubt first
    rows.sort(key=lambda row: (row.folder.casefold(), rank.get(row.kind, 4), row.cover if row.cover is not None else 101.0, row.path))
    return rows


def decide(library: Library, row: Row, action: str, album_id: Optional[int] = None) -> None:
    """Write a decision to the library now: ``keep`` (the flag goes), ``unlink`` (remembered as skipped, so ``import
    --skipped`` decides it again), ``other`` (``album_id``: the file is already linked to it, record that) or ``leave``."""
    from bdnex.ui.review_cmd import settle

    if row.file_id is None:
        row.file_id = (library.get_file(row.path) or {}).get("id")
    if row.file_id is None and action == "leave" and os.path.exists(row.path):
        try:  # a file the import skipped has no record: without one the decision could not be remembered, and the next batch shows it again
            library.add_file(row.path)
            row.file_id = (library.get_file(row.path) or {}).get("id")
        except OSError:
            pass
    if action == "keep":
        settle(library, {"path": row.path}, "keep")
        value, row.status = "keep", "keep"
    elif action == "unlink":  # an unlink is not a confirmation: the file waits for an album (or for `l`: no album online)
        settle(library, {"path": row.path, "cover_score": row.cover}, "unlink")
        row.status = "unlinked"
        if row.file_id is not None:
            library.remove_attr("file", row.file_id, CHECKED)
        return
    elif action == "other":
        value, row.status = f"other:{album_id}", "linked"
    elif action == "leave":
        value, row.status = "leave", "left"
    else:
        raise ValueError(f"unknown decision {action!r}")
    if row.file_id is not None:
        library.set_attr("file", row.file_id, CHECKED, value)


def link_to(library: Library, row: Row, url: str, keep_both: bool = False) -> tuple[bool, str]:
    """Link the file to the album at ``url`` (as ``bdnex import --album --database-only`` does) and record it. A refusal
    (the album already has another file) changes nothing and says so."""
    from bdnex.ui import verdicts

    before = (library.get_file(row.path) or {}).get("album_id")
    verdicts.rematch(row.path, url, keep_both)
    return finish_link(library, row, before)


def link_now(library: Library, row: Row, candidate) -> int:
    """Write the link at once, before anything is fetched: the album from the address (a record of what the list says,
    when the library has none yet), the file linked to it (a spare version when it already has another file), the
    review flag gone, the decision saved. The page and the cover come later (``verdicts.rematch``, in the background)."""
    from bdnex.importer.bedetheque import parser

    return link_info(library, row, parser.partial_album_info(candidate), candidate.url)


def link_info(library: Library, row: Row, info, url: Optional[str] = None) -> int:
    """``link_now`` for an album whose record is already known (``info``: from a page the person gave, or from the list's slug)."""
    import os

    from bdnex.ui.describe import label

    album_id = library.find_album(info.source, info.source_id)
    if album_id is None:
        album_id = library.add_album(info)
    others = [f for f in library.files_for_album(album_id) if f["path"] != os.path.abspath(row.path) and not f["spare"]]
    if library.get_file(row.path) is None:  # a file the import skipped has no record: register it WITHOUT reading it (a big file on a
        library.add_unread_file(row.path, album_id)  # network disk takes seconds to hash); the import that follows fills the rest in
    library.set_file_album(row.path, album_id)
    library.set_file_fields(row.path, spare=1 if others else 0)
    album = library.get_album(album_id) or {}
    row.album, row.album_id, row.album_url = label(album), album_id, album.get("url") or url or info.url
    row.facts = facts_of(album, library.get_file(row.path))
    row.cover, row.score, row.kind, row.why, row.link = None, None, "ok", ["+ chosen by you"], "manual"
    decide(library, row, "other", album_id)
    row.message = f"linked to {row.album}" + (" (a spare version: it has another file)" if others else "")
    return album_id


def read_bdtheque(settings, address: str, path: str):
    """The album a bdtheque.com series page stands for, for the file at ``path`` (the volume is the one in its name): the page from the
    library, or fetched once with the configured fetcher and stored. Its own writable library: slow when it fetches, run it in a thread."""
    from bdnex.importer import bdtheque
    from bdnex.importer.folders import title_and_volume

    with Library.for_settings(settings) as library:
        return bdtheque.create(library, settings).album_info(address, title_and_volume(path)[1])


def record_manual(library: Library, row: Row, album_id: int) -> None:
    """The file was linked to an album written by hand (``library.manual``): the row shows it and the decision is saved."""
    from bdnex.ui.describe import label

    album = library.get_album(album_id) or {}
    row.album, row.album_id, row.album_url = label(album), album_id, None
    row.facts = facts_of(album, library.get_file(row.path))
    row.cover, row.score, row.kind, row.why, row.link = None, None, "ok", ["+ written by you"], "manual"
    decide(library, row, "other", album_id)
    row.message = f"linked to {row.album} (written by hand)"


def finish_link(library: Library, row: Row, before: Optional[int], url: Optional[str] = None) -> tuple[bool, str]:
    """After the import of ``link_to`` ran (maybe in another thread): did the file's album change? Record it if so."""
    from bdnex.ui.describe import label

    now = (library.get_file(row.path) or {}).get("album_id")
    already = url is not None and now is not None and ((library.get_album(now) or {}).get("url") or "") == url  # it was linked to it already
    if now is None or (now == before and not already):
        row.message = "refused: the album may already have another file (`bdnex duplicates`)"
        return False, row.message
    album = library.get_album(now) or {}
    row.album, row.album_id, row.album_url = label(album), now, album.get("url")
    row.facts = facts_of(album, library.get_file(row.path))
    row.score, row.kind, row.link = None, "ok", "manual"  # chosen by you: the old doubt is not this link
    decide(library, row, "other", now)
    row.message = f"linked to {row.album}"
    return True, row.message


def cover_files(library: Library, settings, row: Row):
    """``(path, format, saved cover path or None)``: what the cover popup shows (the library is read here, in the caller's thread)."""
    from bdnex.importer import covers

    file = library.get_file(row.path) or {}
    saved = None
    album = library.get_album(row.album_id) if row.album_id is not None else None
    if album:
        kept = album.get("cover_file")
        saved = (settings.cover_path / kept) if kept else None
        if saved is None or not saved.exists():
            found = covers.find_cover(settings.cover_path, album["source"], album["source_id"])
            saved = (settings.cover_path / found) if found else None
        if saved is not None and not saved.exists():
            saved = None
    return row.path, file.get("format") or os.path.splitext(row.path)[1].lstrip(".").lower(), saved


def read_covers(path: str, fmt: str, saved) -> tuple[Optional[bytes], Optional[bytes], str]:
    """The file's first page and the album's saved cover (no request, no library), and what could not be read."""
    from bdnex.importer import covers

    notes = []
    local = online = None
    try:
        local = covers.front_cover(path, fmt)
        if local is None:
            notes.append("the file's first page could not be read")
    except Exception as err:  # a disk not mounted, a damaged archive
        notes.append(f"the file's cover could not be read ({err})")
    if saved is None:
        notes.append("the album's cover is not saved (`bdnex import --fetch` or `candidates --cover` saves it)")
    else:
        try:
            online = saved.read_bytes()
        except OSError as err:
            notes.append(f"the album's cover could not be read ({err})")
    return local, online, "; ".join(notes)


class NoVolumeFound(Exception):
    """A series page was read, but none of the files finds its volume in it: the message says what each side has.

    ``none_matched``: no file found its volume at all (not the chapter guard: some did): these files are probably another series than the
    page's, or one the site does not have, and ``name`` is the page's series name. ``proposal``: the page's albums with no file matched,
    for a caller that lets the person pick each file's album by hand."""

    def __init__(self, message: str, name: str = "", none_matched: bool = False, proposal=None):
        super().__init__(message)
        self.name, self.none_matched, self.proposal = name, none_matched, proposal


def span(numbers) -> str:
    """Volume numbers in words: ``1 to 4``, ``5 and 6``, ``1, 3 and 7 to 9``."""
    ordered = sorted(set(numbers))
    runs, start = [], 0
    for index in range(1, len(ordered) + 1):
        if index == len(ordered) or ordered[index] != ordered[index - 1] + 1:
            runs.append(ordered[start:index])
            start = index
    parts = [str(run[0]) if len(run) == 1 else f"{run[0]} and {run[1]}" if len(run) == 2 else f"{run[0]} to {run[-1]}" for run in runs]
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def read_series_address(settings, address: str):
    """``(series id, name, albums)`` of a series page address, or ``None``: the page from the library, or fetched once with the
    configured fetcher and stored. Its own writable library and source: the screen's album list is offline and read-only.
    Slow when it fetches: run it in a thread."""
    from bdnex.importer.registry import create_source

    with Library.for_settings(settings) as library:
        source = create_source(settings.source, library, settings)
        return source.series_by_address(address) if hasattr(source, "series_by_address") else None


def propose_for_series_address(source, address: str, paths: list[str], found=None):
    """The album of the series page at ``address`` (``bedetheque.com/serie-N-BD-Name.html``) for each of ``paths``, by the volume
    number in the file name; ``None`` when it is not a series page or no file finds its volume. May read the page from the site
    once (run it in the thread that owns the source). ``found``: what ``read_series_address`` returned, when it was read apart."""
    from bdnex.importer import folders

    if found is None:
        found = source.series_by_address(address) if hasattr(source, "series_by_address") else None
    if found is None:
        return None
    key, name, albums = found
    volumes = {path: folders.title_and_volume(path)[1] for path in paths}
    by_volume = {}
    for album in albums:
        if album.volume is not None:
            by_volume.setdefault(album.volume, album)
    proposal = folders.SeriesProposal(name, key, with_volume=sum(v is not None for v in volumes.values()), total=len(paths))
    for path, volume in volumes.items():
        if volume in by_volume:
            proposal.mapping[path] = by_volume[volume]
    numbered = [v for v in volumes.values() if v is not None]
    beyond = sum(v > max(by_volume) for v in numbered) if by_volume else 0
    proposal.albums = albums  # every album of the page: a file can be given any of them by hand
    if proposal.mapping and beyond * 2 > len(numbered):  # most numbers are past the last volume: chapters, or issues of a magazine the site lists in part
        proposal.warning = (f"{name}: the files are numbered up to {max(numbered)} but the series has {len(by_volume)} volume(s) (up to {max(by_volume)}): "
                            "these look like chapters, not volumes, so no file is matched by its number. Choose the album of each file yourself, "
                            "or leave it.")
        proposal.mapping.clear()  # a wrong album costs more than none: nothing is proposed, the person picks
        return proposal
    if not proposal.mapping and len(paths) == 1 and len(albums) == 1 and (volumes[paths[0]] is None or albums[0].volume is None):
        # a series with one album and no volume number (a one-shot, a collected edition) and one file: that album. A number in the file's
        # name (`- 03`) cannot match a page that numbers nothing, and the address was given on purpose; the plan is shown before anything is linked.
        proposal.mapping[paths[0]] = albums[0]
    unnumbered = [album for album in albums if album.volume is None]
    if not proposal.mapping and len(paths) == 1 and volumes[paths[0]] is None and len(unnumbered) == 1:
        # one file with no number, and the page lists numbered volumes plus ONE album with no number (the integral `INT`, a one-shot edition of the
        # series: `Domu - Rêves d'enfants.cbr` against volumes 1-3 and `INT Domu`): that one. The address was given on purpose, and the plan is shown
        # before anything is linked. With several unnumbered albums (an integral and a special) it cannot tell them apart: the person picks.
        proposal.mapping[paths[0]] = unnumbered[0]
    if not proposal.mapping:
        listed = sorted(by_volume)
        asked = sorted({v for v in volumes.values() if v is not None})
        if listed and asked:  # the page has numbered albums and the files ask for others: another series, or one the site does not have
            raise NoVolumeFound(
                f"{name}: the page lists volume(s) {span(listed)}; these {len(paths)} file(s) ask for {span(asked)}. They look like "
                "another series than this page's, or one the site does not have.", name=name, none_matched=True, proposal=proposal)
        what = (f"{name}: its page lists {len(albums)} album(s), " + (f"with the volumes {span(listed)}" if listed else
                "none with a volume number (collected editions, `INT`, or one-shots?)"))
        if not asked and albums:
            # the file names no volume, so nothing tells the albums apart: this is not "no match", it is a choice only the person can make.
            # The page's albums are in `proposal.albums`: the plan offers each file all of them, nothing is linked unless one is picked.
            proposal.warning = what + "; the file name asks for no volume. Choose the album of each file yourself, or leave it."
            return proposal
        raise NoVolumeFound(what + "; the files ask for " + (span(asked) if asked else "no volume") + ".", name=name,
                            none_matched=bool(asked) and not listed and len(paths) > 1, proposal=proposal)
    return proposal


def propose_for_series(source, candidate, paths: list[str]):
    """The album of the series of ``candidate`` for each of ``paths`` (by the volume number in the file name): a
    ``SeriesProposal`` (``mapping`` file -> album), or ``None`` when the album has no series or no file names a volume.
    Reads the album list only (run it in the thread that owns the source)."""
    from bdnex.importer import folders

    series = folders._series_of(source, candidate)
    if series is None:
        return None
    return folders.propose_for_series(source, series.source_id, series.name, paths, {})


def refresh_link(library: Library, row: Row, strong: float) -> None:
    """After the page and cover came: the score and the Link word as the library has them now (the import may have recorded a score, or doubted the link again)."""
    row.file_id = row.file_id or (library.get_file(row.path) or {}).get("id")
    if row.file_id is None:
        return
    from bdnex.library import browse

    row.link, score = browse.link_of_file(library, row.file_id, strong)
    row.score = score
    if row.link == "doubtful":
        row.kind = "wrong"


AUTHOR_ROLES = ("Writer", "Scénario", "Artist", "Penciller", "Dessin")


def known_about(library, source: str, source_id: str, series: bool = False) -> tuple[str, str]:
    """``(author, year)`` of an album (or, for a series, of its first fetched album) when the library already has its page, else ``("", "")``:
    what the search list of the review screen shows beside a name. No request: the library only."""
    try:
        if series:
            row = library.conn.execute(
                "SELECT a.id, (SELECT MIN(year) FROM albums WHERE series_id = s.id) AS first FROM series s JOIN albums a ON a.series_id = s.id "
                "WHERE s.source = ? AND s.source_id = ? ORDER BY a.volume LIMIT 1", (source, source_id)).fetchone()
            album_id, year = (row["id"], row["first"]) if row else (None, None)
        else:
            album_id, year = library.find_album(source, source_id), None
        album = library.get_album(album_id) if album_id is not None else None
    except Exception:  # a help beside a name: never a reason for the list to fail
        return "", ""
    if not album:
        return "", ""
    credits = album.get("credits") or {}
    names = next((credits[role] for role in AUTHOR_ROLES if credits.get(role)), None) or next((v for v in credits.values() if v), [])
    return (names[0] if names else ""), str(year or album.get("year") or "")
