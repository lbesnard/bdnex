"""The duplicates page: the groups of files that look like one book, each with the facts to decide, a suggestion, and the decision applied.

The groups are ``health.duplicates`` (same bytes, same album, similar cover). This module adds what a person needs to choose: each file's
facts (size, pages, sharpness, damaged), where ``move`` would put it, the album they share, and which file to keep (``suggest``: the best
score out of 100, worked out in ``versions.scores``). A decision is staged by the page and applied here in one go, checked first.

A group is *resolved* once it was decided; the mark is kept in the library's ``meta`` (one JSON value, no schema change) so the group is
not listed again, until someone asks to see the resolved ones. A mark is made for the exact set of files: when a third file joins, the group is new.
"""

from __future__ import annotations

import json
import os
from typing import Any, Optional

from bdnex import trash, versions
from bdnex.library import editions, health, twins

RESOLVED_KEY = "dupes.resolved"
ACTIONS = ("keep", "spare", "version", "trash", "unlink")  # (`unlink`: the file stays where it is, but is no longer that album's)
WHY = ("identical content", "same album", "similar cover", "spare version", "spare without a main file")


class Refused(ValueError):
    """The decision cannot be applied, and why (nothing was changed)."""


def key_of(rows: list[dict[str, Any]]) -> str:
    """A group is named by the ids of its files."""
    return "-".join(str(i) for i in sorted(row["id"] for row in rows))


def resolved_marks(library) -> dict[str, dict[str, str]]:
    try:
        marks = json.loads(library.get_meta(RESOLVED_KEY) or "{}")
    except ValueError:
        return {}
    return marks if isinstance(marks, dict) else {}


def mark(library, key: str, how: str) -> None:
    marks = resolved_marks(library)
    marks[key] = {"how": how}
    library.set_meta(RESOLVED_KEY, json.dumps(marks))


def unmark(library, key: str) -> bool:
    marks = resolved_marks(library)
    if marks.pop(key, None) is None:
        return False
    library.set_meta(RESOLVED_KEY, json.dumps(marks))
    return True


def facts_of(row: dict[str, Any]) -> versions.FileFacts:
    """A file's facts from its library row alone: nothing is read or worked out (the page only reads the library, and a cover hash that is not
    stored yet is simply not compared)."""
    from bdnex.importer import covers

    cover = covers.parse_hash(row["cover_hash"]) if row.get("cover_hash") else None
    return versions.FileFacts(row["path"], row["format"], row["size"], row.get("page_count"), bool(row.get("corrupted")), row.get("md5"),
                              cover, bool(row.get("spare")), row.get("dpi"), enlarged=versions.is_enlarged(os.path.basename(row["path"]), row.get("original_name")))


def suggest(library, settings, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Which file to keep and why: ``{"file_id", "reason", "close", "scores": {file id: {"total", "out", "parts": {name: [points, most]}}}}``.
    All the files are weighed together; a tie keeps the main file, then the first. ``close``: a person should
    look, because the best two are about as good as each other or another file has many more pages."""
    facts = []
    for row in rows:
        known = facts_of(row)
        known.missing = not os.path.exists(row["path"])
        facts.append(known)
    best, reason, found = versions.best_of(facts, list(settings.duplicates.prefer))
    totals = sorted((s.total for s in found if s.total is not None), reverse=True)
    close = len(totals) > 1 and totals[0] - totals[1] < versions.CLOSE and len({f.md5 or f.path for f in facts}) > 1
    if doubt := not_counted(rows, rows[best]) or fuller_than(rows, rows[best]):
        close, reason = True, f"{reason}; {doubt}"
    return {"file_id": rows[best]["id"], "reason": reason, "close": close,
            "scores": {row["id"]: {"total": s.total, "out": s.out, "parts": {name: [round(points), versions.WEIGHTS[name]] for name, points in s.parts.items()}}
                       for row, s in zip(rows, found)}}


def fuller_than(rows: list[dict[str, Any]], best: dict[str, Any]) -> str:
    """Why a person must look at the pages of a group (empty: no need): another file has over 10% more of them than the one to keep. The other way round there is
    nothing to look at: the best file has more."""
    more = [row["page_count"] for row in rows if versions.lacks_pages(best.get("page_count"), row.get("page_count"))]
    return f"another file has over 10% more pages ({max(more)} against {best['page_count']}): look at both" if more else ""


def not_counted(rows: list[dict[str, Any]], best: dict[str, Any]) -> str:
    """Why the pages of a group cannot be compared (empty: they can): a file was recorded and never read, or its pages could not be counted. Not a damaged one
    beside a sound one, nor a copy of the same bytes."""
    names = [os.path.basename(row["path"]) for row in rows if not row.get("page_count") and not (row.get("corrupted") and not best.get("corrupted"))]
    alone = len({row.get("md5") or row["path"] for row in (*rows, best)}) == 1
    return f"the number of pages of {', '.join(names)} is not known: look at both" if names and not alone else ""


def answers(library, settings, rows: list[dict[str, Any]], best_id: int) -> dict[int, Optional[str]]:
    """What *Use the suggestion* answers for each file: the best is kept, and the other copies of the same edition go to the trash. ``None``: a person
    says (the file is another album's, so it may be another book, or it has over 10% more pages than the best one, or an unknown number). A spare version instead of the trash when the file is another edition, when it is
    under a source that is only copied from, or when the best itself is damaged or gone (the others may be all there is)."""
    best = next(row for row in rows if row["id"] == best_id)
    album = library.get_album(best["album_id"]) if best.get("album_id") is not None else None
    sound = not best.get("corrupted") and os.path.exists(best["path"])
    found: dict[int, Optional[str]] = {best_id: "keep"}
    for row in rows:
        if row["id"] == best_id:
            continue
        same_album = album is not None and row.get("album_id") == best["album_id"]
        same_bytes = bool(row.get("md5")) and row["md5"] == best.get("md5")
        same_book = same_bytes or (same_album and not editions.differ(library, album, row.get("edition"), best.get("edition")))
        source = settings.source_for(row["path"])
        if same_book and sound and not (source is not None and source.mode == "copy"):
            found[row["id"]] = None if not same_bytes and (not_counted([row, best], best) or fuller_than([row], best)) else "trash"
        else:
            found[row["id"]] = "spare" if same_album else None
    return found


def relation_of(library, settings, rows: list[dict[str, Any]]) -> str:
    """What the files are to each other, by the worst case among them: identical bytes, the same book, or perhaps not."""
    order = [versions.IDENTICAL, versions.SAME_BOOK, versions.PROBABLY_SAME, versions.DIFFERENT]
    facts = [facts_of(row) for row in rows]
    worst = max((order.index(versions.relation(facts[0], other)) for other in facts[1:]), default=0)
    return order[worst]


def short(path: str, root: str) -> str:
    """The path below the collection when it is inside it (the page shows what a person recognises), else the whole path."""
    prefix = root.rstrip("/") + "/"
    return path[len(prefix):] if root and path.startswith(prefix) else path


def album_json(library, album_id: Optional[int], cache: dict) -> Optional[dict[str, Any]]:
    """What the album says, to check a match by eye: series, title, volume, who made it, publisher, year (read once per album)."""
    from bdnex.describe import credits_line

    if album_id is None:
        return None
    if album_id not in cache:
        album = library.get_album(album_id)
        cache[album_id] = None if album is None else {
            "id": album_id, "series": album.get("series") or "", "title": album.get("title") or "", "volume": album.get("volume"),
            "special": album.get("alternate_number") or "", "authors": credits_line(album), "publisher": album.get("publisher") or "",
            "year": album.get("year")}
    return cache[album_id]


SAYS = ("Series", "Title", "Number", "Year", "Publisher", "Writer")  # what a file's own tags (ComicInfo) can say about the book


def file_json(library, row: dict[str, Any], dest: Optional[str], root: str = "", albums: Optional[dict] = None) -> dict[str, Any]:
    facts = facts_of(row)
    embedded = row.get("embedded") or {}
    return {"file_id": row["id"], "path": row["path"], "where": short(row["path"], root), "name": facts.name, "dest": dest, "format": facts.format, "size": facts.size,
            "pages": facts.pages, "dpi": facts.dpi, "quality": versions.quality_text(facts), "damaged": facts.corrupted,
            "spare": bool(row.get("spare")), "album_id": row.get("album_id"), "exists": os.path.exists(row["path"]),
            "md5": (facts.md5 or "")[:8], "album": album_json(library, row.get("album_id"), albums if albums is not None else {}),
            "says": {key: str(embedded[key])[:120] for key in SAYS if embedded.get(key)}}


def _plain(value: Any) -> str:
    """Case, accents and punctuation do not count when two texts are compared."""
    import re

    from bdnex.library.query import fold

    return re.sub(r"[^a-z0-9]+", " ", fold(str(value))).strip()


def album_label(album: dict[str, Any]) -> str:
    """``Series · T01 · Title`` (what a card is called)."""
    volume = f"T{int(album['volume']):02d}" if album.get("volume") is not None else (album.get("special") or "")
    title = album.get("title") if album.get("title") and album.get("title") != album.get("series") else ""
    return " · ".join(part for part in (album.get("series"), volume, title) if part)


def common_of(library, rows: list[dict[str, Any]], albums: Optional[dict] = None) -> dict[str, Any]:
    """The metadata the files have in common (series, title, volume, who made it, publisher, year), from their album when they share one, else the first one's."""
    cache = albums if albums is not None else {}
    ids = {row["album_id"] for row in rows if row.get("album_id") is not None}
    first = album_json(library, sorted(ids)[0], cache) if ids else None
    shared = len(ids) == 1
    return {"album_id": sorted(ids)[0] if ids else None, "same_album": shared,
            "series": (first or {}).get("series") or "", "title": (first or {}).get("title") or "", "volume": (first or {}).get("volume"),
            "special": (first or {}).get("special") or "", "year": (first or {}).get("year"), "authors": (first or {}).get("authors") or "",
            "publisher": (first or {}).get("publisher") or ""}


_groups_cache: dict = {}


def _stamp(library) -> Optional[tuple]:
    """Changes whenever the library file does (``None``: an in-memory library, never kept)."""
    stamps = []
    for suffix in ("", "-wal"):
        try:
            info = os.stat(f"{library.path}{suffix}")
            stamps.append((info.st_mtime_ns, info.st_size))
        except OSError:
            if not suffix:
                return None
            stamps.append(0)
    return (str(library.path), *stamps)


def spare_groups(library) -> list[dict[str, Any]]:
    """What the spare versions folder holds. ``health.duplicates`` leaves a file marked spare out (it is settled), but each album with a spare
    version is a pair to look at: a true duplicate to trash, or a version to name. A spare file with **no main file** (alone on its album, or with
    no album) is a card of one: ``move`` would put the only copy in the spare folder."""
    rows = [library._file_row(r) for r in library.conn.execute(
        "SELECT id, path, album_id, md5, size, format, page_count, spare, cover_hash, dpi, corrupted, edition FROM files WHERE spare = 1 OR album_id IN "
        "(SELECT album_id FROM files WHERE spare = 1 AND album_id IS NOT NULL)")]
    by_album: dict[int, list] = {}
    found = []
    for row in rows:
        if row["album_id"] is None:
            found.append({"why": "spare without a main file", "files": [row]})
        else:
            by_album.setdefault(row["album_id"], []).append(row)
    for files in by_album.values():
        if len(files) > 1:
            found.append({"why": "spare version", "files": sorted(files, key=lambda f: f["path"])})
        elif files[0]["spare"]:
            found.append({"why": "spare without a main file", "files": files})
    return found


def merged(groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Groups that share a file are one (two copies of the bytes that are also two files of one album are one question, not two):
    ``why`` is the strongest reason, ``reasons`` all of them."""
    parent: dict[int, int] = {}

    def find(i: int) -> int:
        while parent.setdefault(i, i) != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for group in groups:
        ids = [row["id"] for row in group["files"]]
        for other in ids[1:]:
            parent[find(other)] = find(ids[0])
    joined: dict[int, dict[str, Any]] = {}
    for group in groups:
        root = find(group["files"][0]["id"])
        into = joined.setdefault(root, {"why": group["why"], "reasons": [], "files": {}})
        into["reasons"].append(group["why"])
        for row in group["files"]:
            into["files"][row["id"]] = row
    out = []
    for into in joined.values():
        reasons = sorted(set(into["reasons"]), key=lambda w: WHY.index(w) if w in WHY else len(WHY))
        out.append({"why": reasons[0], "reasons": reasons, "files": sorted(into["files"].values(), key=lambda r: r["path"])})
    return out


def separate_editions(library, groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Files of one album that are different editions (you chose them) are two books, not copies of one: a group splits into the files that are
    the same edition, and a file left alone drops out. Identical bytes are never split (the same file is the same edition), a group nobody chose
    an edition for is left as it is, and so are files of different albums."""
    out = []
    albums: dict[int, Any] = {}
    for group in groups:
        files = group["files"]
        if group["why"] == "identical content" or len(files) < 2 or not any(row.get("edition") for row in files):
            out.append(group)
            continue
        buckets: list[list[dict[str, Any]]] = []
        for row in files:
            album_id = row.get("album_id")
            if album_id is not None and album_id not in albums:
                albums[album_id] = library.get_album(album_id)
            for bucket in buckets:
                other = bucket[0]
                if album_id != other.get("album_id") or not editions.differ(library, albums.get(album_id), row.get("edition"), other.get("edition")):
                    bucket.append(row)
                    break
            else:
                buckets.append([row])
        out.extend({**group, "files": bucket} for bucket in buckets if len(bucket) > 1)
    return out


def raw_groups(library, include_editions: bool = False) -> list[dict[str, Any]]:
    """``health.duplicates`` of the library as it is now, overlapping groups merged (kept until the library file changes: a page of 20 groups
    should not search 17,000 files again). Files that are different editions of their album are not duplicates of each other, unless
    ``include_editions`` (the page's tick box)."""
    def worked_out() -> list[dict[str, Any]]:
        found = health.duplicates(library) + spare_groups(library)
        return merged(found if include_editions else separate_editions(library, found))

    stamp = _stamp(library)
    if stamp is None:
        return worked_out()
    cache = _groups_cache.setdefault(include_editions, {})
    if cache.get("stamp") != stamp:
        cache["groups"], cache["stamp"] = worked_out(), stamp
    return cache["groups"]


def item_of(library, settings, group: dict[str, Any], key: str, marks: dict, planned: dict, root: str) -> dict[str, Any]:
    rows = [library.file_by_id(row["id"]) or row for row in group["files"]]
    advice = suggest(library, settings, rows)
    scores = advice.pop("scores")
    advised = answers(library, settings, rows, advice["file_id"])
    albums: dict = {}  # (each album is read once for the card)
    return {"key": key, "why": group["why"], "reasons": group["reasons"], "resolved": marks.get(key), "common": common_of(library, rows, albums),
            "relation": relation_of(library, settings, rows), "suggest": advice,
            "files": [{**file_json(library, row, planned.get(row["id"]), root, albums), "score": scores[row["id"]], "advice": advised[row["id"]]} for row in rows]}


def planned_for(library, settings, ids: list[int]) -> dict[int, str]:
    from bdnex.library import browse

    try:
        return browse.plan(library, settings, files=ids) if ids else {}
    except Exception:  # (a template that cannot say: the destination is left out, the rest shows)
        return {}


def listing(library, settings, state: str = "open", why: str = "", offset: int = 0, limit: int = 20, include_editions: bool = False, staged_only: bool = False,
            album_id: Optional[int] = None, only_files: Optional[set[int]] = None) -> dict[str, Any]:
    """The groups to show: ``state`` ``open`` (not decided yet), ``resolved`` or ``all``; ``why`` narrows to one reason; ``staged_only`` keeps the groups with a file
    that waits in the holding folder (what the watch imported and nobody accepted); ``album_id`` keeps the groups with a file of that album (a card's
    "look at them in Duplicates"); ``only_files`` keeps the groups with a file among those ids (the files of a Library view). Only the page asked for is worked out in full."""
    marks = resolved_marks(library)
    everything = [(g, key_of(g["files"])) for g in raw_groups(library, include_editions)]
    if album_id is not None:
        everything = [(g, k) for g, k in everything if any(row.get("album_id") == album_id for row in g["files"])]
    if only_files is not None:
        everything = [(g, k) for g, k in everything if any(row["id"] in only_files for row in g["files"])]
    if staged_only:
        staged = {row[0] for row in library.conn.execute("SELECT file_id FROM staged_files")}
        held = (settings.import_.unsorted or "").strip().strip("/")
        if held:  # what the Imports page counts: everything in the holding folder. A file the watch parked with no album and you matched by hand is in it, but
            # was never staged (and is a spare version of the album's main file): the pair would be hidden from the very button that is meant to show it
            staged |= {row[0] for row in library.conn.execute("SELECT id FROM files WHERE substr(path, 1, ?) = ?", (len(held) + 1, held + "/"))}
        everything = [(g, k) for g, k in everything if any(row["id"] in staged for row in g["files"])]
    # the safest first: identical bytes, then the same album, then the covers that only look alike
    everything.sort(key=lambda pair: (WHY.index(pair[0]["why"]) if pair[0]["why"] in WHY else len(WHY), pair[1]))
    counts = {"open": sum(1 for _, k in everything if k not in marks), "resolved": sum(1 for _, k in everything if k in marks)}
    chosen = [(g, k) for g, k in everything
              if (not why or g["why"] == why) and (state == "all" or (state == "resolved") == (k in marks))]
    page = chosen[offset:offset + limit]
    planned = planned_for(library, settings, [row["id"] for g, _ in page for row in g["files"]])
    root = str(settings.collection_path or "")
    return {"total": len(chosen), "counts": counts, "offset": offset,
            "items": [item_of(library, settings, group, key, marks, planned, root) for group, key in page]}


def one(library, settings, key: str, include_editions: bool = False) -> Optional[dict[str, Any]]:
    """The group named ``key`` as it is now, or ``None``: its files are not a group any more (one was linked to another album, trashed, edited so
    that they are not alike): the page takes the card away."""
    for group in raw_groups(library, include_editions):
        if key_of(group["files"]) == key:
            planned = planned_for(library, settings, [row["id"] for row in group["files"]])
            return item_of(library, settings, group, key, resolved_marks(library), planned, str(settings.collection_path or ""))
    return None


def check(library, rows: list[dict[str, Any]], choices: dict[int, dict[str, Any]]) -> None:
    """Refuse a decision that makes no sense, before anything is changed."""
    ids = {row["id"] for row in rows}
    if set(choices) != ids:
        raise Refused("every file of the pair needs an answer")
    for file_id, choice in choices.items():
        if choice.get("action") not in ACTIONS:
            raise Refused(f"unknown answer {choice.get('action')!r}")
    if all(c["action"] == "trash" for c in choices.values()):
        raise Refused("at least one file has to stay")
    by_album: dict[Any, list[int]] = {}
    for row in rows:
        if choices[row["id"]]["action"] in ("keep", "spare"):
            by_album.setdefault(row.get("album_id"), []).append(row["id"])
    for album_id, members in by_album.items():
        if album_id is None:
            if any(choices[i]["action"] == "spare" for i in members):
                raise Refused("a file with no album cannot be a spare version of one")
            continue
        kept = [i for i in members if choices[i]["action"] == "keep"]
        if len(kept) != 1:
            raise Refused("the files that stay on one album need exactly one main file (the others are spare versions)")
    for row in rows:
        if choices[row["id"]]["action"] == "version" and row.get("album_id") is None:
            raise Refused("a file with no album cannot be a version of one: link it to an album first")
        if choices[row["id"]]["action"] == "unlink" and row.get("album_id") is None:
            raise Refused("a file with no album has none to leave")


def apply(library, settings, rows: list[dict[str, Any]], choices: dict[int, dict[str, Any]], key: str) -> dict[str, Any]:
    """Do what was chosen for each file: trash, a version of its own, the main file and the spare ones. Returns what was done."""
    check(library, rows, choices)
    path_of = {row["id"]: row["path"] for row in rows}
    for row in rows:
        source = settings.source_for(row["path"])
        if choices[row["id"]]["action"] == "trash" and source is not None and source.mode == "copy":
            raise Refused(f"{os.path.basename(row['path'])} is under a source that is only copied from: it is never changed")
    done = {"trashed": 0, "versions": 0, "spare": 0, "main": 0}
    # the ones that leave or get an album of their own first; then the flags of the files that stay on the shared album
    for row in rows:
        choice = choices[row["id"]]
        if choice["action"] == "version":
            twins.keep_as_version(library, path_of[row["id"]], "version", str(choice.get("note") or "").strip())
            done["versions"] += 1
    for row in rows:
        if choices[row["id"]]["action"] == "trash":
            if not os.path.exists(path_of[row["id"]]):
                library.remove_file(path_of[row["id"]])  # the file is not on the disk (moved by hand, or an import that never moved it): only its record is left to remove
                done["missing"] = done.get("missing", 0) + 1
            else:
                trash.move_to_trash(library, settings, path_of[row["id"]], "a duplicate (the duplicates page)", row=library.file_by_id(row["id"]))
            done["trashed"] += 1
    for row in rows:
        if choices[row["id"]]["action"] == "unlink":
            from bdnex.library.review_batch import settle  # (the one place that unlinks a file: the review page and the terminal use it too)

            settle(library, row, "unlink")
            library.set_file_fields(path_of[row["id"]], spare=0)  # a file with no album is nobody's spare version
            done["unlinked"] = done.get("unlinked", 0) + 1
    with library.change():  # never saved half way: an album with two main files, or none
        for row in rows:
            choice = choices[row["id"]]
            if choice["action"] in ("keep", "spare") and (row.get("album_id") is not None or choice["action"] == "keep"):
                library.set_file_fields(path_of[row["id"]], spare=int(choice["action"] == "spare"))
                done["main" if choice["action"] == "keep" else "spare"] += 1
    _groups_cache.clear()  # (the library file may keep its time stamp for a few milliseconds: what this wrote is never missed)
    mark(library, key, "decided")
    left = [row for row in rows if choices[row["id"]]["action"] != "trash"]
    if len(left) > 1 and key_of(left) != key:
        mark(library, key_of(left), "decided")  # the files that stay may still be the same bytes: that pair was just decided too
    return done


def best_of_identical(library, settings, limit: Optional[int] = None) -> list[tuple[str, list[dict[str, Any]], dict[int, dict[str, Any]]]]:
    """The open groups of identical files with the answers that keep the suggested one and trash the others: ``[(key, rows, choices)]``.
    Only identical bytes: nothing to weigh, a true duplicate."""
    marks = resolved_marks(library)
    found = []
    for group in raw_groups(library):
        key = key_of(group["files"])
        if group["why"] != "identical content" or key in marks:
            continue
        rows = [library.file_by_id(row["id"]) or row for row in group["files"]]
        if len({row.get("album_id") for row in rows}) > 1:
            continue  # the same bytes under two albums: one of them is wrong, a person looks
        keep = suggest(library, settings, rows)["file_id"]
        if not any(row["id"] == keep and os.path.exists(row["path"]) for row in rows):
            continue  # none of them is on the disk (a drive that is not mounted?): their records are not thrown away unasked
        found.append((key, rows, {row["id"]: {"action": "keep" if row["id"] == keep else "trash"} for row in rows}))
        if limit and len(found) >= limit:
            break
    return found
