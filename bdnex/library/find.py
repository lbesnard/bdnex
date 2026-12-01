"""Find a file by a few letters, as fzf does: ``gun t3`` finds ``Gunnm - T03 - L'ange de la mort``.

Every word of the query must appear, its letters in order but not side by side, in the file's name, its series, its title, its folder or a name credited on its album. A
hit scores higher when its letters are together, start a word, or come early; the best come first. The whole library is weighed in memory
for each keystroke (a few tens of milliseconds for 20 000 files): no index to keep.
"""

from __future__ import annotations

import posixpath
import re
from typing import Optional

from bdnex.library import browse
from bdnex.library.query import fold

FIRST_STARTS = 6  # the places in the text a word may start from (the first letter of a word is usually the one that matters)


def score(word: str, text: str) -> Optional[int]:
    """How well ``word`` (already folded) matches ``text`` (folded): ``None`` when its letters are not all there in order."""
    if not word:
        return 0
    best: Optional[int] = None
    start, tried = text.find(word[0]), 0
    while start != -1 and tried < FIRST_STARTS:
        points, position, last, ok = 0, start, -2, True
        for letter in word:
            found = text.find(letter, position)
            if found == -1:
                ok = False
                break
            gap = found - last - 1
            points += 16
            if found == last + 1:
                points += 16  # side by side with the letter before
            if found == 0 or not text[found - 1].isalnum():
                points += 12  # the first letter of a word
            points -= min(gap * 3, 12) if last >= 0 else 0  # each skipped letter costs a little
            last, position = found, found + 1
        if ok:
            points -= start // 4  # early is better
            best = points if best is None or points > best else best
        start, tried = text.find(word[0], start + 1), tried + 1
    return best


_cache: dict = {"key": None, "rows": []}  # the folded text of every file, kept until the library file changes (a keystroke only scores it)


def _rows(library, strong: float) -> list[tuple]:
    """``(file_id, name, folder, album, level, haystack)`` for every file. Read once, then reused while the library file is unchanged: weighing
    the whole library from SQL on each keystroke made a search of 13 letters (13 requests) queue up for many seconds on a slow disk."""
    import os

    key = None
    if library.path != ":memory:":
        stamps = []
        for suffix in ("", "-wal"):
            try:
                stamps.append(os.stat(f"{library.path}{suffix}").st_mtime_ns)
            except OSError:
                stamps.append(0)
        key = (str(library.path), strong, *stamps)
    if key is not None and _cache["key"] == key:
        return _cache["rows"]
    sql = (f"SELECT f.id, f.path, a.title, s.name, a.volume, {browse.level_sql(strong)}, f.album_id {browse.JOINS}")
    people: dict[int, str] = {row[0]: row[1] for row in library.conn.execute(  # the names credited on each album: "uderzo" finds his files
        "SELECT c.album_id, group_concat(p.name, ' ') FROM album_credits c JOIN people p ON p.id = c.person_id GROUP BY c.album_id")}
    rows = []
    for file_id, stored, title, series, volume, level, album_id in library.conn.execute(sql):
        name, folder = posixpath.basename(stored), posixpath.dirname(stored)
        album = " - ".join(str(p) for p in (series, f"T{int(volume):02d}" if isinstance(volume, (int, float)) and volume == int(volume) else None,
                                              title if title != series else None) if p)
        rows.append((file_id, name, folder, album, level, fold(f"{name} {album} {folder} {people.get(album_id, '')}")))
    _cache["key"], _cache["rows"] = key, rows
    return rows


def find_files(library, settings, text: str, limit: int = 30) -> tuple[int, list[dict]]:
    """``(how many files match, the best ``limit`` of them)``: ``{file_id, name, folder, album, level}`` each."""
    total, items, _ = search(library, settings, text, limit)
    return total, items


FOLDERS_MAX = 3000  # the folders of the matches that are sent (a page hides the other folders of its tree)


def search(library, settings, text: str, limit: int = 30) -> tuple[int, list[dict], list[str]]:
    """:func:`find_files` and the folders (sorted, each once, at most ``FOLDERS_MAX``) that hold the words as they are written, for a tree that shows only them."""
    words = [fold(w) for w in text.split() if w.strip()]
    if not words:
        return 0, [], []
    # the letters in order, anywhere: a compiled pattern rejects most files in C before the (slow, Python) scoring sees them
    patterns = [re.compile(".*".join(re.escape(letter) for letter in word), re.DOTALL) for word in words]
    scored, whole = [], set()
    for file_id, name, folder, album, level, haystack in _rows(library, browse.strong_of(settings)):
        if not all(pattern.search(haystack) for pattern in patterns):
            continue
        total = 0
        for word in words:
            got = score(word, haystack)
            if got is None:
                break
            total += got
        else:
            scored.append((-total, len(name), file_id, name, folder, album, level))
            if all(word in haystack for word in words):
                whole.add(folder)
    scored.sort()
    # the tree hides folders by the review screen's rule (the words themselves are in the name), not by scattered letters: "uderzo" matches
    # nearly every long path that way. With no such file, the folders of the best matches shown.
    folders = sorted(whole or {row[4] for row in scored[:limit]})[:FOLDERS_MAX]
    return len(scored), [{"file_id": fid, "name": name, "folder": folder, "album": album, "level": level}
                         for _, _, fid, name, folder, album, level in scored[:limit]], folders
