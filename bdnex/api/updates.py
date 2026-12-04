"""Is there a newer bdnex release? The side bar of the web page says so under the version.

One plain request to GitHub's public "latest release" address, at most every 12 hours (an hour after a failure), made from a thread when the page
asks. It sends nothing about you or your library (a generic ``User-Agent``), and a failure (no network, a limit, no release yet) is silence, never an
error. ``api.check_updates: false`` turns it off: the server then makes no request at all."""
from __future__ import annotations

import re
import threading
import time
from typing import Any, Callable, Optional

RELEASES_URL = "https://api.github.com/repos/lbesnard/bdnex/releases/latest"
EVERY = 12 * 3600  # seconds between two looks
RETRY = 3600  # after a failure
_CACHE: dict[str, Any] = {"at": 0.0, "wait": 0.0, "found": None}
_LOCK = threading.Lock()


def numbers(version: str) -> tuple[int, ...]:
    """``v0.27.1`` -> ``(0, 27, 1)``: the leading numbers of a version (a ``.dev3`` or ``+local`` tail is ignored); ``()`` when there are none."""
    match = re.match(r"v?(\d+(?:\.\d+)*)", str(version).strip())
    return tuple(int(part) for part in match.group(1).split(".")) if match else ()


def _fetch() -> Optional[dict[str, str]]:
    import requests

    answer = requests.get(RELEASES_URL, timeout=5, headers={"Accept": "application/vnd.github+json", "User-Agent": "bdnex-update-check"})
    if answer.status_code != 200:
        return None
    data = answer.json()
    tag, url = str(data.get("tag_name") or ""), str(data.get("html_url") or "")
    return {"version": tag.lstrip("v"), "url": url} if numbers(tag) and url.startswith("https://github.com/") else None


def newer(current: str, fetch: Optional[Callable[[], Optional[dict[str, str]]]] = None, now: Optional[float] = None) -> Optional[dict[str, str]]:
    """``{"version", "url"}`` of the latest release when it is newer than ``current``, else None. Looks at most every ``EVERY`` seconds."""
    now = time.time() if now is None else now
    with _LOCK:
        if now - _CACHE["at"] >= _CACHE["wait"]:
            try:
                found = (fetch or _fetch)()
            except Exception:  # no network, a bad answer: the note simply does not show
                found = None
            _CACHE.update(at=now, wait=EVERY if found else RETRY, found=found)
        found = _CACHE["found"]
    if found and numbers(found["version"]) > numbers(current):
        return found
    return None


def forget() -> None:
    """Empty the memory of the last look (tests)."""
    with _LOCK:
        _CACHE.update(at=0.0, wait=0.0, found=None)
