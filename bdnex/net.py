"""The one place bdnex asks another computer for something over the web.

Every request goes through here (``test/test_net.py`` fails when other code makes one itself), so that these hold for all of them,
including the ones written next year:

* **A timeout**, always: nothing waits for ever.
* **A size limit**: an answer that goes on and on is dropped, not read into memory.
* **A pause between two requests to one site**, whoever asks. (The plain requests to Bédéthèque also wait their configured turn in
  ``bdnex.scheduler``; this is the floor under everything.)
* **A site that keeps failing is left alone** for a while (:class:`SiteResting`): after several errors in a row, or at once when it
  says "too many requests", longer each time. Asking again and again is how one gets blocked.

Two things are not asked here: the page fetcher (``bdnex/fetchers.py``, which talks to your FlareSolverr and paces itself) and Komga
(your own server: it gets a plain :func:`session`).
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlsplit

import requests

logger = logging.getLogger(__name__)

TIMEOUT = 30
MAX_BYTES = 50 * 1024 * 1024  # a cover or a sitemap is a few MB at most
GAP = 0.25  # seconds between the starts of two requests to one site
FAILURES_BEFORE_REST = 5  # in a row
REST = 60.0  # seconds, then twice as long each time it fails again
LONGEST_REST = 900.0


class SiteResting(requests.RequestException):
    """The site failed several times in a row, or asked to be left alone: nothing was sent."""


class TooLarge(requests.RequestException):
    """The answer is bigger than what was asked for can be."""


@dataclass
class _Site:
    next_at: float = 0.0
    failures: int = 0
    rest_until: float = 0.0


_SITES: dict[str, _Site] = {}
_LOCK = threading.Lock()


def reset() -> None:
    """Forget what is known of every site (for the tests)."""
    with _LOCK:
        _SITES.clear()


def _wait_turn(host: str) -> None:
    with _LOCK:
        site = _SITES.setdefault(host, _Site())
        now = time.monotonic()
        if site.rest_until > now:
            raise SiteResting(f"{host} failed {site.failures} times in a row: not asked again for {site.rest_until - now:.0f} s")
        start = max(now, site.next_at)
        site.next_at = start + GAP
    if start > now:
        time.sleep(start - now)


def _answered(host: str, ok: bool, asked_to_wait: float = 0.0) -> None:
    with _LOCK:
        site = _SITES.setdefault(host, _Site())
        if ok:
            site.failures = 0
            return
        site.failures += 1
        over = site.failures - FAILURES_BEFORE_REST
        rest = max(asked_to_wait, REST * 2 ** over if over >= 0 else 0)
        if rest:
            rest = min(rest, LONGEST_REST)
            site.rest_until = time.monotonic() + rest
            logger.warning("%s is not answering well (%d failure(s) in a row): leaving it alone for %.0f s", host, site.failures, rest)


def _is_failure(status) -> bool:
    """The site is in trouble or refuses us. A page that is not there (404) is a good answer."""
    return isinstance(status, int) and (status in (403, 429) or status >= 500)


def _asked_to_wait(response) -> float:
    if getattr(response, "status_code", None) != 429:
        return 0.0
    try:
        return float(response.headers.get("Retry-After", REST))
    except (AttributeError, TypeError, ValueError):  # no headers, or a date instead of seconds
        return REST


def _read(response, limit: int) -> bytes:
    body = bytearray()
    for chunk in response.iter_content(1024 * 1024):
        body.extend(chunk)
        if len(body) > limit:
            raise TooLarge(f"the answer is larger than {limit // (1024 * 1024)} MB")
    return bytes(body)


def get(url: str, *, headers: Optional[dict] = None, timeout=TIMEOUT, max_bytes: int = MAX_BYTES):
    """``requests.get`` with the rules above. The answer is the usual response, already read: look at ``status_code`` or call
    ``raise_for_status()`` as always."""
    host = urlsplit(url).netloc.lower()
    _wait_turn(host)
    try:
        response = requests.get(url, headers=headers, timeout=timeout, stream=True)
        if isinstance(response, requests.Response):
            response._content = _read(response, max_bytes)  # what `.content`, `.text` and `.json()` give from now on
            response._content_consumed = True
        elif len(getattr(response, "content", b"")) > max_bytes:  # (a stand-in of the tests)
            raise TooLarge(f"the answer is larger than {max_bytes // (1024 * 1024)} MB")
    except TooLarge:
        raise
    except requests.RequestException:
        _answered(host, False)
        raise
    status = getattr(response, "status_code", None)
    _answered(host, not _is_failure(status), _asked_to_wait(response))
    return response


def download(url: str, *, headers: Optional[dict] = None, timeout=TIMEOUT, max_bytes: int = MAX_BYTES) -> bytes:
    """The bytes of a big file, read piece by piece up to ``max_bytes``. Raises when the site does not give it."""
    host = urlsplit(url).netloc.lower()
    _wait_turn(host)
    try:
        with requests.get(url, headers=headers, timeout=timeout, stream=True) as response:
            response.raise_for_status()
            body = _read(response, max_bytes)
    except TooLarge:
        raise
    except requests.HTTPError as err:
        status = getattr(err.response, "status_code", None)
        _answered(host, status is not None and not _is_failure(status), _asked_to_wait(err.response))
        raise
    except requests.RequestException:
        _answered(host, False)
        raise
    _answered(host, True)
    return body


def post_json(url: str, payload: dict, *, headers: Optional[dict] = None, timeout=TIMEOUT, max_bytes: int = MAX_BYTES):
    """Send ``payload`` as JSON (a question to a language model), with the rules above. The answer is the usual response, already read."""
    host = urlsplit(url).netloc.lower()
    _wait_turn(host)
    try:
        response = requests.post(url, json=payload, headers=headers, timeout=timeout, stream=True, allow_redirects=False)  # (a redirect could take the key elsewhere)
        response._content = _read(response, max_bytes)
        response._content_consumed = True
    except TooLarge:
        raise
    except requests.RequestException:
        _answered(host, False)
        raise
    _answered(host, not _is_failure(response.status_code), _asked_to_wait(response))
    return response


def session() -> requests.Session:
    """For a server of your own that needs a login and several calls (Komga): no pause, no resting. Pass a timeout with every call."""
    return requests.Session()
