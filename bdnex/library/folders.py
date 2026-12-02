"""What a folder needs, for the tree of the review screen, read from the library (no file is touched).

Every file has a colour: **green** when you confirmed it (kept the match, linked it, or said there is no album online: the ``checked`` mark), else
by how it was linked: **cyan** auto matched (a strong score, nothing against) or an album you wrote by hand, **orange** a medium match, **red** doubtful
(flagged) or no album. A folder takes the colour of its worst file that is not confirmed, and is green when all of its files are; a parent counts
everything below it. Paths are the stored ones (relative to the collection, ``@alias/...`` under a source, absolute otherwise).
"""

from __future__ import annotations

import json
import posixpath
from dataclasses import dataclass, field
from typing import Optional

from bdnex.library.review_batch import CHECKED

DONE, AUTO, MEDIUM, PROBLEM = "done", "auto", "medium", "problem"  # green, cyan, orange, red
MANY = 80  # a folder with more children than this shows them in groups by first letter (the one-shot folders are thousands)


def status_of(total: int, confirmed: int, red: int = 0, orange: int = 0) -> str:
    if total and confirmed >= total:
        return DONE
    if red:
        return PROBLEM
    return MEDIUM if orange else AUTO


def folder_of_stored(stored: str) -> str:
    """The folder of a stored path (``""`` for a file at the top of the collection)."""
    return posixpath.dirname(stored)


@dataclass
class FolderNode:
    name: str
    path: str  # the folder as stored (``""`` is the collection itself); a letter group has the path of its parent
    files: int = 0  # files directly in this folder
    checked: int = 0  # of those, the reviewed ones
    total: int = 0  # files in this folder and below
    below_checked: int = 0  # reviewed files in this folder and below
    issues: int = 0  # files not confirmed that are red (doubtful or no album), directly in this folder
    below_issues: int = 0  # the same, in this folder and below
    medium: int = 0  # files not confirmed that are orange (a medium match), directly in this folder
    below_medium: int = 0  # the same, in this folder and below
    children: dict[str, "FolderNode"] = field(default_factory=dict)
    group: str = ""  # a letter group of the parent's children (not a real folder)
    check: str = ""  # why this folder is to check by hand (``to_check``): its files do not say one series, or would not land in one folder
    fine: bool = False  # ... and you said it is fine as it is
    below_check: int = 0  # folders to check (not marked fine) in this folder and below, itself included

    @property
    def status(self) -> str:
        return status_of(self.total, self.below_checked, self.below_issues, self.below_medium)

    def label(self) -> str:
        return f"{self.name}  {self.below_checked}/{self.total}" + (f"  !{self.below_issues}" if self.below_issues else "")

    def sorted_children(self) -> list["FolderNode"]:
        return sorted(self.children.values(), key=lambda node: node.name.casefold())

    def shown_children(self) -> list["FolderNode"]:
        """The children as the tree shows them: all of them, or, past :data:`MANY`, groups by first letter that hold them."""
        children = self.sorted_children()
        if len(children) <= MANY or self.group:
            return children
        groups: dict[str, FolderNode] = {}
        for child in children:
            letter = group_letter(child.name)
            node = groups.setdefault(letter, FolderNode(letter, self.path, group=letter))
            node.children[child.name] = child
            node.total += child.total
            node.below_checked += child.below_checked
            node.below_issues += child.below_issues
            node.below_medium += child.below_medium
            node.below_check += child.below_check
        return [groups[key] for key in sorted(groups)]


def group_letter(name: str) -> str:
    """The letter group a folder name falls in when a folder has too many children to list: its first letter, upper case, or ``#``."""
    letter = (name[:1] or "#").upper()
    return letter if letter.isalpha() else "#"


GROUP_SEP = "\x1f"  # a selection `PARENT<sep>A` stands for the folders of PARENT in the letter group A (a few hundred names would not fit an address)


def progress(library, strong: float = 90.0, levels=None) -> dict[str, list[int]]:
    """``{folder: [files, confirmed, red, orange, cyan]}``, one entry per folder that holds a file directly: one query (``levels``: the result
    of ``browse.file_levels``, when the caller has it already)."""
    from bdnex.library import browse

    found: dict[str, list[int]] = {}
    slot = {"green": 1, "red": 2, "orange": 3, "cyan": 4}
    for _, path, level in (levels if levels is not None else browse.file_levels(library, strong)):
        entry = found.setdefault(folder_of_stored(path), [0, 0, 0, 0, 0])
        entry[0] += 1
        entry[slot[level]] += 1
    return found


def parts_of(folder: str) -> list[str]:
    """The names a folder is made of; an absolute folder keeps its leading ``/`` on its first name."""
    names = [part for part in folder.split("/") if part]
    if folder.startswith("/") and names:
        names[0] = "/" + names[0]
    return names


def build(counts: dict[str, list[int]]) -> FolderNode:
    """The tree of folders, with the counts of every folder and of everything below it."""
    root = FolderNode("", "")
    for folder, (files, checked, *rest) in counts.items():
        issues, medium = (rest + [0, 0])[:2]
        node, here = root, []
        root.total += files
        root.below_checked += checked
        root.below_issues += issues
        root.below_medium += medium
        for name in parts_of(folder):
            here.append(name)
            node = node.children.setdefault(name, FolderNode(name, "/".join(here).replace("//", "/")))
            node.total += files
            node.below_checked += checked
            node.below_issues += issues
            node.below_medium += medium
        node.files += files
        node.checked += checked
        node.issues += issues
        node.medium += medium
    return root


def find(root: FolderNode, folder: str) -> Optional[FolderNode]:
    node = root
    for name in parts_of(folder):
        node = node.children.get(name)
        if node is None:
            return None
    return node


def inconsistent(library) -> dict[str, str]:
    """Folders whose files say different things about themselves: more than one series name, or series and one-shots mixed.
    ``{folder: reason}``; only the folders that hold files directly (a parent of several series is not inconsistent)."""
    series: dict[str, set[str]] = {}
    kinds: dict[str, set[str]] = {}
    rows = library.conn.execute(
        "SELECT f.path, a.kind, s.name FROM files f JOIN albums a ON a.id = f.album_id LEFT JOIN series s ON s.id = a.series_id")
    for row in rows:
        folder = folder_of_stored(row["path"])
        kinds.setdefault(folder, set()).add(row["kind"])
        if row["name"]:
            series.setdefault(folder, set()).add(row["name"])
    found = {}
    for folder in sorted(set(series) | set(kinds)):
        if len(kinds.get(folder, ())) > 1:
            found[folder] = "series and one-shots mixed"
        elif len(series.get(folder, ())) > 1:
            found[folder] = f"{len(series[folder])} series names"
    return found


FINE_KEY = "folders.fine"  # in the library's `meta`: the folders you said are fine as they are (one JSON list; no schema change)
SHOWN_NAMES = 4  # series names and destinations quoted in a reason


def fine_folders(library) -> set[str]:
    try:
        found = json.loads(library.get_meta(FINE_KEY) or "[]")
    except ValueError:
        return set()
    return {f for f in found if isinstance(f, str)} if isinstance(found, list) else set()


def set_fine(library, folder: str, fine: bool) -> None:
    folders = fine_folders(library)
    folders.add(folder) if fine else folders.discard(folder)
    library.set_meta(FINE_KEY, json.dumps(sorted(folders)))


def to_check(library, plan: dict[int, str], fine=frozenset()) -> dict[str, dict]:
    """The folders to look at by hand: a folder that holds books should hold one series, and all of them should land in the same folder when
    ``bdnex move`` runs (``plan``: where each file would go, ``browse.plan``). ``{folder: {"reason", "series", "dests", "fine"}}``.

    A folder is listed when its files (one-shots aside, they are each their own folder) are of more than one series, or would go to more than one
    folder (the same series with a collection or a publisher written two ways), or series and one-shots are mixed. Left out: spare versions and
    versions of another album (they go to the spare versions folder by design), and a file the plan has no place for."""
    rows = library.conn.execute(
        "SELECT f.id, f.path, a.kind, s.name FROM files f JOIN albums a ON a.id = f.album_id LEFT JOIN series s ON s.id = a.series_id "
        "WHERE f.spare = 0 AND a.parent_id IS NULL")
    kinds: dict[str, list[str]] = {}
    names: dict[str, set[str]] = {}
    dests: dict[str, set[str]] = {}
    for row in rows:
        folder = folder_of_stored(row["path"])
        kinds.setdefault(folder, []).append(row["kind"])
        if row["kind"] == "series":
            if row["name"]:
                names.setdefault(folder, set()).add(row["name"])
            if row["id"] in plan:
                dests.setdefault(folder, set()).add(posixpath.dirname(plan[row["id"]]))
    found: dict[str, dict] = {}
    for folder, held in kinds.items():
        if len(held) < 2:
            continue
        why = []
        if "series" in held and any(kind != "series" for kind in held):
            why.append("series and one-shots mixed")
        if len(names.get(folder, ())) > 1:
            why.append(f"{len(names[folder])} series names")
        if len(dests.get(folder, ())) > 1:
            why.append(f"{len(dests[folder])} destination folders")
        if why:
            found[folder] = {"reason": "; ".join(why), "series": sorted(names.get(folder, ()))[:SHOWN_NAMES],
                             "dests": sorted(dests.get(folder, ()))[:SHOWN_NAMES], "fine": folder in fine}
    return found


def annotate(root: FolderNode, checks: dict[str, dict]) -> int:
    """Put ``check`` / ``fine`` on the folders of the tree and count, in every folder, those to check below it. Returns how many folders need a look."""
    def walk(node: FolderNode) -> int:
        entry = checks.get(node.path) if not node.group else None
        node.check, node.fine = (entry["reason"], entry["fine"]) if entry else ("", False)
        node.below_check = (1 if entry and not entry["fine"] else 0) + sum(walk(child) for child in node.children.values())
        return node.below_check
    return walk(root)


def stored_files(library, folder: str, recursive: bool = True) -> list[tuple[int, str, Optional[int]]]:
    """``(file id, stored path, album id)`` of the files of a folder (and below, when ``recursive``)."""
    prefix = folder.rstrip("/") + "/" if folder else ""
    rows = library.conn.execute("SELECT id, path, album_id FROM files ORDER BY path").fetchall()
    found = []
    for row in rows:
        path = row["path"]
        if folder and not path.startswith(prefix):
            continue
        if not recursive and "/" in path[len(prefix):]:
            continue
        found.append((row["id"], path, row["album_id"]))
    return found


def mark_reviewed(library, folder: str, recursive: bool = True) -> int:
    """Mark every file of the folder that is not reviewed yet as reviewed: a file with an album is kept (its flag goes), a file without
    is left as it is. Returns how many were marked. Nothing is moved, written or unlinked."""
    from bdnex.ui.review_cmd import settle

    marked = 0
    done = {row["file_id"] for row in library.conn.execute("SELECT file_id FROM file_attrs WHERE key = ? AND value != 'unlink'", (CHECKED,))}
    for file_id, stored, album_id in stored_files(library, folder, recursive):
        if file_id in done:
            if album_id is not None:  # confirmed earlier, flagged since (a link by hand once re-weighed it): the flag has no use any more
                settle(library, {"path": library._resolve(stored)}, "keep")
            continue
        if album_id is not None:
            settle(library, {"path": library._resolve(stored)}, "keep")
        library.set_attr("file", file_id, CHECKED, "keep" if album_id is not None else "leave")
        marked += 1
    return marked


def file_names(library) -> dict[str, str]:
    """``{folder: its file names}``, lower case in one string each: what the find box above the tree looks in (one query)."""
    import posixpath as pp

    names: dict[str, list[str]] = {}
    for row in library.conn.execute("SELECT path FROM files"):
        names.setdefault(folder_of_stored(row["path"]), []).append(pp.basename(row["path"]).casefold())
    return {folder: " ".join(found) for folder, found in names.items()}
