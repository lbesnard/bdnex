"""The contract between the importer and a metadata source plugin.

A plugin turns one website or database into :class:`~bdnex.library.AlbumInfo` objects. The importer
asks it for candidates, scores them, fetches the chosen one and stores the result with
``Library.add_album``; the plugin never writes to the database itself, except for the response cache
(``Library.cache_put`` / ``cache_get`` / ``cache_clear``).
"""

from __future__ import annotations

import re

from dataclasses import dataclass, field
from typing import Callable, Optional, Protocol, runtime_checkable

from bdnex.library.models import AlbumInfo


@dataclass(frozen=True, slots=True)  # (slots: 373,000 of them are kept in memory; a `__dict__` each was about a third of their size)
class Candidate:
    """One possible album for a file name, found without any network access."""

    source_id: str  # id of the album at the source; (plugin name, source_id) identifies an album
    url: str  # what ``album_info`` is called with
    name: str  # normalised text the file name was compared with
    volume: Optional[int] = None  # None for one-shots and specials

    @property
    def kind(self) -> str:
        return "series" if self.volume is not None else "oneshot"


@runtime_checkable
class MetadataSource(Protocol):
    name: str
    """Short unique name, stored as ``AlbumInfo.source``."""

    fetch_errors: tuple[type[Exception], ...]
    """Exceptions meaning "this page can not be fetched now". The importer then falls back to
    :meth:`partial_info` instead of failing the file."""

    def is_ready(self) -> bool:
        """True when local data needed for :meth:`candidates` is available (e.g. a downloaded index)."""

    def prepare(self, recache: bool = False, progress: Optional[Callable[[str], None]] = None) -> None:
        """Download or refresh that local data. Called when not ready, or with ``--fetch --force``."""

    def candidates(self, query: str, limit: int = 5) -> list[tuple[Candidate, float]]:
        """Best matches for a file name as (candidate, score 0-100). Must not use the network."""

    def album_info(self, url: str, recache: bool = False) -> AlbumInfo:
        """Full metadata of a candidate. May use the network (through the cache); raise one of
        ``fetch_errors`` when the page is unavailable."""

    def partial_info(self, candidate: Candidate) -> AlbumInfo:
        """What can be known from the candidate alone, with ``extra={"partial": True}``."""


# Optional: ``cover_image(url, recache=False) -> bytes | None`` returns an album's cover (``cover.check``).
# Optional: ``catalogue() -> list[Candidate]`` is every album known locally, so the user can search it by hand.
# Optional: ``warm() -> None`` loads the local matching data before the importer forks its worker
# processes (they then share it instead of loading it each).
REQUIRED = ("name", "fetch_errors", "is_ready", "prepare", "candidates", "album_info", "partial_info")


def check_source(source: object, spec: str = "") -> None:
    """Raise ``TypeError`` naming every member a plugin forgot."""
    missing = [member for member in REQUIRED if not hasattr(source, member)]
    if missing:
        raise TypeError(f"source {spec or type(source).__name__} is missing: {', '.join(missing)}")


def display_name(candidate: Candidate) -> str:
    """A readable title for a candidate: the words of its page address, or its normalised name."""
    slug = candidate.url.rsplit("/", 1)[-1]
    if slug.startswith("BD-") and slug.endswith(".html"):
        return re.sub(r"-\d+$", "", slug[3:-5]).replace("-", " ")
    return candidate.name


# -------------------------------------------------------------------------------------------- sources you give an address to
# A second kind of source: it has no list to match file names against. The person gives the address of a page (or finds it with the source's own
# search), and the source says which album each file would get. Plugins: a file in the plugins folder, or the ``bdnex.address_sources`` entry point group.


class SourceError(RuntimeError):
    """Said to the person as it is (no key, a limit, a page that is not there...)."""


@dataclass(frozen=True)
class Offer:
    """One album a file could be given: ``id`` is what :meth:`AddressSource.album` is called with."""

    id: str
    label: str


@dataclass
class Proposal:
    """What an address stands for, before anything is linked."""

    title: str
    rows: dict[str, Offer]  # file path -> the album it would get (a file that is left out gets none)
    choices: list[Offer] = field(default_factory=list)  # the other albums of the address, to give a file by hand
    note: str = ""


@dataclass(frozen=True)
class Hit:
    """One answer of a source's search: a page to choose, used exactly as if the person had pasted its address."""

    address: str  # an address the source :meth:`~AddressSource.claims`
    label: str
    detail: str = ""  # what tells it from the others of the same name: the year, the publisher...
    series: bool = False  # the page of a series (each file gets the album with its number), not of one book


@runtime_checkable
class AddressSource(Protocol):
    """Built as ``factory(settings)``."""

    name: str
    """Short unique name, stored as ``AlbumInfo.source``."""

    def claims(self, text: str) -> bool:
        """Is ``text`` an address of this source?"""

    def canonical(self, text: str) -> str:
        """``text`` in the one form of that address."""

    def propose(self, text: str, paths: list[str]) -> Proposal:
        """Which album each file would get. May use the network; raises ``ValueError`` or :class:`SourceError`."""

    def album(self, target: str, path: str) -> AlbumInfo:
        """The album of an :class:`Offer` (or of the address of one album), for the file at ``path``."""


# Optional: ``title``: the name people know it by ("Comic Vine"); without it, ``name``.
# Optional: ``search(text) -> list[Hit]``: the pages these words find, best first. May use the network; asked only when the person presses Search.
# ``search_help``: a line about it, shown under the box.
# Optional: ``missing() -> str``: what has to be set up before it can be used, in a sentence ("" when nothing is).
# Optional: ``cover(info) -> str | None`` saves the album's cover (``cover.dir``) and returns its relative path.
ADDRESS_REQUIRED = ("name", "claims", "canonical", "propose", "album")


@dataclass(frozen=True)
class Printed:
    """One detail read on a cover."""

    value: str
    printed: str = ""  # the words of the cover it comes from, shown to the person
    agrees: bool = False  # a second reading found it too
    source: str = ""  # the address of the page that says it, when it was not read on the cover


@dataclass(frozen=True)
class Reading:
    """What a :class:`CoverReader` found. Give what there is: any part may be empty."""

    words: str = ""  # to put in the search box, for the person to correct
    fields: dict[str, Printed] = field(default_factory=dict)  # a key of the edit form (``title``, ``series``, ``volume``, ``writer``...) -> the detail
    hits: list[Hit] = field(default_factory=list)  # pages it found itself: of Bédéthèque, or of a source that is there
    cost: float = 0.0  # dollars
    note: str = ""  # a sentence for the person: how sure it is, and why


@runtime_checkable
class CoverReader(Protocol):
    """Looks at the cover of one file, only when the person presses the button. Built as ``factory(settings)``."""

    name: str
    sends: str
    """Who receives the picture, in a word or two ("OpenAI"); ``""`` when it does not leave this computer. The person reads it before."""

    def look(self, page: bytes, name: str = "") -> Reading:
        """``page``: the first page as it is in the file (``bdnex.pictures.for_reading(page, 800)`` makes it small). ``name``: the file's, when the person lets it be
        sent. Raises :class:`SourceError`."""


# Optional: ``title``, ``help``, ``missing()``, as for an address source.
COVER_REQUIRED = ("name", "sends", "look")


def link_file(library, path: str, info: AlbumInfo) -> int:
    """The album in the library and the file linked to it (a file the library does not know is registered, read once). Returns the album id."""
    album_id = library.add_album(info)
    if library.get_file(path) is None:
        library.add_file(path, album_id)
    library.set_file_album(path, album_id)
    library.clear_review(path)
    return album_id
