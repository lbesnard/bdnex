"""``bdnex.offline.OfflineSearch``: the supported offline entry point for programs that use bdnex as a library."""

import pytest

from bdnex import offline
from bdnex.config import load_config
from bdnex.importer import registry
from bdnex.importer.source import Candidate
from bdnex.library import Library

BASE = "https://www.bedetheque.com/"
CATALOGUE = [Candidate("1", BASE + "BD-Yoko-Tsuno-Le-Trio-de-l-etrange-1.html", "yoko tsuno trio etrange", 1),
             Candidate("2", BASE + "BD-Yoko-Tsuno-La-Frontiere-de-la-vie-2.html", "yoko tsuno frontiere vie", 2),
             Candidate("4", BASE + "BD-Batman-Dark-Victory-4.html", "batman dark victory", 1)]


class FakeSource:
    name = "stub"
    use_embedded = False

    def __init__(self, ready=True):
        self.ready, self.asked = ready, []

    def is_ready(self):
        return self.ready

    def catalogue(self):
        return CATALOGUE

    def candidates(self, text, limit=5):
        self.asked.append(text)
        words = text.lower().split()
        return [(c, 90.0 if all(w in c.name for w in words) else 40.0) for c in CATALOGUE][:limit]


@pytest.fixture
def settings(tmp_path):
    loaded = load_config().settings
    loaded = loaded.model_copy(update={"library": str(tmp_path / "lib.sqlite")})
    Library.for_settings(loaded).close()  # an empty library file
    return loaded


def test_a_file_is_identified_with_the_importers_matcher_and_the_list_is_searched_offline(settings, monkeypatch):
    source = FakeSource()
    seen = {}
    monkeypatch.setattr(registry, "create_source", lambda name, library, given: seen.update(given=given, readonly=library.readonly) or source)
    with offline.OfflineSearch(settings) as index:
        matches = index.identify("/inbox/Batman Dark Victory.cbz", limit=3)
        assert matches[0].candidate.source_id == "4" and 0 <= matches[0].score <= 100
        found = index.search("batman victory")
        assert [c.source_id for c, _ in found] == ["4"]
    assert seen["readonly"] is True  # nothing is written, not even a migration
    assert seen["given"].fetch.fetcher == "bdnex.importer.registry:offline_fetch"  # the source cannot reach the network


def test_without_a_library_or_an_album_list_it_says_so_instead_of_failing_later(settings, monkeypatch, tmp_path):
    with pytest.raises(offline.NotReady):
        with offline.OfflineSearch(settings.model_copy(update={"library": str(tmp_path / "none.sqlite")})):
            pass
    monkeypatch.setattr(registry, "create_source", lambda name, library, given: FakeSource(ready=False))
    with pytest.raises(offline.NotReady):
        with offline.OfflineSearch(settings):
            pass
