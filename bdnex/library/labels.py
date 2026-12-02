"""The names offered for "another version of this album" (Noir et blanc, Autres couleurs, Dossier...): one list for the terminal screen and the web page.

It is the names of the configuration (``duplicates.version_labels``) and the names people typed and chose to remember. Those are kept in the
library's ``meta`` (one JSON list: no schema change), so a name typed once is offered next time, everywhere. A name of the configuration is changed
in the configuration (the Settings page); a remembered one can be forgotten here.
"""

from __future__ import annotations

import json

KEY = "duplicates.version_labels"
MAX_LENGTH = 60  # it goes into the title of an album and into a file name


def clean(name: str) -> str:
    """The name as it is kept: spaces squeezed, nothing at the ends."""
    return " ".join(str(name).split())


def remembered(library) -> list[str]:
    try:
        found = json.loads(library.get_meta(KEY) or "[]")
    except ValueError:
        return []
    return [clean(name) for name in found if isinstance(name, str) and clean(name)] if isinstance(found, list) else []


def version_labels(settings, library) -> list[str]:
    """The names to offer: the configuration's first, then the remembered ones (a name is never listed twice, whatever its case)."""
    names: list[str] = []
    seen: set[str] = set()
    for name in [*settings.duplicates.version_labels, *remembered(library)]:
        name = clean(name)
        if name and name.casefold() not in seen:
            seen.add(name.casefold())
            names.append(name)
    return names


def is_new(settings, library, name: str) -> bool:
    name = clean(name)
    return bool(name) and name.casefold() not in {known.casefold() for known in version_labels(settings, library)}


def remember(library, name: str) -> bool:
    """Keep ``name`` for next time. ``False``: it was known already. A name that cannot be a part of a title is refused (``ValueError``)."""
    name = clean(name)
    if not name:
        raise ValueError("a name is needed")
    if len(name) > MAX_LENGTH or not name.isprintable():
        raise ValueError(f"a name is at most {MAX_LENGTH} letters, without special characters")
    kept = remembered(library)
    if name.casefold() in {known.casefold() for known in kept}:
        return False
    library.set_meta(KEY, json.dumps([*kept, name], ensure_ascii=False))
    return True


def forget(library, name: str) -> bool:
    """Stop offering a remembered name (one of the configuration is not touched). ``False``: it was not remembered."""
    name = clean(name)
    kept = remembered(library)
    left = [known for known in kept if known.casefold() != name.casefold()]
    if len(left) == len(kept):
        return False
    library.set_meta(KEY, json.dumps(left, ensure_ascii=False))
    return True
