"""The editions of an album: a Bédéthèque album page lists the original (``EO``) and its reprints (``a2005``, ``b2016``...), each with its own
cover, publisher, ISBN, page count and weight. A file is one of them; the library says which one (``files.edition``, the site's number of
the edition), and ``NULL`` means "not chosen": the album's own facts, which are the original's.

Everything here is offline except :func:`download_covers`. The editions come from the album's stored data, or, for an album read before bdnex kept
them, from the page already in the cache (nothing is downloaded to find them)."""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from bdnex.importer import covers

logger = logging.getLogger(__name__)

MIN_SCORE = 12.0  # cover similarity (0-100) an edition must reach to be suggested: the right edition scores about 50, another picture about 0-5
LEAD = 8.0  # ... and it must lead the next edition by this much, else the cover does not tell them apart and you choose
SWITCH_LEAD = 20.0  # a recheck changes an edition that is already chosen only for one whose cover is this much more alike than the chosen one's
BY_HAND = "edition_by_hand"  # the file's mark that you picked its edition yourself: a recheck never changes it
SURE = 70.0  # a cover this alike is the file's: nothing else is fetched to compare. (Reprints share their drawing: with another title over a tenth of the
# cover the wrong one still scored 44-56 on made-up covers, the same cover scanned 63-75. Under this the other editions are looked at.)
UNCLEAR = "which edition? "  # how the reason starts when an import flags a file only because its edition is not clear: choosing one takes the flag off


def editions_of(library, album: Optional[dict]) -> list[dict[str, Any]]:
    """The editions of an album, the original first. From the album's data, else from the page in the cache; ``[]`` when neither has them."""
    if not album:
        return []
    extra = album.get("extra") or {}
    if extra.get("editions"):
        return list(extra["editions"])
    if not album.get("url") or extra.get("partial"):
        return []
    try:
        page = library.cache_get(album.get("source") or "bedetheque", "album", album["url"])
    except Exception:  # a help: a broken cache row is no reason to fail
        return []
    if not page:
        return []
    from bs4 import BeautifulSoup

    from bdnex.importer.bedetheque.parser import parse_editions

    return parse_editions(BeautifulSoup(page.decode("utf-8", "replace"), "lxml"))


def record_of(library, source: str, candidate) -> dict:
    """The album of a candidate as its editions are read from it: its record when it is a full one, else just its address (a partial record, made
    from the album list, has no editions; the page, once read and stored, has)."""
    known = library.find_album(source, candidate.source_id)
    album = library.get_album(known) if known else None
    if not album or (album.get("extra") or {}).get("partial"):
        album = {"source": source, "source_id": candidate.source_id, "url": getattr(candidate, "url", None), "cover_url": None}
    return album


def unknown(library, album: dict) -> bool:
    """The album has neither its editions stored nor its page: they can only be learnt by reading the page."""
    if (album.get("extra") or {}).get("editions") or not album.get("url"):
        return False
    return library.cache_get(album["source"], "album", album["url"]) is None


def find(editions: list[dict], edition_id: Optional[str]) -> Optional[dict]:
    return next((e for e in editions if str(e.get("id")) == str(edition_id)), None) if edition_id else None


def name(edition: dict) -> str:
    """What to call an edition: ``EO``, ``a2005``, ``b2016`` (the page's own letters), else its label."""
    label = str(edition.get("label") or "")
    tail = label.split()[-1] if len(label.split()) > 1 else ""
    if edition.get("badge"):
        return str(edition["badge"])
    return tail or label or str(edition.get("id"))


def describe(edition: dict) -> str:
    """One line: ``a2005 · Glénat · 08/2005 · 216 p. · 223 g``."""
    pages = f"{edition['pages']} p." if edition.get("pages") else ""
    bits = [name(edition), edition.get("publisher"), edition.get("printed") or short_date(edition.get("date")), pages, edition.get("weight")]
    return " · ".join(str(b) for b in bits if b)


def short_date(text: Optional[str]) -> str:
    """``10/2016 · parution 19/10/2016`` -> ``10/2016``."""
    found = re.search(r"\d{2}/\d{4}|\d{4}", text or "")
    return found.group(0) if found else ""


def _date(text: Optional[str]) -> tuple[Optional[int], Optional[int], Optional[int]]:
    full = re.search(r"(\d{2})/(\d{2})/(\d{4})", text or "")
    if full:
        return int(full.group(3)), int(full.group(2)), int(full.group(1))
    month = re.search(r"(\d{2})/(\d{4})", text or "")
    if month:
        return int(month.group(2)), int(month.group(1)), None
    year = re.search(r"\b(\d{4})\b", text or "")
    return (int(year.group(1)), None, None) if year else (None, None, None)


def overlay(album: dict, edition: Optional[dict]) -> dict:
    """The album as one of its editions has it: publisher, ISBN, date, pages, format and cover address come from the edition (what it does not
    say stays the album's). A copy: the album is not changed."""
    if not edition:
        return album
    out = dict(album)
    out["extra"] = dict(album.get("extra") or {})
    for key in ("publisher", "format"):
        if edition.get(key):
            out[key] = edition[key]
    if edition.get("isbn"):
        out["isbn"] = re.sub(r"[^0-9Xx]", "", edition["isbn"])
    pages = str(edition.get("pages") or "")
    if pages.isdigit():
        out["pages"] = int(pages)
    year, month, day = _date(edition.get("date"))
    if year:
        out["year"], out["month"], out["day"] = year, month, day
    if edition.get("cover_url"):
        out["cover_url"] = edition["cover_url"]
    out["extra"]["edition_info"] = describe(edition)
    out["edition"] = str(edition["id"])
    return out


def differ(library, album: Optional[dict], one: Optional[str], other: Optional[str]) -> bool:
    """Are two files, with these chosen editions, two different editions of their album? Nothing chosen is the original: a file of the original
    and a file nothing was chosen for are the same edition; two files nothing was chosen for are too."""
    if one == other or (not one and not other):
        return False
    original = None
    options = editions_of(library, album)
    if options:
        original = str(options[0]["id"])
    return (str(one) if one else original) != (str(other) if other else original)


def is_another_book(library, row: Optional[dict]) -> bool:
    """A spare file whose chosen edition is not the edition of any main file of its album: not a spare copy of it but another book (a spare of the
    *same* edition stays one, and a spare with no main file has nothing to differ from)."""
    if not row or not row.get("spare") or not row.get("edition") or row.get("album_id") is None:
        return False
    album = library.get_album(row["album_id"])
    mains = [f for f in library.files_for_album(row["album_id"]) if not f["spare"] and f["path"] != row["path"]]
    return bool(mains) and all(differ(library, album, row["edition"], f.get("edition")) for f in mains)


def album_for_file(library, row: dict, album: Optional[dict] = None) -> Optional[dict]:
    """The album a file belongs to, as the edition the file is (the album itself when no edition was chosen)."""
    album = album or (library.get_album(row["album_id"]) if row.get("album_id") is not None else None)
    chosen = row["edition"] if "edition" in row else (library.get_file(row["path"]) or {}).get("edition")  # (a listing row may not carry it)
    if album is None or not chosen:
        return album
    return overlay(album, find(editions_of(library, album), chosen))


# -- covers ---------------------------------------------------------------------------------------------------------------------------------

def cover_file(settings, album: dict, edition: dict) -> Optional[Path]:
    """The edition's cover on disk, if it is there: its own file, or the album's cover when this is the edition the album's cover shows."""
    directory = settings.cover_path
    found = covers.find_edition_cover(directory, album["source"], album["source_id"], str(edition["id"]))
    if found is None and album.get("cover_url") and edition.get("cover_url") == album["cover_url"]:
        found = album.get("cover_file") or covers.find_cover(directory, album["source"], album["source_id"])
    return directory / found if found and (directory / found).exists() else None


def missing_covers(settings, album: dict, editions: list[dict]) -> list[dict]:
    return [e for e in editions if e.get("cover_url") and cover_file(settings, album, e) is None]


def download_covers(settings, source, album: dict, editions: list[dict], limit: Optional[int] = None, stop=lambda: False) -> int:
    """Save the covers of the editions that have none on disk yet. A plain request each (``source.fetch_cover``, polite delays included), never
    the page fetcher; what is not a picture is not kept; one that fails does not stop the others. Touches no database (it can run in a worker
    thread). Returns how many were saved."""
    saved = 0
    for edition in missing_covers(settings, album, editions)[:limit]:
        if stop():
            break
        try:
            data = source.fetch_cover(edition["cover_url"])
            covers.check_cover_image(data)
            covers.save_edition_cover(settings.cover_path, album["source"], album["source_id"], str(edition["id"]), data)
            saved += 1
        except (covers.CoverError, *getattr(source, "fetch_errors", (OSError,))) as err:
            logger.debug(f"edition {edition.get('id')}: cover not saved ({err})")
    return saved


@dataclass
class Ranked:
    edition: dict
    score: Optional[float]  # cover similarity 0-100, None = no cover on disk to compare with
    pages_agree: Optional[bool]  # the file has as many pages as the edition (a page or two for a cover or an ad is allowed), None = unknown


_SCORES: dict[tuple, float] = {}  # (the file's picture, the edition's picture file and its date) -> score: a page that looks again (a cover came in) weighs only the new one
_SCORES_MAX = 4000


def _weigh(local_cover: bytes, path: Path) -> float:
    key = (hashlib.md5(local_cover).digest(), str(path), path.stat().st_mtime_ns)
    if key not in _SCORES:
        if len(_SCORES) >= _SCORES_MAX:
            _SCORES.clear()
        _SCORES[key] = round(covers.sift_similarity(local_cover, path.read_bytes()), 1)
    return _SCORES[key]


def rank(settings, album: dict, editions: list[dict], local_cover: Optional[bytes], file_pages: Optional[int] = None) -> list[Ranked]:
    """Every edition with the similarity of its cover to the file's cover (best first, the ones with no picture last). Offline."""
    ranked = []
    for edition in editions:
        path = cover_file(settings, album, edition)
        score = None
        if local_cover is not None and path is not None:
            try:
                score = _weigh(local_cover, path)
            except (covers.CoverError, OSError):
                score = None
        pages = edition.get("pages")
        agree = None
        if file_pages and isinstance(pages, str) and pages.isdigit():
            agree = abs(file_pages - int(pages)) <= 4
        ranked.append(Ranked(edition, score, agree))
    ranked.sort(key=lambda r: (r.score is None, -(r.score or 0)))
    return ranked


def suggest(ranked: list[Ranked]) -> Optional[Ranked]:
    """The edition the cover says it is, when it says so clearly: it scores at least ``MIN_SCORE`` and leads the next one by ``LEAD``. Covers
    closer than that (reprints often share one) are told apart by the page count, when the file has the pages of exactly one of them. Never a guess:
    otherwise ``None`` and you choose."""
    alike = tied(ranked)
    if len(alike) < 2:
        return alike[0] if alike else None
    agree = [r for r in alike if r.pages_agree]
    if len(agree) == 1 and agree[0].score >= MIN_SCORE and all(r.pages_agree is False for r in alike if r is not agree[0]):
        return agree[0]
    return None


def tied(ranked: list[Ranked]) -> list[Ranked]:
    """The editions the cover does not tell apart: the best one and those less than ``LEAD`` behind it (``[]`` when no cover is alike enough)."""
    scored = sorted((r for r in ranked if r.score is not None), key=lambda r: -r.score)
    if not scored or scored[0].score < MIN_SCORE:
        return []
    return [r for r in scored if r is scored[0] or scored[0].score - r.score < LEAD]


def closest(ranked: list[Ranked], original: dict) -> Optional[Ranked]:
    """For a file that is surely not the ``original`` though the cover does not tell its reprints apart (they share a drawing): the best of them, to be used
    until you choose, since the original's cover is the one that is known to be wrong. ``None`` when one is clear (:func:`suggest`) or the original is not ruled out."""
    alike, first = tied(ranked), next((r for r in ranked if r.edition is original), None)
    if len(alike) < 2 or suggest(ranked) or first is None or first.score is None or alike[0].score - first.score < LEAD:
        return None
    return alike[0]


def too_alike(ranked: list[Ranked], used: Ranked) -> str:
    """Why the edition is still a question (after :data:`UNCLEAR`)."""
    names = ", ".join(f"{name(r.edition)} {r.score:.0f}%" for r in tied(ranked))
    return f"its cover is not the original's, and these are too alike to tell: {names}. {name(used.edition)} is used until you choose"


def still_open(library, settings, path) -> Optional[str]:
    """The question of a file whose edition is the closest of several that are alike (``None``: its edition is clear, or yours). Offline; reads its first page."""
    row = library.get_file(path)
    if row is None or not row.get("edition") or picked_by_hand(library, row):
        return None
    options, ranked, _ = suggestion_for(library, settings, row)
    best = closest(ranked, options[0]) if len(options) > 1 else None
    used = next((r for r in ranked if str(r.edition["id"]) == str(row["edition"])), None)
    return UNCLEAR + too_alike(ranked, used) if best and used else None


def picked_by_hand(library, row: Optional[dict]) -> bool:
    """Did you choose this file's edition yourself? (The mark outlives a link to another album, which forgets the edition: both are needed.)"""
    return bool(row and row.get("edition") and BY_HAND in library.attrs_of("file", row["id"]))


def closer(found: "Found") -> Optional[Ranked]:
    """For a file that already has an edition: the other edition its cover is clearly closer to, else ``None``. Both covers must have been compared
    (a chosen edition with no picture on disk is never second-guessed)."""
    chosen = next((r for r in found.ranked if str(r.edition["id"]) == str(found.row.get("edition"))), None)
    best = found.best
    if chosen is None or chosen.score is None or best is None or best is chosen:
        return None
    return best if best.score - chosen.score >= SWITCH_LEAD else None


def local_cover(row: dict) -> Optional[bytes]:
    try:
        return covers.front_cover(row["path"], row["format"])
    except (covers.CoverError, OSError, covers.CoverUnavailable):
        return None


def suggestion_for(library, settings, row: dict) -> tuple[list[dict], list[Ranked], Optional[Ranked]]:
    """(the album's editions, them ranked by the file's cover, the clear suggestion or ``None``) for one library file. Reads the file's first page."""
    album = library.get_album(row["album_id"]) if row.get("album_id") is not None else None
    editions = editions_of(library, album)
    if len(editions) < 2:
        return editions, [Ranked(e, None, None) for e in editions], None
    ranked = rank(settings, album, editions, local_cover(row), row.get("page_count"))
    return editions, ranked, suggest(ranked)


@dataclass
class Found:
    row: dict
    album: dict
    options: list
    ranked: list
    best: Optional[Ranked]


def scan(library, settings, terms=(), progress=lambda found: None):
    """The files whose album has several editions, each with the edition its cover looks like (offline: the covers on disk). ``terms``: the same
    query as ``bdnex ls --files``. A file with no album, or whose album has one edition, is not listed."""
    seen: dict[int, tuple[dict, list]] = {}
    for row in library.query(list(terms), files=True):
        album_id = row.get("album_id") if row.get("album_id") is not None else row.get("id")
        if album_id is None:
            continue
        if album_id not in seen:
            album = library.get_album(album_id)
            seen[album_id] = (album, editions_of(library, album))
        album, options = seen[album_id]
        if len(options) < 2:
            continue
        full = library.file_by_id(row["file_id"]) if "file_id" in row else row
        ranked = rank(settings, album, options, local_cover(full), full.get("page_count"))
        found = Found(full, album, options, ranked, suggest(ranked))
        progress(found)
        yield found


def choose(library, path, edition_id: Optional[str], by_hand: bool = False) -> None:
    """Say which edition a file is (``None`` = not chosen). The edition must be one the album has. ``by_hand``: you picked it, which is remembered."""
    row = library.get_file(path)
    if row is None:
        raise KeyError(f"{path} is not in the library")
    if edition_id is not None:
        album = library.get_album(row["album_id"]) if row.get("album_id") is not None else None
        if find(editions_of(library, album), edition_id) is None:
            raise ValueError(f"the album of this file has no edition {edition_id}")
        edition_id = str(edition_id)
    with library.change():
        library.set_file_fields(path, edition=edition_id)
        if by_hand and edition_id is not None:
            library.set_attr("file", row["id"], BY_HAND)
        else:
            library.remove_attr("file", row["id"], BY_HAND)
        if edition_id is not None and (row.get("review") or "").startswith(UNCLEAR):
            library.clear_review(path)  # that was the question, and this is the answer
    if is_another_book(library, library.get_file(path)):
        library.set_file_fields(path, spare=0)  # a different edition is not a spare copy of the main file: it is another book


# -- what a screen shows  ------------------------------------------------------------------------
def _item(settings, album: dict, edition: dict, ranked: Optional[Ranked], chosen: Optional[str]) -> dict[str, Any]:
    return {"id": str(edition["id"]), "name": name(edition), "text": describe(edition), "label": edition.get("label"),
            "publisher": edition.get("publisher"), "date": short_date(edition.get("date")), "printed": edition.get("printed"),
            "isbn": edition.get("isbn"), "pages": edition.get("pages"), "weight": edition.get("weight"), "format": edition.get("format"),
            "original": bool(edition.get("badge")), "cover_url": edition.get("cover_url"),
            "has_cover": cover_file(settings, album, edition) is not None,
            "score": ranked.score if ranked else None, "pages_agree": ranked.pages_agree if ranked else None,
            "chosen": str(edition["id"]) == str(chosen) if chosen else False}


def panel(settings, lib, row: dict) -> dict[str, Any]:
    """Everything the page needs to choose the edition of one file."""
    album = lib.get_album(row["album_id"]) if row.get("album_id") is not None else None
    options, ranked, best = suggestion_for(lib, settings, row)
    by_id = {str(r.edition["id"]): r for r in ranked}
    order = [r.edition for r in ranked] if any(r.score is not None for r in ranked) else options  # best cover first once there is something to compare
    return {"file": {"id": row["id"], "name": Path(row["path"]).name, "pages": row.get("page_count"), "edition": row.get("edition")},
            "album": {"id": album["id"], "title": album["title"], "series": album.get("series"), "volume": album.get("volume")} if album else None,
            "editions": [_item(settings, album, e, by_id.get(str(e["id"])), row.get("edition")) for e in order] if album else [],
            "suggestion": {"id": str(best.edition["id"]), "name": name(best.edition), "score": best.score} if best else None,
            "missing": len(missing_covers(settings, album, options)) if album else 0}


