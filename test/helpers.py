"""Test helpers importable by dotted path (used for the `fetcher:` config option)."""


def fake_fetch(url):
    """A plain `url -> bytes` function, as named by `fetch.fetcher`."""
    return f"<html>{url}</html>".encode()


# ------------------------------------------------------------------ fake web
import os  # noqa: E402

from bdnex.importer.bedetheque import sitemap  # noqa: E402

_TEST_ROOT = os.path.dirname(__file__)
_BDGEST = os.path.join(_TEST_ROOT, ".local/share/bdnex/bedetheque")
ALBUM_URL = "https://m.bedetheque.com/BD-Nains-Tome-1-Redwin-de-la-Forge-245127.html"
SERIES_URL = "https://m.bedetheque.com/serie-47467-BD-Nains.html"


def _read(path):
    with open(path, "rb") as fh:
        return fh.read()


def _a_cover() -> bytes:
    """A small real picture (a cover is checked to be one before it is kept)."""
    import pymupdf

    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 240, 360), False)
    pixmap.set_rect(pixmap.irect, (200, 120, 60))
    return pixmap.tobytes("png")


COVER_BYTES = _a_cover()


class FakeWeb:
    """Replaces the network: serves fixtures and counts requests."""

    def __init__(self):
        self.calls = []
        self.pages = {ALBUM_URL: _read(os.path.join(_TEST_ROOT, 'mobile_redwin.html')), SERIES_URL: _read(os.path.join(_BDGEST, 'series_html/serie-47467-BD-Nains.html')),
                      "https://www.bedetheque.com/media/Couvertures/Couv_245127.jpg": COVER_BYTES}
        ns = 'xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"'
        for n, url in enumerate(sitemap.sitemap_urls(60)):
            if n < 26:  # 26 non-empty files, then the site serves empty ones
                self.pages[url] = (f'<?xml version="1.0"?><urlset {ns}><url><loc>https://www.bedetheque.com/'
                                   f'BD-Dummy-{n}-{n + 1000000}.html</loc></url></urlset>').encode()
            else:
                self.pages[url] = f'<?xml version="1.0"?><urlset {ns}>\n</urlset>'.encode()
        from bdnex.importer.bedetheque import letters

        for letter in letters.LETTERS:  # the letter index: one page with series for `a`, small generated ones for the others
            self.pages[letters.letter_url(letter)] = (
                _read(os.path.join(_TEST_ROOT, "bandes_dessinees_a.html")) if letter == "a" else
                (f'<h1>Séries BD : {letter} <small>1 série</small></h1><ul class="bdt-liste"><li><a href="https://www.bedetheque.com/serie-'
                 f'{900 + ord(letter)}-BD-Serie-{letter}.html"><span class="bdt-liste-libelle"><b>Serie {letter}</b></span></a></li></ul></body></html>').encode())
        for name in os.listdir(os.path.join(_BDGEST, 'sitemaps')):  # real fixtures replace files 25 and 26
            self.pages["https://www.bedetheque.com/" + name] = _read(os.path.join(os.path.join(_BDGEST, 'sitemaps'), name))

    def __call__(self, url):
        self.calls.append(url)
        if url not in self.pages and url.startswith("https://www.bedetheque.com/BD-") and url.endswith("-245127.html"):
            return self.pages[ALBUM_URL]  # the one album page the fixtures have, under the address the sitemap lists
        return self.pages[url]




# ------------------------------------------------------- a non-Bédéthèque source
from rapidfuzz import fuzz  # noqa: E402

from bdnex.importer.source import Candidate  # noqa: E402
from bdnex.library.models import AlbumInfo, SeriesInfo  # noqa: E402

FAKE_CATALOG = [
    Candidate("100", "https://fake.example/albums/100", "tintin lotus bleu", 5),
    Candidate("101", "https://fake.example/albums/101", "tintin crabe pinces or", 9),
    Candidate("200", "https://fake.example/albums/200", "maus", None),
]


class FakeSource:
    """A complete MetadataSource that has nothing to do with Bédéthèque."""

    name = "fake"
    fetch_errors = (KeyError,)

    def __init__(self, library, options):
        self.library = library
        self.options = options
        self.prepared = 0
        self.fetched = []

    def is_ready(self):
        return self.prepared > 0

    def prepare(self, recache=False, progress=None):
        self.prepared += 1
        if progress:
            progress("  fake index loaded")

    def candidates(self, query, limit=5):
        scored = [(c, float(fuzz.ratio(query.lower(), c.name))) for c in FAKE_CATALOG]
        return sorted(scored, key=lambda x: x[1], reverse=True)[:limit]

    def album_info(self, url, recache=False):
        self.fetched.append(url)
        if url in self.options.get("unavailable", []):
            raise KeyError(url)
        if url.endswith("/200"):
            return AlbumInfo("fake", "200", "Maus", credits={"Writer": ["Spiegelman, Art"]}, language="en")
        number = {"100": 5, "101": 9}[url.rsplit("/", 1)[-1]]
        return AlbumInfo("fake", url.rsplit("/", 1)[-1], f"Tintin {number}",
                         series=SeriesInfo("fake", "tintin", "Tintin"), volume=number,
                         credits={"Writer": ["Hergé"]}, language="fr")

    def partial_info(self, candidate):
        return AlbumInfo("fake", candidate.source_id, candidate.name, extra={"partial": True})


def create_fake_source(library, settings):
    return FakeSource(library, settings.plugins.get("fake", {}))


def create_incomplete_source(library, settings):
    return object()


FETCHED = []


def recording_fetch(url):
    """A configured fetcher that would reach the network: tests assert it is never called."""
    FETCHED.append(url)
    return b"<html>should not be used</html>"


def rar4(members):
    """A RAR 4 archive of stored (not packed) files, byte by byte: a test needs no `rar` program to make a real one."""
    import struct
    import zlib

    def block(body):
        return struct.pack("<H", zlib.crc32(body) & 0xFFFF) + body

    out = b"Rar!\x1a\x07\x00" + block(struct.pack("<BHHHI", 0x73, 0, 13, 0, 0))
    for name, data in members:
        raw = name.encode()
        head = struct.pack("<BHH", 0x74, 0x8000, 32 + len(raw)) + struct.pack(
            "<IIBIIBBHI", len(data), len(data), 3, zlib.crc32(data), 0, 20, 0x30, len(raw), 0x20) + raw
        out += block(head) + data
    return out + b"\xc4\x3d\x7b\x00\x40\x07\x00"


def api_routes(app):
    """Every route of the application, those of the included routers too (newer FastAPI keeps them nested in ``app.routes``)."""
    def walk(routes):
        for route in routes:
            inner = getattr(route, "original_router", None)
            yield from walk(inner.routes) if inner is not None else [route]

    return list(walk(app.routes))
