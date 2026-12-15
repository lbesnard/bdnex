"""What waits in the import sources: files that came and are not in the library yet (the Imports page, the folder watch's view of its folders).

Each file under a source is one of: ``imported`` (a copy was made, or the library has it), ``skipped`` (an import left it: it needs you), ``corrupted`` (one of those, or one that failed, whose archive is damaged: it is never parked), ``duplicate`` (an import found the album, or this very file, in the library already: left in its folder, not asked again), ``changing`` (written to
in the last ``settle`` seconds: still being copied, the next look takes it) or ``new`` (will be taken at the next look). ``clearable``: of the imported ones, the originals that ``import --clear-sources`` can move to the trash.
"""

from __future__ import annotations

import os
from typing import Any

from bdnex.importer import unsorted
from bdnex.importer.unsorted import clearable
from bdnex.library.scan import changing, iter_comic_files

LIST_MAX = 300  # files named per kind (a source of thousands is counted, not listed)


READS = 6  # files read per look to tell if they are damaged


def look(library, settings, settle: float) -> dict[str, Any]:
    """The sources of the configuration and what is in them, by state. Reads the folders and the library, changes nothing."""
    counts = {"imported": 0, "skipped": 0, "changing": 0, "new": 0, "clearable": 0, "corrupted": 0, "duplicate": 0, "failed": 0}  # clearable: of the imported, the originals of a copy source that can go to the trash
    files: dict[str, list[dict[str, Any]]] = {"skipped": [], "changing": [], "new": [], "corrupted": [], "duplicate": [], "failed": []}
    reads = READS  # damaged files are found by reading them: a few per look (the answers are kept), so the page never waits for a whole inbox
    sources = []
    for source in settings.import_.sources:
        present = os.path.isdir(source.folder)
        sources.append({"name": source.alias, "path": source.folder, "mode": source.mode, "present": present})
        if not present:
            continue
        for path in iter_comic_files(source.folder):
            held = library.get_file(path) if library.get_origin(path) is None else None
            if held is not None and held["album_id"] is not None:
                # registered in the library right where it is (an import that was interrupted, an older version): it is not imported into place yet, and the next import moves it to the holding folder
                counts["new"] += 1
                if len(files["new"]) < LIST_MAX:
                    files["new"].append({"path": path, "name": os.path.basename(path), "source": source.alias, "size": os.path.getsize(path) if os.path.exists(path) else None,
                                         "problem": "already in the library, but still in this folder: moved to the holding folder at the next import"})
                continue
            if library.get_origin(path) is not None or library.get_file(path) is not None:  # (a file recorded as it is, with no album, is the user's choice: imported)
                counts["imported"] += 1
                if clearable(library, source, path) is not None:
                    counts["clearable"] += 1
                continue
            last = library.last_import(path)
            outcome = last["outcome"] if last else None
            rejected = outcome == "rejected" and not unsorted.changed_since(path, last["at"])  # (an earlier run found it damaged or foreign: it stays rejected until it changes)
            state = ("corrupted" if rejected else "skipped" if outcome == "skipped" else "duplicate" if outcome == "duplicate" else "failed" if outcome == "failed"
                     else "changing" if changing(path, settle) else "new")
            if state == "failed" and changing(path, settle):
                state = "changing"
            problem = (last.get("note") or None) if last and state in ("corrupted", "skipped", "duplicate", "failed") else None
            if state == "duplicate" and not problem:  # (logged before the note existed: the same bytes were logged with no score, the same album with the best guess's score)
                problem = "the identical file is in the library" if last["score"] is None else "another file of the same album is in the library"
            if state == "duplicate" and unsorted.still_identical(path, last) is False:  # (the file it was the same as is gone or has changed: it is not a duplicate any more, so not said to be)
                state, problem = "new", "it was the same as a file the library no longer has (or that changed since): looked at again at the next import"
            if state in ("skipped", "failed"):  # (one an import looked at and could not link: is it damaged? answered once and kept)
                known = unsorted.damage_known(path)
                if known or reads:
                    reads -= 0 if known else 1
                    try:
                        damaged = unsorted.damage(path)
                    except OSError:
                        damaged = None
                    if damaged:
                        state, problem = "corrupted", damaged
            counts[state] += 1
            if len(files[state]) < LIST_MAX:
                try:
                    size = os.stat(path).st_size
                except OSError:
                    size = None
                files[state].append({"path": path, "name": os.path.basename(path), "source": source.alias, "size": size, **({"problem": problem} if problem else {})})
    return {"sources": sources, "counts": counts, "files": files, "max": LIST_MAX}
