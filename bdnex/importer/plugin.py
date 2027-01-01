"""The base of a plugin: what every site needs, done once (:class:`Site`). The author writes what is the site's own: how to read a page, and how to search.

It makes an :class:`~bdnex.importer.source.AddressSource`; a source that fits none of this can still be written by hand.
"""

from __future__ import annotations

import dataclasses
import json
import re
from dataclasses import dataclass
from typing import Any, Callable, Optional
from urllib.parse import urlencode

from bdnex.importer.source import Offer, Proposal, SourceError
from bdnex.library.models import AlbumInfo
from bdnex.library.plugin_store import PluginStore


@dataclass(frozen=True)
class Book:
    """One book of a series page."""

    address: str
    label: str
    number: Optional[int] = None  # its volume: a file is given the book with the number in its name


class Site:
    """Write ``name``, ``address`` and :meth:`book`; :meth:`books` when the site has pages of series; ``search(text)`` when it can be searched."""

    name = ""     # short and unique: what the albums are stored under, so never change it
    title = ""    # the name people know it by
    address = ""  # a regular expression for the address of its pages

    keep_days = 30  # a page that was read is not asked again for this long

    def __init__(self, settings):
        self.settings = settings
        self.options: dict[str, Any] = settings.plugins.get(self.name) or {}  # what the configuration says under ``plugins: NAME:``
        self.store = PluginStore(settings, self.name)

    # ------------------------------------------------------------------------------------------ yours
    def book(self, address: str) -> AlbumInfo:
        """The book of this page. ``cover_url`` is enough for its cover: it is downloaded and compared with the file's."""
        raise NotImplementedError

    def books(self, address: str) -> Optional[list[Book]]:
        """The books of the page of a series, ``None`` when the page is one book."""
        return None

    # ------------------------------------------------------------------------------------------ tools
    def get(self, url: str, params: Optional[dict] = None, secret: Optional[dict] = None, headers: Optional[dict] = None) -> bytes:
        """What is at ``url``, asked politely (``bdnex.net``) and kept ``keep_days``. ``secret``: parameters that are sent and never stored or said (a key)."""
        return self._ask(url, params, secret, headers, lambda body: body)

    def json(self, url: str, params: Optional[dict] = None, secret: Optional[dict] = None, headers: Optional[dict] = None) -> Any:
        """:meth:`get`, for an API that answers in JSON."""
        return self._ask(url, params, secret, headers, json.loads)

    def page(self, url: str) -> str:
        """A web page, through your page fetcher (the ``fetch`` section), for a site that refuses programs. Kept as :meth:`get` does."""
        from bdnex.fetchers import build_fetcher
        from bdnex.importer.bedetheque.bedetheque import looks_blocked

        kept = self.store.get(url, self.keep_days)
        if kept is None:
            try:
                kept = build_fetcher(self.settings)(url)
            except (OSError, RuntimeError, ValueError) as err:
                raise SourceError(f"{self._title}: the page could not be read ({err})") from err
            if looks_blocked(200, kept):
                raise SourceError(f"{self._title} asked for a proof that you are not a robot, and gave no page")
            self.store.put(url, kept)
        return kept.decode("utf-8", "replace")

    def _ask(self, url, params, secret, headers, read: Callable[[bytes], Any]) -> Any:
        import requests

        from bdnex import net

        def with_(more):
            return url + ("&" if "?" in url else "?") + urlencode(more, doseq=True) if more else url

        name = with_(params)
        kept = self.store.get(name, self.keep_days)
        if kept is not None:
            return read(kept)
        try:
            answer = net.get(with_({**(params or {}), **(secret or {})}), headers={"User-Agent": "bdnex", **(headers or {})})
        except requests.RequestException as err:  # (its text has the whole address, the key included: only its kind is said)
            raise SourceError(f"{self._title} does not answer ({type(err).__name__})") from None
        if answer.status_code == 429:
            raise SourceError(f"{self._title} says it was asked too much at once: wait a minute and try again")
        if answer.status_code != 200:
            raise SourceError(f"{self._title} has no such page" if answer.status_code == 404 else f"{self._title} refused (error {answer.status_code})")
        try:
            value = read(answer.content)
        except ValueError as err:
            raise SourceError(f"{self._title} gave something else than the answer that was asked for") from err
        self.store.put(name, answer.content)  # (only now: an answer that can not be read is asked again)
        return value

    # ------------------------------------------------------------------------------------------ done for you
    @property
    def _title(self) -> str:
        return self.title or self.name

    def claims(self, text: str) -> bool:
        return bool(self.address) and re.match(self.address, (text or "").strip(), re.I) is not None

    def canonical(self, text: str) -> str:
        return text.strip().split("#")[0]

    def propose(self, text: str, paths: list[str]) -> Proposal:
        from bdnex.importer.folders import title_and_volume

        address = self.canonical(text)
        books = self.books(address)
        if books is None:
            if len(paths) != 1:
                raise ValueError(f"That page of {self._title} is one book: tick one file.")
            info = self.album(address, paths[0])
            return Proposal(info.title, {paths[0]: Offer(address, f"{info.series.name} - {info.title}" if info.series else info.title)})
        if not books:
            raise ValueError(f"{self._title} lists no book on that page.")
        by_number = {}
        for book in books:
            by_number.setdefault(book.number, book)
        numbers = {path: title_and_volume(path)[1] for path in paths}
        rows = {path: Offer(by_number[n].address, by_number[n].label) for path, n in numbers.items() if n is not None and n in by_number}
        return Proposal(self._title, rows, [Offer(book.address, book.label) for book in books], f"{len(rows)} of {len(paths)} file(s) find their volume.")

    def album(self, target: str, path: str) -> AlbumInfo:
        info = self.book(target)
        series = dataclasses.replace(info.series, source=self.name) if info.series else None
        return dataclasses.replace(info, source=self.name, series=series, url=info.url or target)  # (stored under this source, whatever the author wrote)

    def cover(self, info: AlbumInfo) -> Optional[str]:
        from bdnex.importer.covers import keep_cover

        return keep_cover(self.settings, info)
