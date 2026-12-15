"""A generated library for the integration tests: albums in a database, with real CBZ, CBR and PDF files in a messy folder.

Nothing here is from anyone's library. Files are tiny but valid: a CBZ is a zip of pictures, a CBR a RAR 4 archive built byte by byte
(``helpers.rar4``), a PDF has real pages (PyMuPDF). The albums have a series, a volume, a year and people, like an imported library.
"""

import os
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import yaml

SERIES = {"Les Nains du Nord": 6, "Achille et Fils": 5, "Le Petit Peuple": 4}
ONE_SHOTS = ["La Grande Traversée", "Un hiver à Paris"]
FORMATS = ("cbz", "cbr", "pdf")


@dataclass
class World:
    root: Path
    config: Path
    files: dict[str, str] = field(default_factory=dict)  # path -> format

    @property
    def comics(self) -> Path:
        return self.root / "comics"

    @property
    def library(self) -> Path:
        return self.root / "lib.sqlite"

    @property
    def env(self) -> dict[str, str]:
        """The environment of a ``bdnex`` run: its own home and config, and no way out to the network (a dead proxy)."""
        home = self.root / "home"
        home.mkdir(exist_ok=True)
        return {**os.environ, "HOME": str(home), "BDNEX_CONFIG": str(self.config), "NO_COLOR": "1", "COLUMNS": "200",
                "HTTP_PROXY": "http://127.0.0.1:9", "HTTPS_PROXY": "http://127.0.0.1:9", "http_proxy": "http://127.0.0.1:9",
                "https_proxy": "http://127.0.0.1:9", "NO_PROXY": "", "no_proxy": ""}


def _pages(count: int, seed: int) -> list[bytes]:
    from conftest import make_image_bytes

    return [make_image_bytes(color=(20 * ((seed + i) % 12), 60 + 10 * i, 120), size=(40, 60)) for i in range(count)]


def make_file(path: Path, fmt: str, seed: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pages = _pages(3, seed)
    if fmt == "cbz":
        with zipfile.ZipFile(path, "w") as zf:
            for i, data in enumerate(pages):
                zf.writestr(zipfile.ZipInfo(f"{i + 1:03d}.png", date_time=(2020, 1, 1, 0, 0, 0)), data)
    elif fmt == "cbr":
        from helpers import rar4

        path.write_bytes(rar4([(f"{i + 1:03d}.png", data) for i, data in enumerate(pages)]))
    else:
        import pymupdf

        doc = pymupdf.open()
        for data in pages:
            page = doc.new_page(width=200, height=300)
            page.insert_image(page.rect, stream=data)
        doc.save(str(path))
        doc.close()


def build(root: Path) -> World:
    from bdnex.config import build_settings
    from bdnex.library import AlbumInfo, Library, SeriesInfo

    root.mkdir(parents=True, exist_ok=True)
    config = root / "bdnex.yaml"
    user = {"config_version": 2, "collection_path": str(root / "comics"), "library": str(root / "lib.sqlite"),
            "api": {"username": "bdnex"}}
    config.write_text(yaml.safe_dump(user))
    world = World(root, config)
    settings = build_settings(user)[0]
    n = 0
    with Library.for_settings(settings) as lib:
        for name, count in SERIES.items():
            series = SeriesInfo("bedetheque", name.lower().replace(" ", "-"), name)
            for volume in range(1, count + 1):
                album = lib.add_album(AlbumInfo("bedetheque", f"{n:04d}", f"{name.split()[0]} tome {volume}", series=series, volume=volume,
                                                year=1990 + volume, language="fr", credits={"Writer": ["Jarry, Nicolas"], "Penciller": ["Dupont, Anne"]},
                                                genres=["Humour"], publisher="Dargaud"))
                fmt = FORMATS[n % 3]
                # not where the templates would put it: `move` has work to do
                path = root / "comics" / "_to sort" / f"{name} - {volume:02d} (scan {n}).{fmt}"
                make_file(path, fmt, n)
                lib.add_file(str(path), album)
                world.files[str(path)] = fmt
                n += 1
        for title in ONE_SHOTS:
            album = lib.add_album(AlbumInfo("bedetheque", f"{n:04d}", title, year=2010 + n, language="fr", credits={"Writer": ["Martin, Paul"]}))
            fmt = FORMATS[n % 3]
            path = root / "comics" / "_to sort" / f"{title}.{fmt}"
            make_file(path, fmt, n)
            lib.add_file(str(path), album)
            world.files[str(path)] = fmt
            n += 1
    return world
