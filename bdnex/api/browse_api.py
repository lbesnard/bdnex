"""The library browser of the page: the folder tree, the filters and the files of a selection (read only).

The same ``library/browse.py`` and ``library/folders.py`` the review screen reads; this module only turns their answers into JSON. Deciding a
file (keep / unlink) is the existing ``POST /api/review/{id}/decide``.
"""

from __future__ import annotations

from typing import Any, Optional

from fastapi import Depends, HTTPException, Query

from bdnex.library import Library, browse, folders

LONG = 200  # a filter group with more values than this (authors, series) lists its biggest ones; `q` narrows it


def node_json(node: folders.FolderNode) -> dict[str, Any]:
    """A folder with the counts of everything below it; past :data:`folders.MANY` children they come in groups by first letter."""
    return {"name": node.name, "path": node.path, "group": node.group, "files": node.files, "total": node.total, "confirmed": node.below_checked,
            "issues": node.below_issues, "medium": node.below_medium, "status": node.status,
            "children": [node_json(child) for child in node.shown_children()]}


def tree(library: Library, strong: float) -> dict[str, Any]:
    root = folders.build(folders.progress(library, strong, browse.file_levels(library, strong)))
    return node_json(root)


def facet_groups(library: Library, strong: float, group: Optional[str] = None, q: str = "") -> list[dict[str, Any]]:
    found = browse.facets(library, strong)
    needle = q.strip().casefold()
    out = []
    for name in browse.GROUPS:
        if group and name != group:
            continue
        values = found.get(name, [])
        if needle:
            values = [(v, n) for v, n in values if needle in v.casefold()]
        total = len(values)
        shown = values if (group or name in browse.NO_LETTERS or total <= LONG) else values[:LONG]
        out.append({"name": name, "total": total, "described": name in browse.NO_LETTERS,
                    "values": [{"value": v, "count": n, "hint": browse.DESCRIBED.get(v, "")} for v, n in shown]})
    return out


def parse_facets(raw: list[str]) -> list[tuple[str, tuple[str, str]]]:
    selections = []
    for item in raw:
        group, sep, value = item.partition(":")
        if not sep or group not in browse.GROUPS:
            raise HTTPException(400, f"a filter is `Group:value` with a group among {', '.join(browse.GROUPS)}")
        selections.append(("facet", (group, value)))
    return selections


def row_json(row) -> dict[str, Any]:
    return {"file_id": row.file_id, "path": row.path, "name": row.path.rsplit("/", 1)[-1], "folder": row.folder, "album": row.album,
            "album_id": row.album_id, "album_url": row.album_url, "score": row.score, "cover": row.cover, "link": row.link,
            "level": browse.level_of(row.link, row.previous), "review": row.previous, "why": row.why, "facts": row.facts,
            "dest": row.dest, "spare": row.spare, "kind": row.album_kind, "volume": row.volume, "category": row.category}


def register(app, settings, guarded, library_dep, max_limit: int) -> None:
    strong = browse.strong_of(settings)

    @app.get("/api/browse/tree", dependencies=guarded,
             summary="The folders of the collection, with what each needs (confirmed / doubtful / medium counts, green cyan orange red)")
    def browse_tree(lib: Library = Depends(library_dep)):
        return tree(lib, strong)

    @app.get("/api/browse/facets", dependencies=guarded,
             summary="The filters of the library browser: groups of values with the number of files for each")
    def browse_facets(group: str = Query("", description="one group only, all its values"), q: str = Query("", description="with `group`: values containing this text"),
                      lib: Library = Depends(library_dep)):
        if group and group not in browse.GROUPS:
            raise HTTPException(400, f"no filter group {group!r}")
        return {"groups": facet_groups(lib, strong, group or None, q)}

    @app.get("/api/browse/files", dependencies=guarded,
             summary="The files of a selection: some folders, and filters `Group:value` (folders are alternatives, values of one group too, groups go together)")
    def browse_files(folder: list[str] = Query([], description="a stored folder, repeat for several"),
                     facet: list[str] = Query([], description="`Group:value`, repeat for several"),
                     limit: int = Query(100, ge=1, le=max_limit), offset: int = Query(0, ge=0), lib: Library = Depends(library_dep)):
        selections = [("folder", value) for value in folder] + parse_facets(facet)
        try:
            rows = browse.rows_for_many(lib, settings, selections, None, limit, offset)
        except ValueError as err:
            raise HTTPException(400, str(err)) from err
        browse.fill_destinations(lib, settings, rows)
        return {"count": rows.total, "offset": offset, "limit": limit, "items": [row_json(row) for row in rows]}
