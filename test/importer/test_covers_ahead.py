"""The covers of all the candidates are requested at once (the candidate list used to wait for them one after the other)."""

import threading
from types import SimpleNamespace

from bdnex.importer import candidates


def make_source(fetch, saved=()):
    library = SimpleNamespace(find_album=lambda source, source_id: None, get_album=lambda album_id: None)
    return SimpleNamespace(name="bedetheque", library=library, fetch_cover=fetch,
                           guess_cover_url=lambda candidate: f"https://x/Couv_{candidate.source_id}.jpg")


def matches(*ids):
    return [SimpleNamespace(candidate=SimpleNamespace(source_id=i, url=f"https://x/{i}.html")) for i in ids]


def test_the_requests_overlap_and_each_answer_is_found_by_its_address(monkeypatch, tmp_path):
    barrier = threading.Barrier(3, timeout=5)  # all three requests must be in flight together to pass

    def fetch(url):
        barrier.wait()
        return url.encode()

    monkeypatch.setattr(candidates, "saved_cover", lambda *args: None)
    ahead = candidates._covers_ahead(make_source(fetch), None, matches("1", "2", "3"))
    assert sorted(ahead) == ["1", "2", "3"]
    assert candidates._arrived(ahead["2"], "https://x/Couv_2.jpg") == b"https://x/Couv_2.jpg"
    assert candidates._arrived(ahead["3"], "https://x/Another.jpg") is None  # the album's own address is another one: request that


def test_a_request_that_failed_is_left_to_the_slow_path_and_one_request_is_not_overlapped(monkeypatch):
    def fetch(url):
        raise OSError("404")

    monkeypatch.setattr(candidates, "saved_cover", lambda *args: None)
    ahead = candidates._covers_ahead(make_source(fetch), None, matches("1", "2"))
    assert candidates._arrived(ahead["1"], "https://x/Couv_1.jpg") is None
    assert candidates._covers_ahead(make_source(fetch), None, matches("1")) == {}
    assert candidates._arrived(None, "https://x/Couv_1.jpg") is None


def test_a_saved_cover_is_not_requested(monkeypatch):
    monkeypatch.setattr(candidates, "saved_cover", lambda source, settings, source_id, album: b"x" if source_id == "1" else None)
    ahead = candidates._covers_ahead(make_source(lambda url: b"y"), None, matches("1", "2", "3"))
    assert sorted(ahead) == ["2", "3"]
