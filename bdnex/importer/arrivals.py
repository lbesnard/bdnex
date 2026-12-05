"""What waits in the import sources: files that came and are not in the library yet (the Imports page, the folder watch's view of its folders).

Each file under a source is one of: ``imported`` (a copy was made, or the library has it), ``skipped`` (an import left it: it needs you), ``changing`` (written to
in the last ``settle`` seconds: still being copied, the next look takes it) or ``new`` (will be taken at the next look). ``clearable``: of the imported ones, the originals that ``import --clear-sources`` can move to the trash.
"""

from __future__ import annotations

import os
from typing import Any

from bdnex.importer.unsorted import clearable
from bdnex.library.scan import changing, iter_comic_files

LIST_MAX = 300  # files named per kind (a source of thousands is counted, not listed)


def look(library, settings, settle: float) -> dict[str, Any]:
    """The sources of the configuration and what is in them, by state. Reads the folders and the library, changes nothing."""
    counts = {"imported": 0, "skipped": 0, "changing": 0, "new": 0, "clearable": 0}  # clearable: of the imported, the originals of a copy source that can go to the trash
    files: dict[str, list[dict[str, Any]]] = {"skipped": [], "changing": [], "new": []}
    sources = []
    for source in settings.import_.sources:
        present = os.path.isdir(source.folder)
        sources.append({"name": source.alias, "path": source.folder, "mode": source.mode, "present": present})
        if not present:
            continue
        for path in iter_comic_files(source.folder):
            if library.get_origin(path) is not None or library.get_file(path) is not None:
                counts["imported"] += 1
                if clearable(library, source, path) is not None:
                    counts["clearable"] += 1
                continue
            last = library.last_import(path)
            state = "skipped" if last and last["outcome"] == "skipped" else "changing" if changing(path, settle) else "new"
            counts[state] += 1
            if len(files[state]) < LIST_MAX:
                try:
                    size = os.stat(path).st_size
                except OSError:
                    size = None
                files[state].append({"path": path, "name": os.path.basename(path), "source": source.alias, "size": size})
    return {"sources": sources, "counts": counts, "files": files, "max": LIST_MAX}
