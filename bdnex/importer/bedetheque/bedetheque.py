"""Bédéthèque metadata source.

All network responses are stored in the library's ``source_cache`` table, so
once an album is cached no further request is made unless ``recache`` is set.
"""

from __future__ import annotations

from array import array
import json
import logging
import threading
import re
import time
import zlib
from random import uniform
from types import SimpleNamespace
from typing import Callable, Optional

from rapidfuzz import fuzz, process

from bdnex import net
from bdnex.importer.bedetheque import letters, parser, sitemap
from bdnex.importer.bedetheque.sitemap import Candidate
from bdnex.library import AlbumInfo, Library
from bdnex.fetchers import FetchStopped
from bdnex import scheduler
from bdnex.scheduler import Scheduler

SOURCE = parser.SOURCE
USER_AGENT = "bdnex (+https://github.com/lbesnard/bdnex)"

logger = logging.getLogger(__name__)


class BlockedError(RuntimeError):
    """The site answered with an anti-bot challenge instead of the page."""


class IncompletePage(OSError):
    """A page that says it lists N entries and holds far fewer: cut short on the way. It is not stored, and what the library has is kept."""


# `/cdn-cgi/challenge-platform/h/` is what a challenge page loads; the `/scripts/jsd/` snippet Cloudflare injects into ORDINARY pages is not one
# A fetcher that drives a browser can hand back the browser's own error page ("This site can't be reached") as if it were the page: it is no more a page
# of the site than a challenge, and stored it would make an empty album that nothing ever reads again.
CHALLENGE_MARKERS = (b"<title>Just a moment", b"window._cf_chl_opt", b"/cdn-cgi/challenge-platform/h/", b'"errorCode":"ERR_', b'"errorCode": "ERR_')


def looks_blocked(status_code: int, content: bytes) -> bool:
    """Detect a Cloudflare-style challenge page (never cache one).

    The page itself is recognised whatever the status code, because a fetcher that solved or timed out
    may hand back the challenge with a 200.
    """
    head = content[:20000]
    return (status_code in (403, 429, 503)
            and (b"Just a moment" in head or b"challenges.cloudflare.com" in head)) \
        or any(marker in head for marker in CHALLENGE_MARKERS)


DIRECT = Scheduler("direct")  # the channel of the plain requests (sitemaps, covers): one egress, this machine, one request at a time, with a pause
DIRECT_EGRESS = "direct"
COVER_PAUSE = (0.5, 2.0)
SITEMAP_PAUSE = (0.5, 1.5)


PAUSES = {"cover": COVER_PAUSE, "sitemap": SITEMAP_PAUSE}  # `create_source` sets them from the configuration (`cover.delay`, `bedetheque.sitemap_delay`)


def _direct(request: Callable[[str], bytes], kind: str) -> Callable:
    """A fetcher that goes through the scheduler's direct channel: the pause after each request belongs to the egress, not to the thread that asked."""
    def fetch(url: str, stopped: Optional[threading.Event] = None) -> bytes:
        return DIRECT.run(lambda _egress: request(url), [DIRECT_EGRESS], PAUSES[kind], stopped, label=url.rsplit("/", 1)[-1])

    fetch.paced = True  # the scheduler waits: the source adds no pause of its own
    return fetch


def _http_get(url: str) -> bytes:
    response = net.get(url, headers={"User-Agent": USER_AGENT})
    if looks_blocked(response.status_code, response.content):
        raise BlockedError(
            f"{url} is behind an anti-bot challenge; bdnex can not fetch it automatically")
    response.raise_for_status()
    return response.content


def _image_get(url: str) -> bytes:
    """A cover: a plain request (the page fetcher of the configuration is made for HTML pages: a browser-based one
    hands back the little page that wraps an image, not the image)."""
    response = net.get(url, headers={"User-Agent": USER_AGENT, "Referer": "https://www.bedetheque.com/"})
    response.raise_for_status()
    return response.content


http_fetch = _direct(lambda url: _http_get(url), "sitemap")  # (looked up when called: a test may replace the request)
image_fetch = _direct(lambda url: _image_get(url), "cover")


NUMERIC_TITLE_SCORE = 82.0  # an album titled with exactly the numbers of the file name
VOLUME_TIEBREAK = 10.0  # only orders the candidates; the reported score does not include it
MAX_POSTINGS = 4000  # a word in more albums than this ('integrale') is no use to find candidates


# The album list, its word index and its ids, once per process and per state of the stored sitemaps. The web server makes a source for each request
# (the likely albums of a file) and each one used to read 373,000 albums and index their words again (1.7 s a time on a fast machine); a page
# keeps one source for its whole session. Built once, then only read: safe to share between threads. Keyed by the library file and the sitemaps'
# signature, so a new `bdnex init` is picked up; an in-memory library (the tests) is never shared.
_SHARED: dict = {"key": None, "index": None, "words": None, "ids": None}
_SHARED_LOCK = threading.Lock()  # (the dict)
_BUILD_LOCK = threading.Lock()   # (one thread builds, the others wait for it and use the result)


class RequestsStopped(Exception):
    """A request was given up because the import was stopped."""


class PageQueue:
    """Album and series pages downloaded in worker threads as soon as their address is known, while matching goes on.

    Only the downloading is threaded (each request waits the polite ``delay`` first, in its own thread). The library
    is touched by the calling thread alone: :meth:`store` puts the finished pages in the cache and says which
    arrived, :meth:`wait` waits for some, :meth:`arrivals` waits for album pages in a given order.
    """

    def __init__(self, source: "Bedetheque", workers: int, cover_wanted: Optional[Callable[[str], bool]] = None):
        from concurrent.futures import ThreadPoolExecutor

        self.source = source
        self._executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="bdnex-page")
        # Head start: ``cover_wanted(album id)`` True = the cover is requested at the address the site usually has (``guess_cover_url``)
        # *while* the page that says where it really is downloads. ``guessed_cover`` keeps it only when the page agrees.
        self._cover_wanted = cover_wanted
        self._cover_executor = ThreadPoolExecutor(max_workers=max(2, min(4, workers)), thread_name_prefix="bdnex-guess") if cover_wanted else None
        self._guessed: dict = {}  # album id -> (guessed address, Future of the picture's bytes)
        self._guessed_lock = threading.Lock()
        self._futures: dict = {}  # (kind, address) -> Future of the bytes
        self._failed: dict = {}  # (kind, address) -> why its page was not fetched
        self.stored = 0  # pages put in the cache by this queue
        source.active = source.downloaded = 0
        source._fetching = []
        source.allow_requests()

    def submit(self, url: str, kind: str = "album") -> str:
        """Start downloading a page. Says what happened: ``new`` (started), ``queued`` (already asked for, not here yet),
        ``cached`` (the library has it) or ``failed`` (it was asked for and did not come)."""
        key = (kind, url)
        if key in self._futures:
            return "queued"
        if key in self._failed:
            return "failed"
        if self.source.library.cache_has(SOURCE, kind, url):  # not `cache_get`: that would decompress a whole page just to know it is there
            return "cached"
        logger.debug(f"page queued: {url}")
        self._futures[key] = self._executor.submit(self.source._tracked_download, url, kind)
        if kind == "album":
            self._start_cover(url)
        return "new"

    def _start_cover(self, url: str) -> None:
        """Request the guessed cover of the album whose page was just asked for (best effort: a cover is a help)."""
        if self._cover_executor is None:
            return
        try:
            source_id = sitemap.source_id_from_url(url)
            if not source_id or not self._cover_wanted(source_id):
                return
            with self._guessed_lock:
                if source_id in self._guessed:
                    return
                guess = self.source.guess_cover_url(SimpleNamespace(source_id=source_id, url=url))
                self._guessed[source_id] = (guess, self._cover_executor.submit(self._fetch_guess, guess))
        except Exception as err:
            logger.debug(f"{url}: no head start for its cover ({err})")

    def _fetch_guess(self, guess: str) -> bytes:
        """Worker thread (no database): the picture at the guessed address, refused when it is not a picture."""
        from bdnex.importer import covers

        data = self.source.fetch_cover(guess)
        covers.check_cover_image(data)
        return data

    def guessed_cover(self, source_id: str, real_url: str) -> Optional[bytes]:
        """The picture requested ahead for this album, **only if** the address the page names is the one that was guessed (waits for
        it when it is still coming). ``None``: no head start, a different address, or it failed: the caller requests ``real_url``."""
        with self._guessed_lock:
            started = self._guessed.pop(source_id, None)
        if started is None or started[0] != real_url:
            return None
        try:
            return started[1].result()
        except Exception as err:  # not there (an address that was only a guess): the real one is requested
            logger.debug(f"{real_url}: the guessed cover did not come ({err})")
            return None

    def outstanding(self) -> int:
        return len(self._futures)

    def store(self) -> list[tuple[str, str, Optional[Exception]]]:
        """Save the pages that have arrived (call it often: it keeps the downloaded bytes out of memory).
        Returns ``(kind, address, error or None)`` for each one that came or failed."""
        events = []
        for key, future in list(self._futures.items()):
            if future.done():
                events.append((*key, self._settle(key, future)))
        return events

    def wait(self, timeout: float = 0.5) -> list[tuple[str, str, Optional[Exception]]]:
        """Wait until a page arrives (or ``timeout`` seconds), then :meth:`store`."""
        from concurrent.futures import FIRST_COMPLETED, wait

        if self._futures:
            wait(list(self._futures.values()), timeout=timeout, return_when=FIRST_COMPLETED)
        return self.store()

    def _settle(self, key, future) -> Optional[Exception]:
        del self._futures[key]
        try:
            self.source.library.cache_put(SOURCE, key[0], key[1], future.result())
            self.stored += 1
            return None
        except Exception as err:  # this page failed; the others go on
            self._failed[key] = err
            return err

    def arrivals(self, urls: list[str], tick=None):
        """Yield ``(url, error or None)`` in the order of ``urls``, waiting for each album page (asking again for one
        that failed or was never queued)."""
        from concurrent.futures import wait

        for url in urls:
            self._failed.pop(("album", url), None)
            self.submit(url)
            key = ("album", url)
            future = self._futures.get(key)
            while future is not None and key in self._futures:
                finished, _ = wait([future], timeout=0.5)  # not future.result(timeout): a fetcher may raise TimeoutError itself
                if finished:
                    self._settle(key, future)
                elif tick:
                    tick()
            yield url, self._failed.pop(key, None)

    def close(self) -> None:
        """Stop: what is not started is dropped, what is running ends by itself."""
        self._executor.shutdown(wait=False, cancel_futures=True)
        if self._cover_executor is not None:
            self._cover_executor.shutdown(wait=False, cancel_futures=True)
        with self._guessed_lock:
            self._guessed.clear()


_FACTS: dict = {}  # {"stamp": ..., "facts": ...}: the last answer, for the library file as it was then
FACTS_SETTLED = 1.0  # seconds a library file must have stood still before its answer is kept (the clock's step: a second write could go unseen)


def _kept_facts(library) -> dict:
    """``library.known_facts(SOURCE)``, kept until the library file changes: each "which album is this file?" of the web page asked for it again (a quarter
    of a second on a fast machine, seconds on a busy one), and the library does not change between two of them."""
    stamp = library.file_stamp()
    if stamp is not None and _FACTS.get("stamp") == stamp:
        return _FACTS["facts"]
    facts = library.known_facts(SOURCE)
    newest = max((part[0] for part in stamp[1:] if part), default=0) if stamp else 0
    if stamp is not None and time.time_ns() - newest > FACTS_SETTLED * 1e9:
        _FACTS.clear()
        _FACTS.update(stamp=stamp, facts=facts)
    return facts


ACCENT_LETTERS = frozenset("aceinouy")  # what a letter that carries an accent (é ô ç ñ ü...) becomes once folded


def drops_accents(short: str, full: str) -> bool:
    """``short`` is ``full`` with one or two accented letters deleted: file names that lost them to a bad encoding
    (``Gnral`` for ``general``, ``fantme`` for ``fantome``, ``tte`` for ``tete``)."""
    gap = len(full) - len(short)
    if gap < 1 or gap > 2:
        return False
    found = 0
    for letter in full:
        if found < len(short) and short[found] == letter:
            found += 1
        elif letter not in ACCENT_LETTERS:
            return False
    return found == len(short)


def near_word(word: str, other: str) -> bool:
    """The same word, misspelt a little (four letters or more: short ones are too alike) or without its accented letters (three or more)."""
    return (len(word) > 3 and fuzz.ratio(word, other) >= 85) or (len(word) >= 3 and drops_accents(word, other))


class Bedetheque:
    """Look albums up on Bédéthèque, through the library cache.

    :param library: where responses are cached
    :param fetch: ``url -> bytes`` for album/series pages and covers; replaced in tests
    :param sitemap_fetch: ``url -> bytes`` for the sitemap files (defaults to ``fetch``)
    :param delay: ``(min, max)`` seconds slept before each *real* request
    :param sleep: how the polite wait is made, ``seconds -> None`` (tests give one that notes the time); by default `scheduler.polite_pause`, which ends at once when the import is stopped
    """

    name = SOURCE
    fetch_errors = (BlockedError, FileNotFoundError, OSError)  # (IncompletePage is an OSError)

    def __init__(self, library: Library, fetch: Callable[[str], bytes] = http_fetch,
                 delay: tuple[float, float] = (3, 10), sleep: Optional[Callable[[float], None]] = None,
                 sitemap_fetch: Optional[Callable[[str], bytes]] = None,
                 sitemap_delay: tuple[float, float] = (0.5, 1.5),
                 image_fetch: Optional[Callable[[str], bytes]] = None, parallel: int = 1):
        self.library = library
        self._fetch = fetch
        self._image_fetch = image_fetch or fetch
        self.parallel = parallel  # album pages fetched at once (see `prefetch`)
        self.active = 0       # pages being fetched right now (waiting the polite delay included)
        self._fetching: list[str] = []  # their addresses, in the order they started
        self.downloaded = 0   # pages fetched since `prefetch` started
        self._stats = threading.Lock()
        self._stopped = threading.Event()  # set by `stop_requests`: requests not yet sent are given up
        self._sitemap_fetch = sitemap_fetch or fetch
        self.delay = delay
        self.sitemap_delay = sitemap_delay
        self._sleep = sleep
        self._index: Optional[list[Candidate]] = None
        self._words: Optional[dict[str, list[int]]] = None
        self._by_id: Optional[dict[str, Candidate]] = None
        self._shared_key: Optional[tuple] = None  # (library file, sitemaps' signature) once the album list is loaded: what the shared copy is for
        self._facts: Optional[dict[str, dict]] = None
        self._series_details: dict[str, dict] = {}  # series page address -> what its page says (parsed once)

    # --------------------------------------------------------------- fetching
    def _get(self, kind: str, url: str, recache: bool = False, store: bool = True) -> bytes:
        if not recache:
            cached = self.library.cache_get(SOURCE, kind, url)
            if cached is not None and kind != "sitemap" and looks_blocked(200, cached):
                logger.warning(f"The stored {kind} for {url} is an anti-bot challenge page: dropped")
                self.library.cache_delete(SOURCE, kind, url)
                cached = None
            if cached is not None:
                return cached
        content = self._download(kind, url)
        if store and not self.library.readonly:  # (a library opened to be read only keeps nothing: the page is still of use to the caller)
            self.library.cache_put(SOURCE, kind, url, content)
        return content

    def _download(self, kind: str, url: str) -> bytes:
        """One real request, after the polite wait. Touches no database: it can run in a worker thread."""
        fetch = {"sitemap": self._sitemap_fetch, "cover": self._image_fetch}.get(kind, self._fetch)
        paced = bool(getattr(fetch, "paced", False))  # the fetcher waits its own endpoint's pause (the default one): no second, per-request wait here
        if not paced:
            wait = uniform(*(self.sitemap_delay if kind in ("sitemap", "letter") else self.delay))
            if self._sleep is not None:
                self._sleep(wait)
            else:
                scheduler.polite_pause(wait, self._stopped)  # (ends at once when the import is stopped)
        if self._stopped.is_set():
            raise RequestsStopped(f"{url}: the import was stopped")
        logger.debug(f"Fetching {url}")
        try:
            content = fetch(url, stopped=self._stopped) if paced else fetch(url)
        except FetchStopped as err:
            raise RequestsStopped(f"{url}: the import was stopped") from err
        if kind not in ("sitemap", "cover") and looks_blocked(200, content):  # whichever fetcher it came from
            raise BlockedError(f"{url}: the fetcher returned an anti-bot challenge page, not the page. "
                               "Nothing was stored.")
        if kind == "sitemap" and not sitemap.is_sitemap(content):  # an error page taken for the end of the list would cut it short for ever
            raise BlockedError(f"{url}: the answer is not a sitemap (an error, a rate limit or a challenge page). Nothing was stored.")
        return content

    def _tracked_download(self, url: str, kind: str = "album") -> bytes:
        with self._stats:
            self.active += 1
            self._fetching.append(url)
        try:
            return self._download(kind, url)
        finally:
            with self._stats:
                self.active -= 1
                self.downloaded += 1
                self._fetching.remove(url)

    def fetching_now(self) -> list[str]:
        """The short names of the pages being fetched right now (``Abaddon-Shadmi-Tome-1-Abaddon``), oldest first."""
        with self._stats:
            urls = list(self._fetching)
        return [re.sub(r"-\d+$", "", re.sub(r"\.html$", "", re.sub(r"^BD-", "", url.rsplit("/", 1)[-1]))) for url in urls]

    def series_href_of(self, url: str) -> Optional[str]:
        """The series page an album page (already in the library) needs to be complete, or ``None``: a one-shot, or
        no page stored. Reads the stored page; no request."""
        cached = self.library.cache_get(SOURCE, "album", url)
        if cached is None:
            return None
        fields, href = parser.parse_album_page(cached.decode("utf-8", errors="replace") if isinstance(cached, bytes) else cached, url)
        return href if href and fields.get("Tome") is not None else None

    def page_queue(self, workers: Optional[int] = None, cover_wanted: Optional[Callable[[str], bool]] = None) -> "PageQueue":
        """A queue that downloads album pages in the background while the caller goes on (see :class:`PageQueue`).
        ``cover_wanted(album id)``: also request that album's cover ahead, at the guessed address."""
        return PageQueue(self, max(1, workers or self.parallel), cover_wanted)

    def prefetch(self, urls: list[str], workers: Optional[int] = None, recache: bool = False, tick=None):
        """Download album pages ``workers`` at a time. Yields ``(url, error or None)`` in the order of ``urls``; each page
        is stored in the library by the calling thread as it is yielded, so the caller then finds it in the cache.

        Every request waits ``delay`` first, in its own thread: several workers fetch faster, not more politely.
        ``tick()`` is called about twice a second while the next page is awaited, so that a progress display can show
        what is going on (``active`` and ``downloaded`` count the pages being fetched and fetched so far).
        """
        from collections import deque
        from concurrent.futures import ThreadPoolExecutor
        from concurrent.futures import TimeoutError as Waiting

        workers = max(1, workers or self.parallel)
        self.active = self.downloaded = 0
        self._fetching = []
        todo = [u for u in urls if recache or self.library.cache_get(SOURCE, "album", u) is None]
        wanted = set(todo)
        executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="bdnex-page")
        waiting: deque = deque()
        queue = iter(todo)
        window = workers * 3  # how many are submitted ahead: bounds the pages held in memory

        def top_up():
            while len(waiting) < window:
                url = next(queue, None)
                if url is None:
                    return
                waiting.append((url, executor.submit(self._tracked_download, url)))

        try:
            top_up()
            results: dict[str, Optional[Exception]] = {}
            for url in urls:
                if url not in wanted:
                    yield url, None  # already in the library
                    continue
                while url not in results:  # the pages come back in the order they were asked for
                    head, future = waiting.popleft()
                    top_up()
                    try:
                        while True:
                            try:
                                content = future.result(timeout=0.5)
                                break
                            except Waiting:
                                if tick:
                                    tick()
                        self.library.cache_put(SOURCE, "album", head, content)
                        results[head] = None
                    except Exception as err:  # this page failed; the others go on
                        results[head] = err
                yield url, results.pop(url)
        finally:
            executor.shutdown(wait=False, cancel_futures=True)

    # --------------------------------------------------------------- sitemaps
    def update_sitemaps(self, recache: bool = False,
                        progress: Optional[Callable[[str], None]] = None) -> int:
        """Download (or refresh) sitemaps until the site serves an empty one.

        ``progress`` receives a short message per file fetched. Returns how many files were fetched.
        """
        fetched = 0
        for url in sitemap.sitemap_urls():
            cached = None if recache else self.library.cache_get(SOURCE, "sitemap", url)
            if cached is not None and not sitemap.is_sitemap(cached):  # stored by an earlier version that took an error page for the end
                logger.warning(f"The stored {url.rsplit('/', 1)[-1]} is not a sitemap: fetched again")
                cached = None
            if cached is not None:
                if sitemap.is_empty_sitemap(cached):
                    break
                continue
            if progress:
                progress(f"  sitemap {fetched + 1}: {url.rsplit('/', 1)[-1]}")
            content = self._get("sitemap", url, recache=True)
            fetched += 1
            if sitemap.is_empty_sitemap(content):
                break
        self._index = None
        self._words = None
        self._by_id: Optional[dict[str, Candidate]] = None
        self._facts: Optional[dict[str, dict]] = None
        return fetched

    # --------------------------------------------------------------- the letter index (every series by name)
    def update_series_index(self, recache: bool = False, progress: Optional[Callable[[str], None]] = None) -> int:
        """Read the 27 letter pages (``bandes_dessinees_0.html``, ``_a`` ... ``_z``) into the library's series index.

        A page already stored is parsed again without a request (``recache`` fetches it anew). Returns the number of series.
        A page that cannot be fetched stops the update with its error; what was read before stays."""
        for letter in letters.LETTERS:
            url = letters.letter_url(letter)
            if progress:
                progress(f"  series {letter.upper()}")
            content = self._get("letter", url, recache=recache)
            entries = letters.parse_letter_page(content, letter)
            announced = letters.announced_count(content)
            if letters.is_cut(content):
                self.library.cache_delete(SOURCE, "letter", url)  # a cut page stored would be read again as it is, and replace the letter's series
                raise IncompletePage(f"{url}: the page stops before its end (it says {announced or '?'} series, {len(entries)} were read): "
                                     "not stored, the series of that letter are as they were; run it again")
            if announced and len(entries) < announced * 0.9:
                logger.warning(f"{url}: the page says {announced} series, {len(entries)} were read")
            self.library.series_index_replace(SOURCE, [(e.series_id, e.name, e.folded, e.url, e.country, e.letter) for e in entries])
        self._series_catalogue = None
        return self.library.series_index_count(SOURCE)

    def series_count(self) -> int:
        return self.library.series_index_count(SOURCE)

    def series_catalogue(self) -> list[Candidate]:
        """Every series of the letter index as a candidate whose address is the series page's (empty before ``bdnex init`` read it).
        No network access. ``name`` is the readable title, so the album search ranks them the same way."""
        if getattr(self, "_series_catalogue", None) is None:
            self._series_catalogue = [Candidate(row["series_id"], row["url"], row["name"], None)
                                      for row in self.library.series_index_all(SOURCE)]
        return self._series_catalogue

    # -- MetadataSource protocol
    def is_ready(self) -> bool:
        return self.sitemaps_cached() > 0

    def prepare(self, recache: bool = False, progress: Optional[Callable[[str], None]] = None) -> None:
        self.update_sitemaps(recache=recache, progress=progress)

    def partial_info(self, candidate: Candidate) -> AlbumInfo:
        return parser.partial_album_info(candidate)

    def sitemaps_cached(self) -> int:
        """Number of cached, non-empty sitemap files."""
        count = 0
        for url in sitemap.sitemap_urls():
            content = self.library.cache_get(SOURCE, "sitemap", url)
            if content is None or sitemap.is_empty_sitemap(content) or not sitemap.is_sitemap(content):
                break
            count += 1
        return count

    INDEX_KEY = ("index", "sitemaps")  # the parsed album list, kept in the library (kind, url of its `source_cache` row)

    def _sitemap_signature(self) -> str:
        """Changes whenever a stored sitemap does (a new file, one fetched again, another size): what a stored index is checked against."""
        row = self.library.conn.execute(
            "SELECT COUNT(*), MAX(fetched), SUM(LENGTH(content)) FROM source_cache WHERE source = ? AND kind = 'sitemap'", (SOURCE,)).fetchone()
        return f"{row[0]}|{row[1]}|{row[2]}"

    def _stored_index(self, signature: str) -> Optional[list[Candidate]]:
        """The album list as parsed last time, when the sitemaps are still the same ones (parsing 55 files and slugging 370,000 addresses
        takes seconds; this takes a fraction of one)."""
        raw = self.library.cache_get(SOURCE, *self.INDEX_KEY)
        if raw is None:
            return None
        try:
            data = json.loads(zlib.decompress(raw))
            if data.get("sig") != signature:
                return None
            return [Candidate(i, u, n, v) for i, u, n, v in zip(data["ids"], data["urls"], data["names"], data["volumes"])]
        except (ValueError, KeyError, zlib.error, TypeError):
            return None  # damaged or from another version: parsed again

    def _store_index(self, signature: str, index: list[Candidate]) -> None:
        data = {"sig": signature, "ids": [c.source_id for c in index], "urls": [c.url for c in index],
                "names": [c.name for c in index], "volumes": [c.volume for c in index]}
        try:
            self.library.cache_put(SOURCE, *self.INDEX_KEY, zlib.compress(json.dumps(data, separators=(",", ":")).encode("utf-8"), 3))
        except Exception as err:  # a read-only library, or a lock: it is only a speed-up
            logger.debug(f"the parsed album list was not kept: {err}")

    def _shared_get(self, what: str):
        """What another source of this process already built for the same library and sitemaps (``None``: nothing yet)."""
        with _SHARED_LOCK:
            return _SHARED[what] if self._shared_key is not None and _SHARED["key"] == self._shared_key else None

    def _shared_put(self, what: str, value) -> None:
        if self._shared_key is None:
            return
        with _SHARED_LOCK:
            if _SHARED["key"] != self._shared_key:
                _SHARED.update(key=self._shared_key, index=None, words=None, ids=None)
            _SHARED[what] = value

    def _load_index(self) -> list[Candidate]:
        if self._index is None:
            signature = self._sitemap_signature()
            path = getattr(self.library, "path", None)
            self._shared_key = None if path in (None, ":memory:") else (str(path), signature)
            with _BUILD_LOCK:
                shared = self._shared_get("index")
                if shared is not None:
                    self._index = shared
                    return self._index
                return self._build_index(signature)
        return self._index

    def _build_index(self, signature: str) -> list[Candidate]:
        if self._index is None:
            stored = self._stored_index(signature)
            if stored:
                self._index = stored
                self._shared_put("index", stored)
                return self._index
            index: list[Candidate] = []
            for url in sitemap.sitemap_urls():
                content = self.library.cache_get(SOURCE, "sitemap", url)
                if content is None or sitemap.is_empty_sitemap(content):
                    break
                if not sitemap.is_sitemap(content):  # not the end of the list: damaged. The albums after it are missing until `bdnex init`
                    logger.warning(f"The stored {url.rsplit('/', 1)[-1]} is not a sitemap: the album list stops there; `bdnex init` fetches it again")
                    break
                index.extend(sitemap.parse_sitemap(content))
            if not index:
                raise FileNotFoundError("No Bédéthèque sitemaps cached: run update_sitemaps() first")
            self._index = index
            self._store_index(signature, index)
            self._shared_put("index", index)
        return self._index

    # --------------------------------------------------------------- matching
    def catalogue(self) -> list[Candidate]:
        """Every album of the cached album list (for searching it by hand). No network access."""
        return self._load_index()

    ALBUM_PAGE = re.compile(r"^https?://(?:www\.|m\.)?bedetheque\.com/BD-[^/\s]+-\d+\.html$", re.I)

    def candidate_from_url(self, url: str) -> Optional[Candidate]:
        """The album a typed-in page address stands for (``None`` if it is not an album page of the site)."""
        url = (url or "").strip().split("#")[0].split("?")[0]
        if not self.ALBUM_PAGE.match(url):
            return None
        url = re.sub(r"^https?://(?:www\.|m\.)?", "https://www.", url, flags=re.I)
        source_id = sitemap.source_id_from_url(url)
        if source_id is None:
            return None
        return Candidate(source_id, url, sitemap.normalise_slug(url), sitemap.volume_from_url(url))

    SERIES_PAGE = re.compile(r"^https?://(?:www\.|m\.)?bedetheque\.com/serie-(\d+)-BD-([^/\s]+)\.html$", re.I)

    def is_series_address(self, text: str) -> bool:
        return bool(self.SERIES_PAGE.match((text or "").strip().split("#")[0].split("?")[0]))

    def series_by_address(self, text: str) -> Optional[tuple[str, str, list[Candidate]]]:
        """``(series id, name, its albums)`` for the address of a series page (``bedetheque.com/serie-18658-BD-Boys.html``), or
        ``None`` when it is not one. The page is read from the library, or fetched once when it is not there."""
        match = self.SERIES_PAGE.match((text or "").strip().split("#")[0].split("?")[0])
        if match is None:
            return None
        url = f"https://www.bedetheque.com/serie-{match.group(1)}-BD-{match.group(2)}.html"
        details = self._series_details.get(url)
        if details is None:
            html = self._get("series", url).decode("utf-8", errors="replace")
            details = self._series_details[url] = parser.parse_series_details(html, match.group(2))
        albums = [c for c in (self.candidate_from_url(a["url"]) for a in details.get("albums", [])) if c is not None]
        return match.group(1), match.group(2).replace("-", " "), albums

    def series_albums(self, url: str) -> list[dict]:
        """The albums a series page lists (``source_id``, ``url``, ``volume``, ``title``): from the library, or fetched once and kept like any series page.
        Nothing else is stored: it makes no series of the library. ``FileNotFoundError`` when the address is not a series page."""
        match = self.SERIES_PAGE.match((url or "").strip().split("#")[0].split("?")[0])
        if match is None:
            raise FileNotFoundError(f"{url} is not a series page")
        html = self._get("series", url).decode("utf-8", errors="replace")
        return parser.parse_series_details(html, match.group(2)).get("albums", [])

    def author_page(self, url: str, refresh: bool = False) -> dict:
        """An author's page, parsed (see ``parser.parse_author_page``): from the library, or fetched once and kept (``refresh``: asked again). It lists the
        author's SERIES; the volumes of one are on the series' own page. ``FileNotFoundError`` when the address is not an author's page (nothing is kept)."""
        html = self._get("author", url, recache=refresh).decode("utf-8", errors="replace")
        page = parser.parse_author_page(html)
        if not page:
            self.library.cache_delete(SOURCE, "author", url)
            raise FileNotFoundError(f"{url} is not an author's page")
        return page

    def candidate_for(self, text: str) -> Optional[Candidate]:
        """The album a user means by an address or an album number (``None``: neither is an album of the site).

        A number is looked up in the album list; an address of an album page is accepted even when the list is older
        than the album (the person who gives it is looking at the page)."""
        text = (text or "").strip()
        if text.isdigit():
            return self._ids().get(text)
        return self.candidate_from_url(text)

    def known_candidate_from_url(self, url: str) -> Optional[Candidate]:
        """The album of the album list that an address stands for, or ``None``: not an album page, or an album
        that is not in the list (a stale or wrong address, a list older than the album: ``bdnex init`` refreshes it).
        Used for a file's own tag, which must not name an album that cannot be found."""
        named = self.candidate_from_url(url)
        if named is None:
            return None
        return self._ids().get(named.source_id)

    def _ids(self) -> dict[str, Candidate]:
        if self._by_id is None:
            index = self._load_index()
            with _BUILD_LOCK:
                self._by_id = self._shared_get("ids")
                if self._by_id is None:
                    self._by_id = {c.source_id: c for c in index}
                    self._shared_put("ids", self._by_id)
        return self._by_id

    def album_count(self) -> int:
        """Albums in the cached sitemaps (0 when there are none)."""
        try:
            return len(self._load_index())
        except FileNotFoundError:
            return 0

    def warm(self) -> None:
        """Load the matching index now, so worker processes forked later share it."""
        self._word_index()
        self._ids()
        self.facts()

    def facts(self) -> dict[str, dict]:
        """The year, publisher, series and credits of the albums whose page was read (loaded once, before the
        workers fork: a worker never touches the database). Albums read later in the run are not in it."""
        if getattr(self, "_facts", None) is None:
            self._facts = _kept_facts(self.library)
        return self._facts

    def guess_cover_url(self, candidate: Candidate) -> str:
        """Where the cover of an album whose page was not read most likely is: the site names it after the album's id
        (``Couv_<id>.jpg``). A guess, not a read address: a missing picture is simply not compared."""
        return f"https://www.bedetheque.com/media/Couvertures/Couv_{candidate.source_id}.jpg"

    def cover_url_of(self, candidate: Candidate) -> Optional[str]:
        """The real address of the cover of an album, read from its page (one request when the page is not stored; the page is
        kept). The guess (:meth:`guess_cover_url`) is wrong for about one album in five (``BatmanDarkKnightLaReleveint_24012005.jpg``)."""
        html = self._get("album", candidate.url).decode("utf-8", errors="replace")
        fields, _ = parser.parse_album_page(html, candidate.url)
        return fields.get("cover_url") or None

    def facts_of(self, candidate: Candidate) -> Optional[dict]:
        """What the library knows of a candidate beyond its address (``None``: its page was never read)."""
        return self.facts().get(candidate.source_id)

    def _word_index(self) -> dict[str, "array[int]"]:
        """word -> positions in the index of the candidates containing it (built once)."""
        if self._words is None:
            index = self._load_index()
            with _BUILD_LOCK:
                self._words = self._shared_get("words")
                if self._words is None:
                    words: dict[str, array] = {}  # (an array of 4-byte numbers: a list of Python ints was about two million objects for the whole list)
                    for pos, cand in enumerate(index):
                        for word in set(cand.name.split()):
                            if not (word.isdigit() and len(word) <= 3):
                                words.setdefault(word, array("I")).append(pos)
                    self._words = words
                    self._shared_put("words", words)
        return self._words

    def _pool(self, words: list[str]) -> set[int]:
        """Positions of the candidates sharing a (possibly misspelt) word with the query."""
        index = self._word_index()
        pool: set[int] = set()
        for word in words:
            postings = index.get(word)
            if postings is None and len(word) > 3:
                near = process.extract(word, list(index), scorer=fuzz.ratio, limit=3, score_cutoff=85)
                postings = [pos for other, _, _ in near for pos in index[other]]
                if not postings:  # a name that lost its accented letters (`Gnral`): the words it is one of
                    postings = [pos for other in index if drops_accents(word, other) for pos in index[other]]
            if postings and len(postings) <= MAX_POSTINGS:  # too common a word narrows nothing
                pool.update(postings)
        return pool

    @staticmethod
    def _score_parts(words: list[str], cand: Candidate) -> tuple[float, list[str]]:
        """0-100: how many query words the candidate has, and how close the texts are; and the same in words.

        The volume is not part of this: the importer adjusts for it (``matching.rerank``).
        """
        cand_words = [w for w in cand.name.split() if not (w.isdigit() and len(w) <= 3)]  # volumes out, years in
        known = set(cand_words)
        hits = sum(1 for w in words if w in known or any(near_word(w, c) for c in cand_words))
        coverage = hits / len(words)
        present = {c: c in words or any(near_word(w, c) for w in words) for c in cand_words}
        extra = sum(1 for c in cand_words if not present[c] and not c.isdigit())  # years do not count
        closeness = fuzz.ratio(" ".join(words), " ".join(cand_words))
        score = 60 * coverage + 0.4 * closeness - min(extra, 6) * 1.5 * coverage
        parts = [f"{hits} of {len(words)} words of the name found: {60 * coverage:.0f}",
                 f"the texts are {closeness:.0f}% alike: {0.4 * closeness:.0f}"]
        if extra:
            parts.append(f"{extra} word(s) of the album not in the name: -{min(extra, 6) * 1.5 * coverage:.0f}")
        # every word of the album name is in the file name: the rest is probably author names
        title = {c for c in cand_words if not c.isdigit()}
        distinctive = len(title) >= 3 or (len(title) == 2 and sum(map(len, title)) >= 12)
        if distinctive and all(present[c] for c in title):
            unexplained = sum(1 for w in words if w not in known)
            spelt = sum(1 for c in title if c not in words)  # present only as a misspelt or accent-less word: a little less sure
            floor = 85 - 2 * min(unexplained, 5) - 4 * min(spelt, 3)
            if floor > score:
                parts.append(f"every word of the album's name is in the file name: at least {floor}")
            score = max(score, floor)
        return max(0.0, min(100.0, score)), parts

    @classmethod
    def _score(cls, words: list[str], cand: Candidate) -> float:
        return cls._score_parts(words, cand)[0]

    def explain(self, name: str, cand: Candidate) -> tuple[float, list[str]]:
        """The title score of a candidate for a name, and where its points come from (what ``candidates`` shows)."""
        words, _ = sitemap.query_tokens(name)
        if not words:
            return 0.0, []
        return self._score_parts(words, cand)

    @staticmethod
    def _has_volume(cand: Candidate, volumes: list[int]) -> bool:
        """The album is one of the wanted volumes: by its ``-Tome-N``, or else by a number in its title (``05-La-Gazette-n5``)."""
        if cand.volume in volumes:
            return True
        if cand.volume is not None:
            return False
        numbers = {int(w.lstrip("n") or 0) for w in cand.name.split() if (w.isdigit() or re.fullmatch(r"n\d+", w)) and len(w.lstrip("n")) <= 3}
        return any(v in numbers for v in volumes)

    def candidates(self, name: str, limit: int = 5) -> list[tuple[Candidate, float]]:
        """Best matches for ``name`` (score 0-100). No network access.

        Candidates are looked up by word, then scored on word coverage and text similarity, so
        ``Bleach 68`` finds ``bleach 68 the ordinary peace`` and ignores ``peach 6``.
        """
        index = self._load_index()
        words, volumes = sitemap.query_tokens(name)
        if words:
            pool = self._pool(words)
            if pool:
                # a series has many albums with the same title score: keep the wanted volume in the cut
                scored = sorted(((self._score(words, index[pos]), pos) for pos in pool),
                                key=lambda sp: sp[0] + (VOLUME_TIEBREAK if self._has_volume(index[sp[1]], volumes) else 0),
                                reverse=True)
                return [(index[pos], score) for score, pos in scored[:limit]]
        query = sitemap.remove_common_words(name)
        hits = process.extract(query, [c.name for c in index], scorer=fuzz.ratio, limit=limit)
        return [(index[pos], score) for _, score, pos in hits]

    def albums_of_series(self, key: str) -> list[Candidate]:
        """The albums of a series (its key is ``partial_info(...).series.source_id``), from the album list alone: the series is the start of
        the address (``BD-Bob-Morane-03-Lombard-Tome-7-...``). No page is read, so it is only as good as the addresses are: an album
        listed without ``-Tome-N-`` has no series here."""
        if getattr(self, "_by_series", None) is None:
            groups: dict[str, list[Candidate]] = {}
            for cand in self._load_index():
                series = parser.partial_album_info(cand).series
                if series is not None:
                    groups.setdefault(series.source_id, []).append(cand)
            self._by_series = groups
        return self._by_series.get(key, [])

    def albums_in(self, series: Candidate, pages: bool = True) -> list[Candidate]:
        """The albums of a series of the letter index: from the album list when the addresses agree, else (``pages``) from the series' own page, which is
        read once and kept."""
        found = self.SERIES_PAGE.match(series.url)
        slug = re.sub(r"__\d+$", "", found.group(2)).replace("-", " ").lower() if found else ""
        albums = self.albums_of_series(f"slug:{slug}") if slug else []
        if albums or not pages:
            return albums
        listed = self.series_by_address(series.url)
        return listed[2] if listed else []

    def _numeric_titles(self) -> dict[tuple[str, ...], list[int]]:
        """Albums whose title is made only of small numbers (``14-18``, ``666``): numbers -> positions in the index.

        Such a title has no word to find it by, and small numbers are not indexed (they are volumes). The title is what
        stands before ``-Tome-N`` in the page address (or all of it, for an album with no volume).
        """
        if getattr(self, "_numeric", None) is None:
            numeric: dict[tuple[str, ...], list[int]] = {}
            for pos, cand in enumerate(self._load_index()):
                slug = re.sub(r"\.html$", "", cand.url.rsplit("/", 1)[-1])
                slug = re.sub(r"^BD-", "", slug)
                head = re.split(r"-Tome-\d", slug, maxsplit=1)[0] if "-Tome-" in slug else re.sub(r"-\d+$", "", slug)
                tokens = head.split("-")
                if tokens and all(t.isdigit() and len(t) <= 3 for t in tokens):
                    numeric.setdefault(tuple(t.lstrip("0") or "0" for t in tokens), []).append(pos)
            self._numeric = numeric
        return self._numeric

    def numeric_title_candidates(self, numbers: list[str], limit: int = 20) -> list[tuple[Candidate, float]]:
        """The albums titled with exactly these numbers (``["14", "18"]``: the series ``14-18``), a good score each: the
        title is a perfect match, the volume is for the caller to check."""
        index = self._load_index()
        key = tuple(n.lstrip("0") or "0" for n in numbers)
        found = [index[pos] for pos in self._numeric_titles().get(key, [])]
        found.sort(key=lambda c: (c.volume is None, c.volume or 0))
        return [(cand, NUMERIC_TITLE_SCORE) for cand in found[:limit]]

    # ------------------------------------------------------------------ pages
    def album_info(self, url: str, recache: bool = False, album_fresh: bool = False) -> AlbumInfo:
        """Fetch (or read from cache) an album and its series page, return its metadata.
        ``album_fresh``: the album page was just downloaded (``prefetch``), only the series page is asked for again."""
        html = self._get("album", url, recache and not album_fresh).decode("utf-8", errors="replace")
        fields, series_href = parser.parse_album_page(html, url)
        if set(fields) <= {"album_url"}:  # nothing of an album in it (a page cut short, an error page we do not know): never keep it, never make an empty album of it
            self.library.cache_delete(SOURCE, "album", url)
            raise BlockedError(f"{url}: the page holds no album (an error page, or the site changed). Nothing was stored.")

        abstract, series_extra, series_failed = None, {}, False
        if series_href and fields.get("Tome") is not None:
            try:
                details = None if recache else self._series_details.get(series_href)
                if details is None:  # a series page is read once per run, not once per album of the series (the slow part of a reparse)
                    series_html = self._get("series", series_href, recache).decode("utf-8", errors="replace")
                    details = self._series_details[series_href] = parser.parse_series_details(series_html)
                details = dict(details)
                abstract = details.pop("summary", None)
                series_extra = details  # the albums the series page lists
            except Exception as err:  # a missing series page must not lose the album
                from bdnex.importer.registry import OfflineError

                # working offline (`import --reparse`) the series pages never fetched are expected to be missing: not a warning
                (logger.debug if isinstance(err, OfflineError) else logger.warning)(f"Series page {series_href} unavailable: {err}")
                series_failed = not isinstance(err, OfflineError)
        info = parser.build_album_info(fields, series_href, abstract, series_extra)
        if series_failed:  # the album is kept, but it is not complete: without this mark `import --fetch` would never ask for the page again
            info.extra = {**(info.extra or {}), "partial": True, "series_page_missing": True}
        return info


    def stop_requests(self) -> None:
        """The import is being stopped (Ctrl-C): the waiting and queued requests give up, only the ones in flight end."""
        self._stopped.set()

    def allow_requests(self) -> None:
        """A new run starts: requests are sent again."""
        self._stopped.clear()

    def fetch_cover(self, url: str) -> bytes:
        """One polite request for a cover. Touches no database (nor the cache): it can run in a worker thread."""
        return self._download("cover", url)

    def cover_image(self, url: str, recache: bool = False) -> Optional[bytes]:
        """The image at ``url`` (an album's ``cover_url``): one polite request. It is not kept in the library
        cache: the importer saves it as a file (``cover.dir``)."""
        return self._get("cover", url, recache, store=False) if url else None
