"""Identify files and search the album list with no network: the entry point for programs that use bdnex as a library.

This is the supported way to ask "which album is this file?" from Python. It is the same matcher the import uses
(:func:`bdnex.importer.matching.find_matches`), over the album list and the pages that are already stored; nothing is requested from
the site, nothing is written to the library (it is opened read-only, so it is not even upgraded) and no file is read except
the one asked about (its ComicInfo tags are used as hints). Do not import ``Bedetheque._load_index`` / ``_pool`` / ``_score``: they change.

    from bdnex.offline import OfflineSearch

    with OfflineSearch() as index:                       # the settings of the user's bdnex.yaml
        for match in index.identify("/inbox/Yoko Tsuno - T02.cbz", limit=3):
            print(match.score, match.candidate.url, match.parts)
        for candidate, score in index.search("batman dark victory"):
            print(score, candidate.url)
"""

from __future__ import annotations

from typing import Optional

from bdnex.config import Settings, load_config
from bdnex.importer.matching import Match, find_matches
from bdnex.importer.source import Candidate

__all__ = ["OfflineSearch", "NotReady"]


class NotReady(LookupError):
    """There is no library or no album list yet (``bdnex init`` downloads it): nothing to search."""


class OfflineSearch:
    """The album list and the stored pages, searched offline. Use it as a context manager (it holds the library open, read-only).

    ``settings`` defaults to the user's configuration (``bdnex.yaml``)."""

    def __init__(self, settings: Optional[Settings] = None):
        self.settings = settings if settings is not None else load_config().settings
        self._library = None
        self._source = None
        self._albums = None

    def __enter__(self) -> "OfflineSearch":
        from bdnex.importer.registry import create_source, offline_settings
        from bdnex.library import Library

        if not self.settings.library_path.exists():
            raise NotReady(f"No library yet ({self.settings.library_path}): run `bdnex init` first.")
        self._library = Library.for_settings(self.settings, readonly=True)
        try:
            self._source = create_source(self.settings.source, self._library, offline_settings(self.settings))
            if not self._source.is_ready():
                raise NotReady("The album list is not downloaded yet: run `bdnex init` first.")
            warm = getattr(self._source, "warm", None)
            if warm:
                warm()
        except BaseException:
            self.close()
            raise
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        if self._library is not None:
            self._library.close()
            self._library = None

    def identify(self, path: str, limit: int = 5) -> list[Match]:
        """The albums the file could be, best first, scored 0-100 like the import does (``Match.score``, with ``doubt`` and ``parts`` saying why).
        The name, its folders and the volume are read from ``path`` (the file is not required to exist; when it does, its own tags help)."""
        return find_matches(self._source, str(path), limit=limit)

    def search(self, text: str, limit: int = 20) -> list[tuple[Candidate, float]]:
        """The albums of the whole list that look like ``text``, best first (every word in the name, a typo forgiven; ``batmandarkvic2`` works too)."""
        from bdnex.importer.album_search import AlbumList

        if self._albums is None:
            self._albums = AlbumList(self._source)
        return self._albums.search(text, limit=limit)[0]
