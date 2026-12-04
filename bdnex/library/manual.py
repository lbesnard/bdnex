"""Albums written by hand, for a comic the site does not know (``source`` = ``manual``): a form, the albums it makes, the file linked.

The review screen's ``e`` key fills the form for one file (or for several files of one series). Nothing here fetches anything;
the album is an ordinary library album, so ``bdnex write`` / ``ls`` / ``check`` treat it like any other.
"""

from __future__ import annotations

import dataclasses
import os
import re
import uuid
from typing import Any, Optional

from bdnex.library import AlbumInfo, Library, SeriesInfo
from bdnex.library.models import CREDIT_ROLES, SITE_KEYS, effective, to_store
from bdnex.library.query import fold

MANUAL = "manual"

# the credit roles of the form: their key (lower case, as typed) -> one of CREDIT_ROLES ("artist" is bdnex's own word for Penciller)
CREDIT_KEYS = {"writer": "Writer", "artist": "Penciller", "inker": "Inker", "colorist": "Colorist",
              "letterer": "Letterer", "coverartist": "CoverArtist"}

# the form: key, label, hint
FIELDS = (
    ("series", "Series", "empty = a one-shot"),
    ("volume", "Volume", "a number"),
    ("alternate_number", "Special", "Hors-série, Intégrale... when there is no number"),
    ("title", "Title", "empty = the series and the volume"),
    ("subseries", "Subfolder", "a subfolder inside the series, for an album the site does not list"),
    ("collection", "Collection", "what is used: the site's, until you change it; empty = none"),
    ("cycle", "Cycle", "what is used: the site's, until you change it; empty = none"),
    ("category", "Category", "BD, Manga, Comics...: `$category` in the path templates"),
    ("publisher", "Publisher", ""),
    ("isbn", "ISBN", ""),
    ("year", "Year", "four digits"),
    ("month", "Month", "1 to 12"),
    ("day", "Day", "1 to 31"),
    ("language", "Language", "a code, e.g. fr"),
    ("format", "Format", ""),
    ("pages", "Pages", "a number"),
    ("writer", "Writer(s)", "separate people with ;  (a name is Last, First)"),
    ("artist", "Artist(s)", "separate people with ;  (a name is Last, First)"),
    ("inker", "Inker(s)", "separate people with ;  (a name is Last, First)"),
    ("colorist", "Colorist(s)", "separate people with ;  (a name is Last, First)"),
    ("letterer", "Letterer(s)", "separate people with ;  (a name is Last, First)"),
    ("coverartist", "Cover artist(s)", "separate people with ;  (a name is Last, First)"),
    ("genres", "Genres", "separate with , or ;"),
    ("summary", "Summary", ""),
)
# what files of one series have in common (volume, the special tag, title, subfolder, cycle, isbn, pages, month and day vary file to file)
SHARED = ("series", "collection", "category", "publisher", "year", "language", "format", *CREDIT_KEYS, "genres", "summary")


class FormError(ValueError):
    """What is wrong with the form, in words."""


def _names(text: str) -> list[str]:
    """A list typed in a form (the genres): separated by `;` when there is one, else by `,`. People go through :func:`_people`."""
    text = text or ""
    return [name.strip() for name in re.split(r"[;]" if ";" in text else r"[,]", text) if name.strip()]


def _people(text: str) -> list[str]:
    """Names of people typed in a form: separated by `;` only. A name is written `Last, First` (as the site and the library have it: 85% of the people have
    that comma), so `Giraud, Jean` is one person, as in `bdnex edit --set`; two people are `Giraud, Jean; Moebius`."""
    return [name.strip() for name in (text or "").split(";") if name.strip()]


def _number(text: str, what: str, low: int, high: int) -> Optional[int]:
    text = (text or "").strip()
    if not text:
        return None
    if not text.isdigit() or not low <= int(text) <= high:
        raise FormError(f"{what} must be a number from {low} to {high}")
    return int(text)


def guess(path: str) -> dict[str, str]:
    """A first form for a file, from its folder and name: the series is the folder, the volume the number in the name."""
    from bdnex.importer.folders import title_and_volume

    _, volume = title_and_volume(path)
    folder = os.path.basename(os.path.dirname(path))
    return {"series": folder, "volume": "" if volume is None else str(volume)}


def _str(album: dict[str, Any], key: str) -> str:
    return "" if album.get(key) is None else str(album[key])


def form_of(library: Library, album_id: int) -> dict[str, str]:
    """The form of an album already written by hand (to edit it)."""
    album = library.get_album(album_id) or {}
    credits = album.get("credits") or {}
    values = {key: _str(album, key) for key in ("series", "volume", "alternate_number", "title", "subseries", "category",
                                                  "publisher", "isbn", "year", "month", "day", "language", "format", "pages", "summary")}
    values.update({key: effective(album, key) for key in SITE_KEYS})  # the value in use: yours, else the site's
    values.update({key: "; ".join(credits.get(role, [])) for key, role in CREDIT_KEYS.items()})
    values["genres"] = "; ".join(album.get("genres") or [])
    return values


def form_of_info(info: AlbumInfo) -> dict[str, str]:
    """The form's values for a freshly read album (what the site says, no hand edit on it)."""
    values = {key: "" if getattr(info, key, None) is None else str(getattr(info, key))
              for key in ("volume", "alternate_number", "title", "subseries", "category", "publisher", "isbn", "year", "month", "day",
                          "language", "format", "pages", "summary")}
    values["series"] = info.series.name if info.series else ""
    values.update({key: effective({"extra": info.extra, key: getattr(info, key, None)}, key) for key in SITE_KEYS})
    values.update({key: "; ".join(info.credits.get(role, [])) for key, role in CREDIT_KEYS.items()})
    values["genres"] = "; ".join(info.genres or [])
    return values


def site_form(settings, library: Library, album_id: Optional[int]) -> Optional[dict[str, str]]:
    """What the site says for this album, read from the page stored in the library (offline, nothing is requested), in the form's keys.
    ``None`` for an album written by hand, or whose page is not stored: there is nothing to go back to."""
    album = library.get_album(album_id) if album_id is not None else None
    if not album or album.get("source") == MANUAL or not album.get("url"):
        return None
    from bdnex.importer.registry import create_source, offline_settings

    try:
        source = create_source(settings.source, library, offline_settings(settings))
        if not library.cache_has(source.name, "album", album["url"]):
            return None
        return form_of_info(source.album_info(album["url"]))
    except Exception:
        return None


def forget_edits(library: Library, album_id: int, keys: list[str]) -> None:
    """After a field was put back to the site's value: your edit of it is forgotten too, so the site's value is the one in use again (a later
    re-read of the page changes it with the site, not with an old edit). ``keys``: the form's keys."""
    album = library.get_album(album_id) or {}
    edits = dict(album.get("extra", {}).get("edits", {}))
    credits = dict(edits.get("credits", {}))
    for key in keys:
        if key in CREDIT_KEYS:
            credits.pop(CREDIT_KEYS[key], None)
        elif key == "genres":
            edits.pop("genres", None)
        elif key in library.EDIT_SCALARS:
            edits.pop(key, None)
    if "credits" in edits:
        if credits:
            edits["credits"] = credits
        else:
            edits.pop("credits")
    with library.conn:
        for key in keys:
            if key in SITE_KEYS:  # the site's own value is read from the page: no value of ours
                library.conn.execute(f"UPDATE albums SET {key} = NULL WHERE id = ?", (album_id,))
        library._store_edits(album_id, edits)


def is_site_album(library: Library, album_id: Optional[int]) -> bool:
    """An album that came from the site (so a field can go back to what the site says)."""
    album = library.get_album(album_id) if album_id is not None else None
    return bool(album) and album.get("source") != MANUAL and bool(album.get("url"))


def is_manual(library: Library, album_id: Optional[int]) -> bool:
    return album_id is not None and (library.get_album(album_id) or {}).get("source") == MANUAL


def series_key(name: str) -> str:
    """The source id of a series written by hand: a readable slug and a short hash of the exact name, so that "C++" and "C#"
    (or two names made only of symbols) are two series, and one name is always one series."""
    import hashlib

    slug = re.sub(r"[^a-z0-9]+", "-", fold(name)).strip("-")
    return f"manual-{slug}-{hashlib.sha1(name.strip().casefold().encode()).hexdigest()[:6]}"


def _text(values: dict[str, str], key: str) -> Optional[str]:
    return (values.get(key) or "").strip() or None


def _info(values: dict[str, str], path: str, volume: Optional[int]) -> AlbumInfo:
    series = (values.get("series") or "").strip()
    title = (values.get("title") or "").strip()
    if not title:
        title = (f"{series} - T{volume:02d}" if series and volume is not None else series
                 or os.path.splitext(os.path.basename(path))[0])
    credits = {role: _people(values.get(key, "")) for key, role in CREDIT_KEYS.items()}
    credits = {role: names for role, names in credits.items() if names}
    return AlbumInfo(
        MANUAL, uuid.uuid4().hex[:12], title,
        series=SeriesInfo(MANUAL, series_key(series), series) if series else None,
        volume=volume, alternate_number=_text(values, "alternate_number"),
        publisher=_text(values, "publisher"), isbn=_text(values, "isbn"),
        year=_number(values.get("year", ""), "the year", 1000, 9999),
        month=_number(values.get("month", ""), "the month", 1, 12),
        day=_number(values.get("day", ""), "the day", 1, 31),
        pages=_number(values.get("pages", ""), "the pages", 0, 99999),
        language=_text(values, "language"), format=_text(values, "format"), subseries=_text(values, "subseries"),
        collection=_text(values, "collection"), cycle=_text(values, "cycle"), category=_text(values, "category"),
        summary=_text(values, "summary"), credits=credits, genres=_names(values.get("genres", "")))


def check(values: dict[str, str], series: bool = False) -> None:
    """Raise :class:`FormError` for what :func:`create` / :func:`update` would refuse, without touching the library: a form can say so
    before it closes (a bad year used to be found after the form was gone, and everything typed was lost)."""
    if series and not (values.get("series") or "").strip():
        raise FormError("a series needs its name")
    _info(values, "", _number(values.get("volume", ""), "the volume", 0, 9999))


def create(library: Library, path: str, values: dict[str, str], volume: Optional[int] = None) -> int:
    """A new album from the form, linked to the file (the file keeps no other album). Returns the album id."""
    if volume is None:
        volume = _number(values.get("volume", ""), "the volume", 0, 9999)
    info = _info(values, path, volume)
    if info.series is not None:  # a series already written by hand under this name (an older id, or one renamed to it) is the one
        row = library.conn.execute("SELECT source_id FROM series WHERE source = ? AND name = ? COLLATE NOCASE",
                                   (MANUAL, info.series.name)).fetchone()
        if row:
            info = dataclasses.replace(info, series=dataclasses.replace(info.series, source_id=row["source_id"]))
    album_id = library.add_album(info)
    if library.get_file(path) is None:  # a file the import skipped has no record yet: register it (read once) with the link
        library.add_file(path, album_id)
    library.set_file_album(path, album_id)
    library.clear_review(path)
    return album_id


def update(library: Library, album_id: int, values: dict[str, str]) -> None:
    """Change an album written by hand from the form (a new series name renames the series of all its manual albums)."""
    album = library.get_album(album_id) or {}
    new = _info(values, "", _number(values.get("volume", ""), "the volume", 0, 9999))
    changes: dict[str, Any] = {"title": new.title if (values.get("title") or "").strip() else album.get("title"),
                               "volume": new.volume, "alternate_number": new.alternate_number, "publisher": new.publisher,
                               "isbn": new.isbn, "year": new.year, "month": new.month, "day": new.day, "pages": new.pages,
                               "language": new.language, "format": new.format, "subseries": new.subseries,
                               "collection": new.collection, "cycle": new.cycle, "category": new.category,
                               "summary": new.summary, "genres": new.genres,
                               "credits": {role: new.credits.get(role, []) for role in CREDIT_ROLES}}
    series_kind = album.get("kind") == "series"
    if series_kind and new.series is not None and new.series.name != album.get("series"):
        changes["series"] = new.series.name  # (a rename: every album of the series)
    for key in SITE_KEYS:  # the form shows the value in use: the same text is no change, an emptied field is "none" when the site has a value
        changed, value = to_store(album, key, changes.pop(key))
        if changed:
            changes[key] = value
    library.edit_album(album_id, changes)
    # the form's series decides what the album is: emptied, it is a one-shot (only this album leaves its series); filled on a one-shot, a series album
    if series_kind and new.series is None:
        library.make_oneshot(album_id)
    elif not series_kind and new.series is not None:
        library.assign_series(album_id, new.series.name)


def create_series(library: Library, files: list[tuple[str, Optional[int]]], values: dict[str, str]) -> list[int]:
    """One album per file, all of one series with what the form says, each with its own volume. ``files``: (path, volume)."""
    if not (values.get("series") or "").strip():
        raise FormError("a series needs its name")
    done = []
    for path, volume in files:
        done.append(create(library, path, {**values, "title": "", "volume": ""}, volume))
    return done
