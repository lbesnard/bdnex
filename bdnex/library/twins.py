"""Files that hold the same album, and what to do about each.

A second file for an album is a *spare version* (``files.spare``) and ``bdnex move`` sends it to the spare versions folder. It is one of:

* a **true duplicate**: trash it (it can be restored from the trash);
* a **different version** the site does not know (black and white, an older edition): :func:`keep_as_version` gives it an album of its own
  (hand-written, so it has its own number), linked to the first as its ``version`` (or ``child``); it goes on being placed in the spare
  versions folder when it is a version;
* a file that only needs its own number: :func:`own_album`;
* or **no duplicate at all**: it is linked to the wrong album: link it to the right one.

Nothing here reads page data.
"""

from __future__ import annotations

import os
from typing import Any, Optional


def keep_as_version(library, path: str, relation: str = "version", note: str = "", other_is_parent: bool = True) -> int:
    """The file is another version of its album (a black and white scan, an older edition the site does not list): it gets an album of its
    own, hand-written (a new number, ``manual`` source), with the same fields as the first, linked to it. Returns the new album's id.

    ``relation``: ``"version"`` or ``"child"``. ``other_is_parent``: the first album is the parent (the default); ``False``: the new
    album is the parent and the first one its child. ``note``: put after the title (``N&B``) so the two albums read differently."""
    from bdnex.library import manual

    file = library.get_file(path)
    if not file or file.get("album_id") is None:
        raise ValueError("this file has no album to be a version of")
    first = file["album_id"]
    form = manual.form_of(library, first)
    album = library.get_album(first) or {}
    if album.get("kind") != "series":
        form["series"] = ""  # a one-shot stays one
    title = form.get("title") or album.get("title") or ""
    form["title"] = f"{title} ({note.strip()})" if note.strip() else f"{title} (version)"
    volume = album.get("volume")
    new = manual.create(library, path, form, volume)
    library.set_file_fields(path, spare=0)  # it is the main file of its own album now
    if other_is_parent:
        library.set_relation(new, first, relation)
    else:
        library.set_relation(first, new, relation)
    return new


def own_album(library, path: str, volume: Optional[int] = None, special: Optional[str] = None) -> int:
    """Give a file an album of its own, a copy of the one it shares (same series, credits, summary, site address and cover), so it can have its
    own volume. Three files linked to one site page are one album: a number typed for one is the number of all three. The copy is hand-written
    (a ``manual`` album, in the same series by name); the others keep the first album. Returns the new album's id."""
    from bdnex.library import manual

    file = library.get_file(path)
    if not file or file.get("album_id") is None:
        raise ValueError("this file has no album to copy")
    first = library.get_album(file["album_id"]) or {}
    form = manual.form_of(library, first["id"])
    if first.get("kind") != "series":
        form["series"] = ""
    form["volume"], form["alternate_number"] = "" if volume is None else str(volume), special or ""
    form["title"] = first.get("title") or ""
    new = manual.create(library, path, form, volume)
    with library.conn:  # what the form has no field for: the page the copy comes from, its cover and ISBN
        library.conn.execute("UPDATE albums SET url = ?, cover_url = ?, isbn = COALESCE(isbn, ?) WHERE id = ?",
                             (first.get("url"), first.get("cover_url"), first.get("isbn"), new))
    library.set_file_fields(path, spare=0)  # the main file of its own album
    return new


def _file_ref(library, row: dict[str, Any]) -> dict[str, Any]:
    """A file as a link to it: the screens open it by its folder and id."""
    from bdnex.library import folders

    return {"file_id": row["id"], "name": os.path.basename(row["path"]), "path": row["path"], "folder": folders.folder_of_stored(library._store(row["path"])),
            "format": row.get("format"), "pages": row.get("page_count"), "size": row.get("size"), "spare": bool(row.get("spare"))}


def same_album(library, file: dict[str, Any]) -> Optional[dict[str, Any]]:
    """What a file is linked to, to see it and to go there: its album, **every file of that album** (this one marked, the main file first), and the
    version links of the album: what it is a version of (with that album's files) and its own versions (with theirs).
    ``None`` when the file has no album."""
    from bdnex.ui.describe import label

    album_id = file.get("album_id")
    if album_id is None:
        return None
    album = library.get_album(album_id) or {}
    files = sorted(library.files_for_album(album_id), key=lambda r: (bool(r.get("spare")), r["path"]))
    related = library.related_albums(album_id)

    def linked(ref: dict[str, Any]) -> dict[str, Any]:
        other = library.get_album(ref["id"]) or {}
        rows = sorted(library.files_for_album(ref["id"]), key=lambda r: (bool(r.get("spare")), r["path"]))
        return {"album_id": ref["id"], "label": label(other) if other else ref["title"], "relation": ref["relation"],
                "files": [_file_ref(library, row) for row in rows]}

    return {"album": {"id": album_id, "label": label(album) if album else "", "url": album.get("url")},
            "files": [{**_file_ref(library, row), "current": row["id"] == file["id"]} for row in files],
            "version_of": linked(related["parent"]) if related["parent"] else None,
            "versions": [linked(child) for child in related["children"]]}
