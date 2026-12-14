"""What you have and what you lack of one author: the library's own credits, and the author's page on the site (the series of their bibliography).

Pure reading: nothing here reaches the site or writes (the page is read by :func:`read_page`, a task, and kept in the page cache like a series page).
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Optional

from bdnex.importer.bedetheque import parser
from bdnex.library.database import Library

SOURCE = "bedetheque"
SITE = "https://www.bedetheque.com"


def _slug(name: str) -> str:
    """The address's slug the site makes of a name (``Lepage, Emmanuel (2)`` -> ``Lepage-Emmanuel-2``): used only when no stored page says the real one."""
    text = "".join(c for c in unicodedata.normalize("NFKD", name) if not unicodedata.combining(c))
    return re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-")


def address(library: Library, person_id: int) -> Optional[str]:
    """The address of this person's page on the site, or ``None`` (the library has no id for them: a name from a file's tags, a hand edit).

    The real address is the one an album page of theirs links to (read from the pages already stored: no request); the slug made from the name
    is the fallback, and the site is expected to go by the id."""
    row = library.conn.execute("SELECT name, bedetheque_id FROM people WHERE id = ?", (person_id,)).fetchone()
    if row is None or row["bedetheque_id"] is None:
        return None
    site_id = row["bedetheque_id"]
    pattern = re.compile(rf'href="(https?://[^"/]*bedetheque\.com/auteur-{site_id}-BD-[^"]*\.html)"')
    for album in library.conn.execute(
            "SELECT DISTINCT a.url FROM album_credits c JOIN albums a ON a.id = c.album_id WHERE c.person_id = ? AND a.source = ? AND a.url IS NOT NULL "
            "ORDER BY a.id LIMIT 12", (person_id, SOURCE)):
        page = library.cache_get(SOURCE, "album", album["url"])
        found = pattern.search(page.decode("utf-8", "replace")) if page else None
        if found:
            return re.sub(r"^http://", "https://", found.group(1))
    return f"{SITE}/auteur-{site_id}-BD-{_slug(row['name'])}.html"


def stored_page(library: Library, person_id: int) -> Optional[dict[str, Any]]:
    """The parsed author page the library keeps for this person (``None``: never read), with ``fetched``, the day it was read."""
    url = address(library, person_id)
    if url is None:
        return None
    body = library.cache_get(SOURCE, "author", url)
    if body is None:
        return None
    page = parser.parse_author_page(body.decode("utf-8", "replace"))
    if not page:
        return None
    row = library.conn.execute("SELECT fetched FROM source_cache WHERE source = ? AND kind = 'author' AND url = ?", (SOURCE, url)).fetchone()
    return {**page, "fetched": row["fetched"] if row else None}


def owned_by_role(library: Library, person_id: int) -> dict[str, int]:
    """``{role: albums you have a file of}`` credited to this person."""
    return {r["role"]: r["n"] for r in library.conn.execute(
        "SELECT c.role, COUNT(DISTINCT c.album_id) AS n FROM album_credits c JOIN files f ON f.album_id = c.album_id WHERE c.person_id = ? GROUP BY c.role "
        "ORDER BY n DESC", (person_id,))}


def status_of(site_series: dict[str, Any], mine: Optional[dict[str, Any]]) -> dict[str, Any]:
    """What you have of one series of the bibliography: ``state`` is ``complete``, ``missing`` (``count`` volumes you lack), ``unread`` (it is in the
    library but its page, which lists the volumes, was not read: what is missing is not known), ``absent`` (nothing of it in the library)."""
    if mine is None:
        return {"state": "absent", "owned": 0, "missing": None}
    if mine["known"] is None:
        return {"state": "unread", "owned": mine["owned"], "missing": None, "library_id": mine["id"]}
    missing = len(mine["missing"] or [])
    return {"state": "missing" if missing else "complete", "owned": mine["owned"], "known": mine["known"], "missing": missing, "library_id": mine["id"]}


def overview(library: Library, person_id: int) -> Optional[dict[str, Any]]:
    """The author popup: who they are, what you own by role, and (once their page was read) every series of their bibliography with what you have of it.

    ``page`` is ``None`` until the page was read; ``can_read`` says whether it can be (the library knows the author's id on the site)."""
    person = library.conn.execute("SELECT id, name, bedetheque_id FROM people WHERE id = ?", (person_id,)).fetchone()
    if person is None:
        return None
    page = stored_page(library, person_id)
    out: dict[str, Any] = {"id": person["id"], "name": person["name"], "bedetheque_id": person["bedetheque_id"], "owned": owned_by_role(library, person_id),
                           "can_read": person["bedetheque_id"] is not None, "url": address(library, person_id), "page": None}
    if page is None:
        return out
    mine = library.series_by_site_id([s["id"] for s in page["series"]])
    series = [{**s, **status_of(s, mine.get(str(s["id"])))} for s in page["series"]]
    out["page"] = {k: page[k] for k in ("name", "roles", "born", "activity", "fetched")}
    out["series"] = series
    main = [s for s in series if s["group"] == "main" and s["child_of"] is None and s["language"] == "fr"]  # the French series of the main table: what to count
    out["summary"] = {"series": len(main), "complete": sum(s["state"] == "complete" for s in main), "missing": sum(s["state"] == "missing" for s in main),
                      "unread": sum(s["state"] == "unread" for s in main), "absent": sum(s["state"] == "absent" for s in main),
                      "volumes_missing": sum(s["missing"] or 0 for s in main)}
    return out
