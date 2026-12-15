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
