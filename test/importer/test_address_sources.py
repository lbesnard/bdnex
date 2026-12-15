"""The second plugin contract: sources you give the address of a page to (`importer/source.py:AddressSource`)."""

import logging
from importlib.metadata import EntryPoint

import pytest

from bdnex.config import build_settings
from bdnex.importer import registry
from bdnex.importer.source import ADDRESS_REQUIRED, AddressSource, Proposal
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
    assert set(sources) == {"comicvine", "bdtheque"}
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
    assert set(sources) == {"comicvine", "bdtheque", "site"}
    assert all(name in caplog.text for name in ("broken", "half", "gone"))


def test_a_plugin_can_not_replace_a_built_in_source(settings, monkeypatch):
    installed(monkeypatch, bdtheque=f"{__name__}:Site")
    assert type(registry.address_sources(settings)["bdtheque"]).__module__ == "bdnex.importer.bdtheque"
