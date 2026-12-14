"""Change many files at once from one form: what they share, what to set on all of them, a volume each.

The form of the review screen (``ui/review_tui.BulkScreen``) is thin: it shows :func:`shared` (the value every album agrees on, or nothing when
they differ), collects only the fields the person changed, and calls :func:`apply`. The checks are ``bdnex edit``'s own
(``edit_cmd.doc_changes``), so the terminal, the web page and this form never disagree on what a valid value is. Everything is checked
first: when one file is refused, nothing is written.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from bdnex.library import manual
from bdnex.library.review_batch import CHECKED

SERIES, ONESHOT = "series", "oneshot"
NOT_A_CHANGE = ("series",)  # handled apart: it moves the album to a series, it does not rename the old one


@dataclass
class Target:
    path: str
    album_id: Optional[int] = None
    file_id: Optional[int] = None


@dataclass
class Outcome:
    changed: int = 0  # albums whose fields, volume, series or kind changed
    created: int = 0  # hand-written albums made for files that had none
    split: int = 0  # files given an album of their own, because they share a site page with a file of another number
    marked: int = 0  # files marked reviewed
    skipped: list[str] = field(default_factory=list)  # files left alone: they have no album, and the form gives no title or series to make one
    problems: list[str] = field(default_factory=list)  # why nothing was written (or what was skipped)

    @property
    def ok(self) -> bool:
        return not self.problems


def shared(library, album_ids: list[int]) -> dict[str, Optional[str]]:
    """For every field of the form: the value all these albums have, ``""`` when they all have none, ``None`` when they differ."""
    forms = [manual.form_of(library, album_id) for album_id in album_ids if album_id is not None]
    if not forms:
        return {}
    out: dict[str, Optional[str]] = {}
    for key in forms[0]:
        values = {form.get(key, "") for form in forms}
        out[key] = values.pop() if len(values) == 1 else None
    out["kind"] = _same({(library.get_album(a) or {}).get("kind") if a is not None else None for a in album_ids})  # (a file with no album differs from the rest)
    return out


def _same(values: set) -> Optional[str]:
    return values.pop() if len(values) == 1 else None


def _doc(values: dict[str, str]) -> dict[str, Any]:
    """The fields of the form as ``edit_cmd.doc_changes`` reads them (credits as ``{role: [names]}``, genres as a list)."""
    from bdnex.ui.edit_cmd import INT_FIELDS  # (not at the top: the command imports the library)

    doc: dict[str, Any] = {}
    credits: dict[str, list[str]] = {}
    for key, value in values.items():
        if key in NOT_A_CHANGE:
            continue
        if key in manual.CREDIT_KEYS:
            credits[manual.CREDIT_KEYS[key]] = manual._people(value)
        elif key == "genres":
            doc["genres"] = manual._names(value)
        elif key in INT_FIELDS and value.strip().isascii() and value.strip().isdigit():
            doc[key] = int(value)  # the check wants a number; text that is not one stays text, and is refused in words
        else:
            doc[key] = value.strip() or None
    if credits:
        doc["credits"] = credits
    return doc


def apply(library, targets: list[Target], values: dict[str, str], kind: Optional[str] = None,
          volumes: Optional[dict[str, Optional[int]]] = None, mark: Optional[bool] = None, specials: Optional[dict[str, Optional[str]]] = None,
          restore: Optional[list[str]] = None, site_of=None, own: bool = False, check_only: bool = False) -> Outcome:
    """Set ``values`` (only the fields to change; an empty text clears a field) on the albums of ``targets``.

    ``kind``: ``"series"`` (the albums join the series named in ``values["series"]``), ``"oneshot"`` (they leave their series) or ``None``
    (as they are; a ``series`` value still moves them to that series). ``volumes``: ``{path: volume}``; ``specials``: ``{path: "HS 1"}``, what the
    site calls a tome that has no number (a hors-série, an intégrale: `alternate_number`; a file is numbered or special, so the screen gives both). A file without album gets a
    hand-written one when it is asked to become a series album or has a title (or when none of the files has an album: then each gets one titled after
    its file name, so what was typed is not lost); otherwise it is left alone and named in ``skipped``
    (the others are still changed: nothing is half done, a refusal happens before anything is written). ``mark``: the files are marked
    reviewed (their match confirmed); ``None``, the default, marks them only when the form says which album they are (a series, a title, a
    volume, the kind): a category, a collection or a publisher says nothing about the match, so those edits never confirm anything. ``restore``: fields to put back to what the site says, for each album its own (``site_of(album_id)``: the form's values read from the
    stored page, or ``None``: that album is left alone). ``own``: a file that shares its album with files outside the selection gets an album of its
    own (a copy) first, so only the selection changes; a *number* typed for such a file does it anyway (another number is another book).
    Nothing is written when something is refused. ``check_only``: stop there, with the problems found (a library opened read-only is enough): the
    web page checks a form this way before it queues the change behind a running task."""
    from bdnex.ui import edit_cmd

    out = Outcome()
    volumes, specials = volumes or {}, specials or {}
    series = (values.get("series") or "").strip()
    if kind not in (None, SERIES, ONESHOT):
        out.problems.append(f"unknown kind {kind!r}")
        return out
    if kind == SERIES and not series:
        out.problems.append("name the series (the albums join it)")
        return out
    errors: list[str] = []
    doc = _doc(values)
    plan = []  # (target, album or None, changes)
    seen_volume: dict[int, Optional[int]] = {}
    chosen = {t.path for t in targets}
    sharing = lambda album: any(f["path"] not in chosen for f in library.files_for_album(album["id"]))  # noqa: E731 (a file of the album is not in the selection)
    splits: dict[str, tuple] = {}  # path -> (volume, special) of a file that shares its album with a file of another number
    loose_only = all(t.album_id is None or library.get_album(t.album_id) is None for t in targets)  # nothing here has an album: there is nothing else to change
    for target in targets:
        album = library.get_album(target.album_id) if target.album_id is not None else None
        if album is None:
            if not (kind == SERIES or (values.get("title") or "").strip() or loose_only):
                out.skipped.append(_name(target))  # (no album to put the values on: said, and the others go on)
                continue
            try:
                manual.check({**{k: v for k, v in values.items() if k not in manual.CREDIT_KEYS or v}, "title": values.get("title", "")},
                             series=kind == SERIES)
            except manual.FormError as err:
                errors.append(f"{_name(target)}: {err}")
                continue
            plan.append((target, None, {}))
            continue
        problems: list[str] = []
        changes = edit_cmd.doc_changes(album, doc, problems) if doc else {}
        site = site_of(album["id"]) if restore and site_of is not None else None
        if site:  # its own site value for each album; a field typed in the same form wins
            back = _doc({key: site.get(key, "") for key in restore if key not in values})
            changes = {**edit_cmd.doc_changes(album, back, problems), **changes} if back else changes
        if target.path in volumes or target.path in specials:
            volume, special = volumes.get(target.path, album.get("volume")), specials.get(target.path, album.get("alternate_number"))
            changes_number = (volume, special or None) != (album.get("volume"), album.get("alternate_number") or None)
            if (album["id"] in seen_volume and seen_volume[album["id"]] != (volume, special)) or (changes_number and sharing(album)):
                splits[target.path] = (volume, special)  # two files of one album, two numbers (or other files keep the album): an album of its own
            else:
                seen_volume[album["id"]] = (volume, special)
                if volume != album.get("volume"):
                    changes["volume"] = volume
                if (special or None) != (album.get("alternate_number") or None):
                    changes["alternate_number"] = special or None
        errors.extend(problems)
        plan.append((target, album, changes))
    if errors:
        out.problems.extend(errors)
        return out
    if not plan:
        out.problems.append("nothing to change")
        return out
    if check_only:
        return out
    if mark is None:  # a form that says which album the files are is a review of the match; a category is not
        mark = bool(volumes or specials or kind or "series" in values or "title" in values or any(album is None for _, album, _ in plan))
    for target, album, changes in plan:
        if album is None:
            volume = volumes.get(target.path)
            manual.create(library, target.path, {**values, "series": series if kind == SERIES else "",
                                                 "alternate_number": specials.get(target.path) or values.get("alternate_number", "")}, volume)
            out.created += 1
            target.album_id = (library.get_file(target.path) or {}).get("album_id")
            _mark(library, target, out, mark)
            continue
        touched = bool(changes)
        if own and sharing(album):  # every change below is for the selection only: a copy of the album, with its own number if it has one
            from bdnex.library import twins

            volume, special = splits.pop(target.path, (album.get("volume"), album.get("alternate_number")))
            album = library.get_album(twins.own_album(library, target.path, volume, special))
            target.album_id, out.split, touched = album["id"], out.split + 1, True
        if changes:
            library.edit_album(album["id"], changes)
        if restore and site_of is not None and site_of(album["id"]):
            manual.forget_edits(library, album["id"], [key for key in restore if key not in values])
            touched = True
        if kind == ONESHOT and album["kind"] == SERIES:
            library.make_oneshot(album["id"])
            touched = True
        elif (kind == SERIES or series) and kind != ONESHOT and (album["kind"] != SERIES or album.get("series") != series):
            library.assign_series(album["id"], series)
            touched = True
        if target.path in splits:
            from bdnex.library import twins

            twins.own_album(library, target.path, *splits[target.path])
            out.split += 1
            touched = True
        out.changed += touched
        _mark(library, target, out, mark)
    return out


def _name(target: Target) -> str:
    return target.path.rsplit("/", 1)[-1]


def _mark(library, target: Target, out: Outcome, mark: bool) -> None:
    """The file was looked at and set by hand: it is reviewed, and a doubt about its match is settled."""
    if not mark:
        return
    from bdnex.ui.review_cmd import settle

    file = library.get_file(target.path) or {}
    if file.get("id") is None:
        return
    if file.get("album_id") is not None:
        settle(library, {"path": target.path}, "keep")
    library.set_attr("file", file["id"], CHECKED, "keep" if file.get("album_id") is not None else "leave")
    out.marked += 1
