"""`Series 05 v2`: volume 2, or another scan of volume 5? Both are kept, and the name alone never decides (the album's own name, or the covers, do)."""
import pytest

from bdnex.importer import folders
from bdnex.importer.bedetheque import Bedetheque
from bdnex.importer.confirm import assess
from bdnex.importer.matching import find_matches, other_volume, volumes_for
from bdnex.importer.source import Candidate
from bdnex.library import Library


@pytest.fixture
def source():
    with Library(":memory:") as library:
        source = Bedetheque(library)
        names = [("signal", n) for n in range(1, 13)] + [("agent 23", n) for n in range(1, 24)]
        source._index = [Candidate(str(i), f"https://www.bedetheque.com/BD-{name.title().replace(' ', '-')}-Tome-{n}-{i}.html", f"{name} {n}", n)
                         for i, (name, n) in enumerate(names, 1)]
        yield source


@pytest.mark.parametrize("name, other", [
    ("Signal 05 v2", 5), ("Agent 23 v02", 23), ("Signal v2", None), ("Signal 05 (v2)", None), ("Signal T05 v2", None), ("Signal v2 T05", None),
    ("Signal 2 v2", None), ("Signal v2 05", None), ("Signal 2015 v2", None), ("Signal 05 Vol 2", None)])
def test_only_a_bare_v_after_a_number_has_two_readings(name, other):
    assert other_volume(f"/x/{name}.cbz") == other
    assert (len(volumes_for(f"/x/{name}.cbz")) == 2) == (other is not None)


def test_both_volumes_are_kept_and_neither_is_taken_by_its_name(source):
    matches = find_matches(source, "/x/Signal 05 v2.cbz")
    assert {m.candidate.volume for m in matches[:2]} == {2, 5} and all(m.score >= 70 for m in matches[:2])
    assert matches[0].doubt


def test_a_lone_reading_is_doubted_too(source):
    source._index = [c for c in source._index if c.name == "signal 2"]
    first, = find_matches(source, "/x/Signal 05 v2.cbz")
    assert "another version of volume 5" in first.doubt


def test_a_number_of_the_title_leaves_one_reading(source):
    first, second = find_matches(source, "/x/Agent 23 v02.cbz")[:2]
    assert (first.candidate.name, first.doubt) == ("agent 23 2", "") and first.score >= 90 > second.score


@pytest.mark.parametrize("names, kind, volumes", [
    (["Signal 01 v2", "Signal 02 v2", "Signal 03 v2"], folders.SERIES, [1, 2, 3]),
    (["Signal 01", "Signal 02", "Signal 05 v2"], folders.SERIES, [1, 2, 5]),
    (["Agent 23 v01", "Agent 23 v02"], folders.SERIES, [1, 2]),
])
def test_the_files_of_a_folder_say_which_number_is_the_volume(source, names, kind, volumes):
    paths = [f"/x/Folder/{name}.cbz" for name in names]
    assert folders.classify(paths) == kind and folders.volumes_of(paths) == volumes
    found = folders.propose_series(source, paths, {path: find_matches(source, path) for path in paths})
    assert [found.mapping[path].volume for path in paths] == volumes


def test_two_scans_of_one_volume_are_not_volumes_1_and_2(source):
    paths = ["/x/Folder/Signal 05 v1.cbz", "/x/Folder/Signal 05 v2.cbz"]
    assert folders.propose_series(source, paths, {path: find_matches(source, path) for path in paths}) is None


def test_a_linked_album_is_weighed_with_both_readings():
    def against(name, series, volume):
        return assess(f"/x/{name}.cbz", {"series": series, "title": "", "volume": volume}).strong

    assert not against("Signal 05 v2", "Signal", 5) and not against("Signal 05 v2", "Signal", 2) and against("Signal 05 v2", "Signal", 3)
    assert against("Agent 23 v02", "Agent 23", 23) and not against("Agent 23 v02", "Agent 23", 2)


@pytest.mark.parametrize("like, volume", [(1, 1), (2, 2), (None, None)])
def test_the_cover_says_which_reading_is_right_and_nothing_is_linked_without_it(tmp_path, like, volume):
    from helpers import FakeWeb
    from importer.test_cover_check import art, cbz_with_cover, env_for, jpeg

    web = FakeWeb()
    env = env_for(web, check=True, download=True)
    env.source._index = [Candidate(str(n), f"https://www.bedetheque.com/BD-Signal-Tome-{n}-{n}.html", f"signal {n}", n) for n in (1, 2, 3)]
    albums = {str(n): jpeg(art(n if like else n + 10)) for n in (1, 2, 3)}  # every volume has its own cover
    env.source.guess_cover_url = lambda candidate: f"https://covers.test/{candidate.source_id}.jpg"
    env.source.fetch_cover = lambda url: albums[url.rsplit("/", 1)[-1][:-4]]
    path = cbz_with_cover(tmp_path, "Signal 02 v1.cbz", like or 1)
    matches = find_matches(env.source, path)
    assert matches[0].doubt
    found = env.session._vote(path, matches)
    assert (found and found[0].volume) == volume


@pytest.mark.parametrize("name, volume", [("Signal 02 v1.cbz", 2), ("Signal T01.cbz", 1)])
def test_every_edition_of_both_volumes_is_compared_before_one_is_chosen(tmp_path, monkeypatch, name, volume):
    """The file is a reprint of volume 2; the covers of a series look alike, so volume 1 is 45% alike, which is enough when the name says one volume."""
    from helpers import FakeWeb
    from importer.test_cover_check import art, cbz_with_cover, env_for, jpeg

    from bdnex.importer import session_vote
    from bdnex.library.editions import Ranked

    env = env_for(FakeWeb(), check=True, download=True)
    env.source._index = [Candidate(str(n), f"https://www.bedetheque.com/BD-Signal-Tome-{n}-{n}.html", f"signal {n}", n) for n in (1, 2)]
    pictures = {n: jpeg(art(n + 10)) for n in (1, 2)}
    env.source.guess_cover_url = lambda candidate: f"https://covers.test/{candidate.source_id}"
    env.source.fetch_cover = lambda url: pictures[int(url[-1])]
    monkeypatch.setattr(session_vote.covers, "sift_similarity", lambda local, online: 45.0 if online == pictures[1] else 10.0)
    monkeypatch.setattr(env.session, "_editions_unknown", lambda candidate: False)
    monkeypatch.setattr(session_vote.editions, "editions_of", lambda library, album: [{"id": album["source_id"] + n} for n in "ab"])
    monkeypatch.setattr(session_vote.editions, "download_covers", lambda *args, **more: 1)
    monkeypatch.setattr(session_vote.editions, "rank", lambda settings, album, options, *more: [Ranked(options[0], {"2b": 85.0}.get(options[0]["id"], 5.0), None)])
    path = cbz_with_cover(tmp_path, name, 1)
    found = env.session._vote(path, find_matches(env.source, path))
    assert found[0].volume == volume
