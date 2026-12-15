"""What the browser tests of the page share: the demo library (``tools/demo_library.py``: four series with covers, one-shots,
a file to review, an import folder) and a page open on it."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from bdnex.api.app import create_app
from bdnex.config import load_config
from browser import browse  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]
DESKTOP, PHONE = {"width": 1300, "height": 900}, {"width": 390, "height": 800}


@pytest.fixture
def demo(tmp_path, monkeypatch):
    """The settings of a fresh demo library."""
    folder = tmp_path / "demo"
    subprocess.run([sys.executable, str(ROOT / "tools" / "demo_library.py"), str(folder)], check=True, capture_output=True,
                   env={**os.environ, "PYTHONPATH": str(ROOT)})
    monkeypatch.setenv("BDNEX_CONFIG", str(folder / "bdnex.yaml"))
    return load_config().settings


@pytest.fixture
def show(browse, demo):  # noqa: F811
    """``show("#/library", phone=False)``: the page of the demo library, changes allowed, drawn."""

    def open_(where="", phone=False, **app):
        page = browse(create_app(demo, **{"allow_changes": True, **app}), **(PHONE if phone else DESKTOP))
        page.open(page.url + "/" + where)
        page.wait("document.readyState === 'complete' && document.querySelector('#nav a')")
        return page

    return open_


@pytest.fixture
def twins(demo):
    """The demo library with a second file for Nains T01 (a copy, so identical) and a third for T03 (another size): two groups."""
    import shutil

    from bdnex.library import Library

    with Library.for_settings(demo) as lib:
        for volume, extra in ((1, b""), (3, b"more")):
            first = next(f for f in lib.query(["series:nains", f"volume:{volume}"], files=True))
            copy = Path(first["path"]).with_name(f"Nains - T{volume:02d} (copy).cbz")
            shutil.copy(first["path"], copy)
            if extra:
                with open(copy, "ab") as out:
                    out.write(extra)
            lib.add_file(str(copy), first["id"])
    return demo


@pytest.fixture
def listed(demo):
    """The demo library with the album list downloaded (the test fixtures of the site: Nains, Les Tuniques Bleues...), so the album search finds things."""
    from helpers import FakeWeb

    from bdnex.api import link_api
    from bdnex.importer.bedetheque import Bedetheque
    from bdnex.library import Library

    link_api._index.update(key=None, list=None)
    with Library.for_settings(demo) as lib:
        Bedetheque(lib, fetch=FakeWeb(), sleep=lambda s: None).update_sitemaps()
        lib.series_index_replace("bedetheque", [("2", "Nains", "nains", "https://www.bedetheque.com/serie-2-BD-Nains.html", "fr", "N")])
    return demo


@pytest.fixture
def mixed(demo):
    """The demo library plus a folder `Mixed` that holds a Nains and a Tuniques Bleues volume: one folder, two series."""
    import shutil

    from bdnex.library import Library

    with Library.for_settings(demo) as lib:
        for series in ("nains", "tuniques"):
            first = next(f for f in lib.query([f"series:{series}", "volume:1"], files=True))
            copy = Path(demo.collection_path) / "Mixed" / f"{series} 1.cbz"
            copy.parent.mkdir(exist_ok=True)
            shutil.copy(first["path"], copy)
            lib.add_file(str(copy), first["id"])
    return demo


@pytest.fixture
def bare(demo):
    """The demo library with no file in it (the albums are kept): what a person sees right after the install."""
    from bdnex.library import Library

    with Library.for_settings(demo) as lib:
        lib.conn.execute("DELETE FROM files")
        lib.conn.commit()
    return demo


@pytest.fixture
def crowded(demo):
    """The demo library plus a folder `Many` of 90 folders of one book each (past 80 the tree shows them in groups by first letter)."""
    import shutil

    from bdnex.library import Library

    with Library.for_settings(demo) as lib:
        first = next(f for f in lib.query(["series:nains", "volume:1"], files=True))
        with lib.change():
            for i in range(90):
                copy = Path(demo.collection_path) / "Many" / f"{chr(65 + i % 9)}dir{i:02d}" / "book.cbz"
                copy.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(first["path"], copy)
                lib.add_file(str(copy), first["id"])
    return demo
