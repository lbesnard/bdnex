"""The second plugin contract: sources you give the address of a page to (`importer/source.py:AddressSource`)."""

import logging
from importlib.metadata import EntryPoint

import pytest

from bdnex.config import build_settings
from bdnex.importer import registry
from bdnex.importer.source import ADDRESS_REQUIRED, AddressSource, Proposal, SourceError
from bdnex.library.models import AlbumInfo


class Site:
    name = "site"

    def __init__(self, settings):
        self.settings = settings

    def claims(self, text):
        return text.startswith("https://site.test/")

    def canonical(self, text):
        return text.rstrip("/")

    def propose(self, text, paths):
        return Proposal("A title", {})

    def album(self, target, path):
        return AlbumInfo("site", "1", "A title")


def broken(settings):
    raise RuntimeError("no key")


def half(settings):
    return object()


@pytest.fixture
def settings():
    return build_settings({"config_version": 2})[0]


def installed(monkeypatch, **plugins):
    found = [EntryPoint(name=name, value=value, group=registry.ADDRESS_ENTRY_POINT_GROUP) for name, value in plugins.items()]
    monkeypatch.setattr(registry, "entry_points", lambda group: [e for e in found if e.group == group])


def test_the_two_built_in_sources_follow_the_contract(settings, monkeypatch):
    installed(monkeypatch)
    sources = registry.address_sources(settings)
    assert set(sources) == {"comicvine", "bnf", "gcd", "bdtheque"}
    for source in sources.values():
        assert isinstance(source, AddressSource) and all(hasattr(source, member) for member in ADDRESS_REQUIRED)


def test_an_address_goes_to_the_source_that_claims_it_and_any_other_text_to_none(settings, monkeypatch):
    installed(monkeypatch, site=f"{__name__}:Site")
    assert registry.address_source_for(settings, "https://site.test/a").name == "site"
    assert registry.address_source_for(settings, "https://www.bdtheque.com/series/1/x").name == "bdtheque"
    assert registry.address_source_for(settings, "https://comicvine.gamespot.com/x/4000-12/").name == "comicvine"
    for other in ("245127", "https://www.bedetheque.com/BD-Nains-Tome-1-245127.html", "nains"):
        assert registry.address_source_for(settings, other) is None, other


def test_a_plugin_that_does_not_load_or_is_incomplete_is_left_out_with_a_warning(settings, monkeypatch, caplog):
    installed(monkeypatch, broken=f"{__name__}:broken", half=f"{__name__}:half", gone="no.such.module:factory", site=f"{__name__}:Site")
    with caplog.at_level(logging.WARNING, logger="bdnex.importer.registry"):
        sources = registry.address_sources(settings)
    assert set(sources) == {"comicvine", "bnf", "gcd", "bdtheque", "site"}
    assert all(name in caplog.text for name in ("broken", "half", "gone"))


def test_a_plugin_can_not_replace_a_built_in_source(settings, monkeypatch):
    installed(monkeypatch, bdtheque=f"{__name__}:Site")
    assert type(registry.address_sources(settings)["bdtheque"]).__module__ == "bdnex.importer.bdtheque"


# ---------------------------------------------------------------------------------------------------- the plugins folder
SITE = """
from bdnex.importer.source import Proposal
class Site:
    name = {name!r}
    def claims(self, text): return False
    canonical = propose = album = claims
def create_addresses(settings): return Site()
"""


@pytest.fixture
def folder(monkeypatch):
    installed(monkeypatch)
    registry.plugins_folder().mkdir(parents=True)
    return registry.plugins_folder()


def test_the_plugins_folder_is_beside_the_configuration_file(monkeypatch, tmp_path):
    monkeypatch.setenv("BDNEX_CONFIG", str(tmp_path / "config" / "bdnex.yaml"))
    assert registry.plugins_folder() == tmp_path / "config" / "plugins"


def test_a_file_of_the_folder_is_a_source_and_is_read_again_once_changed(settings, folder):
    import os

    (folder / "one.py").write_text(SITE.format(name="one"))
    (folder / "_helper.py").write_text("raise RuntimeError('not a plugin')")
    (folder / "notes.txt").write_text("not a program")
    (folder / "matching.py").write_text("def create_source(library, settings): return None")  # a matching source only: nothing to say
    sources, problems = registry.load_address_sources(settings)
    assert set(sources) == {"comicvine", "bnf", "gcd", "bdtheque", "one"} and problems == []
    first = type(sources["one"])
    assert type(registry.address_sources(settings)["one"]) is first  # run once
    (folder / "one.py").write_text(SITE.format(name="other"))
    os.utime(folder / "one.py", ns=(1, 1))
    assert "other" in registry.address_sources(settings) and "one" not in registry.address_sources(settings)


@pytest.mark.parametrize("name", ["comicvine", "bedetheque", "manual"])
def test_a_plugin_can_not_take_the_name_of_another_source(settings, folder, name):
    (folder / "mine.py").write_text(SITE.format(name=name))
    sources, problems = registry.load_address_sources(settings)
    assert set(sources) == {"comicvine", "bnf", "gcd", "bdtheque"} and type(sources["comicvine"]).__module__ == "bdnex.importer.comicvine"
    assert len(problems) == 1 and "is taken by another source" in problems[0]


def test_a_matching_source_can_be_a_file_of_the_folder_and_a_path_is_never_taken(settings, folder):
    (folder / "mine.py").write_text("""
class Mine:
    name, fetch_errors = "mine", ()
    def is_ready(self): return True
    prepare = candidates = album_info = partial_info = is_ready
def create_source(library, settings): return Mine()
""")
    (folder / "bad.py").write_text("import nothing_like_this")
    (folder / "none.py").write_text("")
    assert registry.create_source("mine", None, settings).name == "mine"
    for name, said in (("bad", "nothing_like_this"), ("none", "has no `create_source"), (f"{folder / 'mine.py'}:create_source", "can not load")):
        with pytest.raises(registry.UnknownSource, match=said):
            registry.create_source(name, None, settings)


def test_comic_vine_answers_a_search_with_series_it_knows_the_address_of(settings, monkeypatch):
    from bdnex.importer import comicvine

    monkeypatch.setattr(comicvine, "search_volumes", lambda settings, text: [
        comicvine.VolumeHit(18040, "Fell", 2005, "Image", 9, "https://comicvine.gamespot.com/fell/4050-18040/"),
        comicvine.VolumeHit(5, "Fell", None, None, 0, "https://comicvine.gamespot.com/volume/4050-5/")])
    source = registry.address_sources(settings)["comicvine"]
    hits = source.search("fell")
    assert [(h.label, h.detail, h.series) for h in hits] == [("Fell", "2005 · Image · 9 issues", True), ("Fell", "0 issues", True)]
    assert all(source.claims(h.address) for h in hits)
