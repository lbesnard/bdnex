"""The first run, for real: an empty library, the buttons of the window pressed one after the other. `init`, the import that links the files and the one
that reads the album pages all run as tasks of the server; only the site is faked."""

import os
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from browser import browse  # noqa: E402,F401
from helpers import ALBUM_URL, FakeWeb  # noqa: E402

from bdnex.api.app import create_app  # noqa: E402
from bdnex.config import load_config  # noqa: E402
from bdnex.library import Library  # noqa: E402

DIALOG = "document.querySelector('dialog.firstrun[open]')"


@pytest.fixture
def fresh(tmp_path, monkeypatch):
    """The settings of a person who has just installed bdnex: a comics folder and nothing else. The folder does not exist yet."""
    conf = tmp_path / "bdnex.yaml"
    conf.write_text(f"config_version: 2\ncollection_path: {tmp_path / 'comics'}\nlibrary: {tmp_path / 'lib.sqlite'}\nfetch:\n  delay: [0, 0]\n"
                    "api:\n  check_updates: false\n")
    monkeypatch.setenv("BDNEX_CONFIG", str(conf))
    web = FakeWeb()
    import bdnex.importer.bedetheque as plugin
    from bdnex import net
    from bdnex.importer.bedetheque import Bedetheque

    def no_network(url, *args, **kwargs):
        raise OSError(f"a test does not go to the network: {url}")

    monkeypatch.setattr(net, "get", no_network)
    monkeypatch.setattr(net, "download", no_network)
    monkeypatch.setattr(plugin, "http_fetch", web)
    monkeypatch.setattr(plugin, "build_fetcher", lambda settings: web)
    original = Bedetheque.album_info
    monkeypatch.setattr(Bedetheque, "album_info", lambda self, url, recache=False: original(self, ALBUM_URL, recache))
    monkeypatch.setattr("bdnex.importer.bedetheque.bedetheque.uniform", lambda a, b: 0)
    settings = load_config().settings
    with Library.for_settings(settings):  # (`bdnex serve --allow-changes` makes the empty library)
        pass
    return settings


def heading(page, text, seconds=120):
    page.wait(f"{DIALOG} && {DIALOG}.querySelector('h3') && {DIALOG}.querySelector('h3').textContent === {text!r}", seconds)


def test_a_new_library_is_set_up_with_the_buttons_of_the_first_run(browse, fresh, make_cbz):  # noqa: F811
    page = browse(create_app(fresh, allow_changes=True))
    page.open(page.url + "/#/overview")
    page.wait("document.readyState === 'complete' && document.querySelector('#view .panel.setup button.primary')")
    page.run("if (!document.querySelector('dialog.firstrun')) firstRun();")

    heading(page, "1 · Your comics folder")
    page.wait(f"{DIALOG}.querySelector('.folder-state') && {DIALOG}.querySelector('.folder-state').textContent.includes('does not exist')")
    assert page.run(f"return {DIALOG}.querySelector('.ask-actions .primary').textContent;") == "Check again"

    comics = Path(fresh.collection_path)
    comics.mkdir()
    page.click("dialog.firstrun .ask-actions .primary")
    page.wait(f"{DIALOG}.querySelector('.folder-state') && {DIALOG}.querySelector('.folder-state').textContent.includes('no CBZ, CBR or PDF')")

    path = comics / "Nains - T01 - Redwin de la forge.cbz"
    os.rename(make_cbz("Nains - T01 - Redwin de la forge.cbz"), path)
    before = path.read_bytes()
    page.click("dialog.firstrun .ask-actions .primary")
    page.wait(f"{DIALOG}.querySelector('.folder-state') && {DIALOG}.querySelector('.folder-state').textContent === '1 comic file found.'")
    page.click("dialog.firstrun .ask-actions .primary")  # Continue

    heading(page, "2 · The album list")
    page.click("dialog.firstrun .ask-actions .primary")
    heading(page, "3 · Link your comics")  # it goes on by itself when the task is done
    with Library.for_settings(fresh, readonly=True) as lib:
        assert int(lib.get_meta("sitemap_albums") or 0) > 0

    page.click("dialog.firstrun .ask-actions .primary")
    heading(page, "4 · Read the album pages")
    with Library.for_settings(fresh, readonly=True) as lib:
        linked = lib.get_file(str(path))
        assert linked and linked["album_id"] is not None

    page.click("dialog.firstrun .ask-actions .primary")
    page.wait(f"{DIALOG}.querySelector('.ask-actions a[href=\"#/library\"]')", 120)
    with Library.for_settings(fresh, readonly=True) as lib:
        stats = lib.stats()
        assert stats["files"] == 1 and stats["albums"] == 1
        assert not lib.query(["partial:true"])  # the page of the album was read
    assert path.read_bytes() == before and sorted(os.listdir(comics)) == [path.name]  # database only: no comic file is touched
    assert page.errors == []
