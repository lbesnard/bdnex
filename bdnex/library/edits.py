"""Editing an album by hand: what a valid value is, what a filled form changes, and how the change reads.

The terminal (`bdnex edit`), the web page and the form for many files all go through here, so they never disagree.
"""

from __future__ import annotations

from typing import Any

from bdnex import describe
from bdnex.library.models import CREDIT_ROLES, SITE_KEYS, effective, to_store


MAX_BULK = 2000  # albums one edit may change (the web page has the same limit)
INT_FIELDS = {"volume": (0, 9999), "year": (0, 9999), "month": (1, 12), "day": (1, 31), "pages": (0, 99999)}
TEXT_FIELDS = ("title", "alternate_number", "publisher", "language", "format", "isbn", "subseries", "collection", "cycle", "category", "summary")


ORDER = ("series", "volume", "title", "alternate_number", "publisher", "year", "month", "day", "pages",
         "language", "format", "isbn", "subseries", "collection", "cycle", "category", "summary", "credits", "genres")


def album_document(album: dict[str, Any]) -> dict[str, Any]:
    doc: dict[str, Any] = {"id": album["id"]}
    for key in ORDER:
        if key == "series" and album["kind"] != "series":
            continue
        if key == "credits":
            doc[key] = {role: list(names) for role, names in album["credits"].items()}
        elif key == "genres":
            doc[key] = list(album["genres"])
        elif key in SITE_KEYS:
            doc[key] = effective(album, key) or None  # the value in use (yours, else the site's)
        else:
            doc[key] = album.get(key)
    return doc
LONGEST = {"summary": 20000}  # characters; every other text field
LONGEST_OTHER = 1000
QUOTE_IT = ("isbn", "alternate_number")  # YAML reads 0123456 as octal and 1.10 as 1.1: text that looks like a number must be quoted


def _scalar(key: str, value: Any, errors: list[str], where: str) -> Any:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if key in QUOTE_IT and isinstance(value, (int, float)) and not isinstance(value, bool):
        errors.append(f"{where}: {key} {value!r} would lose its digits as a number: put it in quotes (\"{value}\")")
        return None
    if isinstance(value, str) and key not in INT_FIELDS:
        problem = text_problem(key, value)
        if problem:
            errors.append(f"{where}: {problem}")
            return None
    if key in INT_FIELDS:
        lo, hi = INT_FIELDS[key]
        if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
            errors.append(f"{where}: {key} must be a whole number between {lo} and {hi}, not {value!r}")
            return None
        return value
    if isinstance(value, (dict, list)) or isinstance(value, bool):
        errors.append(f"{where}: {key} must be text, not {value!r}")
        return None
    return str(value).strip()


def text_problem(key: str, value: str) -> str:
    """Why a text value can not be stored ("" when it can): a name or title is one line without control characters."""
    limit = LONGEST.get(key, LONGEST_OTHER)
    if len(value) > limit:
        return f"{key} is {len(value)} characters long (at most {limit})"
    if any(ord(c) < 32 and not (c == "\n" and key == "summary") or ord(c) == 127 for c in value):
        return f"{key} must be on one line, without control characters"
    return ""


def canonical_role(role: str) -> str:
    """``writer`` -> ``Writer``: the ComicInfo roles, whatever the case. ``""`` when it is not one (an existing odd role is only
    ever refused when it is being changed, so a library that already has one can still be edited)."""
    known = {name.casefold(): name for name in (*CREDIT_ROLES, "Translator")}  # (the site's "Traduction")
    return known.get(role.strip().casefold(), "")


def _names(value: Any, errors: list[str], where: str) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        value = [part for part in value.split(";")]  # one string is a list too, as with --set: "A; B" is two people
    items = value
    if not isinstance(items, list) or not all(isinstance(i, (str, int, float)) for i in items):
        errors.append(f"{where}: expected a list of names, not {value!r}")
        return []
    return [str(i).strip() for i in items if str(i).strip()]


def doc_changes(album: dict[str, Any], doc: dict[str, Any], errors: list[str]) -> dict[str, Any]:
    """What ``doc`` (the edited form of ``album``) changes. Fields missing from ``doc`` are kept."""
    where = describe.label(album)
    change: dict[str, Any] = {}
    unknown = set(doc) - {"id", *ORDER}
    if unknown:
        errors.append(f"{where}: unknown field(s) {', '.join(sorted(map(str, unknown)))}")
    for key in ORDER:
        if key not in doc:
            continue  # a deleted line means "keep"
        value = doc[key]
        if key == "series":
            if album["kind"] != "series":
                errors.append(f"{where}: a one-shot has no series")
                continue
            name = _scalar(key, value, errors, where)
            if not name:
                errors.append(f"{where}: series can not be empty (the web page has a Kind choice to make it a one-shot)")
            elif name != album["series"]:
                change["series"] = name
        elif key == "credits":
            if not isinstance(value, dict):
                errors.append(f"{where}: credits must be `Role: [names]` lines")
                continue
            new = {}
            for role, names in value.items():
                listed = _names(names, errors, f"{where}: {role}")
                if str(role) not in album["credits"]:  # a role being added must be one of the known ones
                    fixed = canonical_role(str(role))
                    if not fixed:
                        errors.append(f"{where}: {str(role)!r} is not a credit role (one of {', '.join(CREDIT_ROLES)})")
                        continue
                    role = fixed
                new[str(role)] = listed
            diff = {role: names for role, names in new.items() if names != album["credits"].get(role, [])}
            if diff:
                change["credits"] = diff
        elif key == "genres":
            genres = _names(value, errors, f"{where}: genres")
            if genres != album["genres"]:
                change["genres"] = genres
        elif key in SITE_KEYS:  # the value in use is yours, else the site's: the same text is no change, an empty one is "none"
            changed, stored = to_store(album, key, _scalar(key, value, errors, where))
            if changed:
                change[key] = stored
        else:
            new_value = _scalar(key, value, errors, where)
            if new_value != (album.get(key) or None):
                change[key] = new_value
    return change


def describe_changes(albums: dict[int, dict[str, Any]], changes: dict[int, dict[str, Any]]) -> list[str]:
    lines = []
    for album_id, change in changes.items():
        album = albums[album_id]
        lines.append(describe.label(album))
        for key, value in change.items():
            if key == "credits":
                for role, names in value.items():
                    lines.append(f"    {role}: {', '.join(album['credits'].get(role, [])) or '-'} -> {', '.join(names) or '-'}")
            elif key == "genres":
                lines.append(f"    genres: {', '.join(album['genres']) or '-'} -> {', '.join(value) or '-'}")
            else:
                suffix = "  (renames the series for all its albums)" if key == "series" else ""
                before = effective(album, key) if key in SITE_KEYS else album.get(key)
                lines.append(f"    {key}: {before!r} -> {value!r}{suffix}")
    return lines


def parse_assignments(items: list[str]) -> dict[str, Any]:
    """``--set publisher=Soleil --set genres="Humour; Fantasy" --set credits.Writer="A; B"``."""
    changes: dict[str, Any] = {}
    for item in items:
        key, sep, value = item.partition("=")
        key, value = key.strip(), value.strip()
        if not sep or not key:
            raise ValueError(f"{item!r}: use KEY=VALUE")
        if key.startswith("credits."):
            role = key.split(".", 1)[1].strip()
            changes.setdefault("credits", {})[role] = [n.strip() for n in value.split(";") if n.strip()]  # (the role is checked per album)
        elif key == "genres":
            changes["genres"] = [g.strip() for g in value.split(";") if g.strip()]
        elif key in INT_FIELDS:
            if value and not value.isdigit():
                raise ValueError(f"{key} must be a whole number, not {value!r}")
            changes[key] = int(value) if value else None
        elif key == "series" or key in TEXT_FIELDS:
            problem = text_problem(key, value)
            if problem:
                raise ValueError(problem)
            changes[key] = value or None
        else:
            raise ValueError(f"unknown field {key!r} (fields: {', '.join(ORDER)}; credits.ROLE)")
    return changes
