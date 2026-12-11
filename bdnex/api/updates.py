"""Is there a newer bdnex release? The side bar of the web page says so under the version, and a click on it lists the latest releases.

One plain request to GitHub's public "releases" address, at most every hour (15 minutes after a failure), made from a thread when the page
asks (the page asks again every few minutes, so a release shows within the hour without a restart). It sends nothing about you or your library (a generic ``User-Agent``), and a failure (no network, a limit, no release yet) is silence, never an
error. ``api.check_updates: false`` turns it off: the server then makes no request at all."""
from __future__ import annotations

import re
import threading
import time
from typing import Any, Callable, Optional

RELEASES_URL = "https://api.github.com/repos/lbesnard/bdnex/releases?per_page=8"
EVERY = 3600  # seconds between two looks (GitHub lets 60 an hour without an account)
RETRY = 900  # after a failure
NOTES_MAX = 6000  # characters of the notes kept for each release
_CACHE: dict[str, Any] = {"at": 0.0, "wait": 0.0, "found": None}
_LOCK = threading.Lock()


def numbers(version: str) -> tuple[int, ...]:
    """``v0.27.1`` -> ``(0, 27, 1)``: the leading numbers of a version (a ``.dev3`` or ``+local`` tail is ignored); ``()`` when there are none."""
    match = re.match(r"v?(\d+(?:\.\d+)*)", str(version).strip())
    return tuple(int(part) for part in match.group(1).split(".")) if match else ()


def _release(data: Any) -> Optional[dict[str, Any]]:
    """One release of GitHub's answer as ``{version, url, date, notes}``; None for a draft, a pre-release, a tag that is no version or a link that is not GitHub's."""
    if not isinstance(data, dict) or data.get("draft") or data.get("prerelease"):
        return None
    tag, url = str(data.get("tag_name") or ""), str(data.get("html_url") or "")
    if not (numbers(tag) and url.startswith("https://github.com/")):
        return None
    return {"version": tag.lstrip("v"), "url": url, "date": str(data.get("published_at") or "")[:10], "notes": str(data.get("body") or "")[:NOTES_MAX]}


def _fetch() -> Optional[dict[str, Any]]:
    """The latest release (``version``, ``url``) and, in ``releases``, the last few newest first; None when GitHub did not say."""
    from bdnex import net

    answer = net.get(RELEASES_URL, timeout=5, headers={"Accept": "application/vnd.github+json", "User-Agent": "bdnex-update-check"})
    if answer.status_code != 200:
        return None
    data = answer.json()
    found = sorted((r for r in map(_release, data if isinstance(data, list) else []) if r), key=lambda r: numbers(r["version"]), reverse=True)
    return {"version": found[0]["version"], "url": found[0]["url"], "releases": found} if found else None


def look(fetch: Optional[Callable[[], Optional[dict[str, Any]]]] = None, now: Optional[float] = None) -> Optional[dict[str, Any]]:
    """What GitHub said at the last look (a new look when ``EVERY`` seconds passed, ``RETRY`` after a failure), or None."""
    now = time.time() if now is None else now
    with _LOCK:
        if now - _CACHE["at"] >= _CACHE["wait"]:
            try:
                found = (fetch or _fetch)()
            except Exception:  # no network, a bad answer: the note simply does not show
                found = None
            _CACHE.update(at=now, wait=EVERY if found else RETRY, found=found)
        return _CACHE["found"]


def newer(current: str, fetch: Optional[Callable[[], Optional[dict[str, Any]]]] = None, now: Optional[float] = None) -> Optional[dict[str, str]]:
    """``{"version", "url"}`` of the latest release when it is newer than ``current``, else None."""
    found = look(fetch, now)
    if found and numbers(found["version"]) > numbers(current):
        return {"version": found["version"], "url": found["url"]}
    return None


def releases(current: str, fetch: Optional[Callable[[], Optional[dict[str, Any]]]] = None, now: Optional[float] = None) -> list[dict[str, Any]]:
    """The last releases, newest first, each with ``newer`` (it comes after ``current``) and ``current`` (it is this one)."""
    found = look(fetch, now)
    here = numbers(current)
    return [{**r, "newer": numbers(r["version"]) > here, "current": numbers(r["version"]) == here} for r in (found or {}).get("releases", [])]


def forget() -> None:
    """Empty the memory of the last look (tests)."""
    with _LOCK:
        _CACHE.update(at=0.0, wait=0.0, found=None)
