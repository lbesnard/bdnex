"""Covers are kept as files beside the library and linked from the album."""

import pytest
import os


from helpers import FakeWeb

from .test_cover_check import COVER_URL, FILE, art, cbz_with_cover, env_for, jpeg
from bdnex.importer import covers


def web_with_cover():
    web = FakeWeb()
    web.pages[COVER_URL] = jpeg(art(1))
    return web


def test_the_cover_is_saved_when_the_page_is_fetched(tmp_path):
    env = env_for(web_with_cover(), check=False, download=True)
    path = cbz_with_cover(tmp_path, FILE, 1)
    env.session.run([path])
    album = env.lib.get_album(env.lib.get_file(path)["album_id"])
    kept = env.session.settings.cover_path / album["cover_file"]
    assert album["cover_file"].startswith("bedetheque/") and kept.read_bytes() == jpeg(art(1))
    assert album["cover_url"] == COVER_URL  # the address it came from is still there


def test_a_missing_cover_is_downloaded_later_and_only_once(tmp_path):
    web = web_with_cover()
    env = env_for(web, check=False, download=False)
    path = cbz_with_cover(tmp_path, FILE, 1)
    env.session.run([path])
    assert env.lib.get_album(env.lib.get_file(path)["album_id"])["cover_file"] is None
    env.session.settings.cover.download, env.session.steps = True, frozenset(["fetch"])
    web.calls.clear()
    assert env.session.run([path]).results[0].outcome == "already" and COVER_URL in web.calls
    assert env.lib.get_album(env.lib.get_file(path)["album_id"])["cover_file"]
    web.calls.clear()
    env.session.run([path])
    assert COVER_URL not in web.calls  # the file is there: no second request


def test_a_cover_file_that_was_deleted_is_downloaded_again(tmp_path):
    web = web_with_cover()
    env = env_for(web, check=False, download=True)
    path = cbz_with_cover(tmp_path, FILE, 1)
    env.session.run([path])
    album = env.lib.get_album(env.lib.get_file(path)["album_id"])
    os.remove(env.session.settings.cover_path / album["cover_file"])
    env.session.steps = frozenset(["fetch"])
    web.calls.clear()
    env.session.run([path])
    assert COVER_URL in web.calls and (env.session.settings.cover_path / album["cover_file"]).exists()


def test_a_cover_file_survives_a_reset_and_is_reused(tmp_path):
    web = web_with_cover()
    env = env_for(web, check=False, download=True)
    path = cbz_with_cover(tmp_path, FILE, 1)
    env.session.run([path])
    env.lib.reset()
    web.calls.clear()
    env.session.run([path])
    assert COVER_URL not in web.calls
    assert env.lib.get_album(env.lib.get_file(path)["album_id"])["cover_file"]


def test_each_cover_has_a_folder_of_its_own(tmp_path):
    assert covers.save_cover(tmp_path, "bedetheque", "12", b"\x89PNG....") == "bedetheque/12/cover.png"
    assert covers.find_cover(tmp_path, "bedetheque", "12") == "bedetheque/12/cover.png"
    odd = covers.save_cover(tmp_path, "bedetheque", "../x", b"JPEG")
    assert odd.startswith("bedetheque/") and odd.count("/") == 2 and not odd.split("/")[1].startswith(".")
    assert covers.save_cover(tmp_path, "bedetheque", "..x", b"JPEG") != odd  # a changed name never collides with another
    assert covers.cover_folder("bedetheque", "7") != covers.cover_folder("other", "7")


def test_covers_saved_by_earlier_versions_move_into_their_folders(tmp_path):
    env = env_for(web_with_cover(), check=False, download=True)
    path = cbz_with_cover(tmp_path, FILE, 1)
    env.session.run([path])
    album = env.lib.get_album(env.lib.get_file(path)["album_id"])
    root = env.session.settings.cover_path
    new = root / album["cover_file"]
    old = root / "bedetheque" / f"{album['source_id']}.jpg"  # where the earlier layout kept it
    os.replace(new, old)
    env.lib.set_cover_file(album["id"], f"bedetheque/{album['source_id']}.jpg")
    messages = []
    env.session.progress = messages.append
    env.session.run([path])
    again = env.lib.get_album(album["id"])
    assert again["cover_file"] == f"bedetheque/{album['source_id']}/cover.jpg"
    assert (root / again["cover_file"]).read_bytes() == jpeg(art(1)) and not old.exists()
    assert any("folder per album" in m for m in messages)


def test_a_cover_is_downloaded_in_the_background_as_soon_as_the_album_is_complete(tmp_path):
    import threading

    env = env_for(web_with_cover(), check=True, download=True)
    seen = []
    original = env.source.fetch_cover
    env.source.fetch_cover = lambda url: seen.append(threading.current_thread().name) or original(url)
    path = cbz_with_cover(tmp_path, FILE, 1)
    env.session.run([path])
    row = env.lib.get_file(path)
    assert seen and all(name.startswith(("bdnex-cover", "bdnex-guess")) for name in seen)  # never the main thread: nothing waited for it
    assert row["cover_score"] is not None and env.lib.get_album(row["album_id"])["cover_file"]


def test_a_cover_that_cannot_be_downloaded_stops_nothing(tmp_path):
    env = env_for(FakeWeb(), check=True, download=True)  # no picture at COVER_URL
    env.source.fetch_cover = lambda url: (_ for _ in ()).throw(env.source.fetch_errors[0]("no cover"))
    path = cbz_with_cover(tmp_path, FILE, 1)
    result = env.session.run([path]).results[0]
    assert result.outcome == "tagged" and "cover not downloaded" in result.note
    assert env.lib.get_file(path)["cover_score"] is None  # the next `import --fetch` tries again


def test_fetch_gets_the_missing_covers_of_albums_already_complete_in_the_background(tmp_path):
    import threading

    web = web_with_cover()
    env = env_for(web, check=False, download=False)
    path = cbz_with_cover(tmp_path, FILE, 1)
    env.session.run([path])  # complete, but no cover kept and none compared
    assert env.lib.get_file(path)["cover_score"] is None
    env.session.settings.cover.download, env.session.steps = True, frozenset(["fetch"])
    env.session.cover_check = True
    seen, original = [], env.source.fetch_cover
    env.source.fetch_cover = lambda url: seen.append(threading.current_thread().name) or original(url)
    env.session.run([path])
    assert seen[0].startswith("bdnex-cover") and env.lib.get_file(path)["cover_score"] is not None


def test_the_plain_import_also_downloads_the_missing_covers_of_albums_already_done(tmp_path):
    web = web_with_cover()
    env = env_for(web, check=False, download=False)
    path = cbz_with_cover(tmp_path, FILE, 1)
    env.session.run([path])
    env.session.settings.cover.download = True  # both steps, as `import --database-only` runs them
    web.calls.clear()
    result = env.session.run([path]).results[0]
    assert result.outcome == "already" and COVER_URL in web.calls
    assert env.lib.get_album(env.lib.get_file(path)["album_id"])["cover_file"]


def test_stopping_gives_up_the_requests_not_yet_sent(tmp_path):
    from bdnex.importer.bedetheque.bedetheque import RequestsStopped

    env = env_for(web_with_cover(), check=True, download=True)
    env.source.stop_requests()
    try:
        env.source.fetch_cover(COVER_URL)
        raise AssertionError("the request was sent")
    except RequestsStopped:
        pass
    env.source.allow_requests()
    assert env.source.fetch_cover(COVER_URL)  # a new run sends requests again


# ---------------------------------------------------------------- the cover votes for the files nobody decided
def _vote_env(tmp_path, file_seed, album_seed, other_seed=None, **match):
    """A file whose best match is only medium; `--auto=all` leaves it undecided; the covers vote."""
    web = FakeWeb()
    web.pages[COVER_URL] = jpeg(art(album_seed))
    env = env_for(web, check=True, download=True)
    env.session.settings.match.strong_threshold = 100  # the match is never strong
    for key, value in match.items():
        setattr(env.session.settings.match, key, value)
    env.session.auto = "all"
    _other_covers(web)  # (the covers of the other candidates, which the vote now looks at whatever their title score: another picture each)
    return env, web, cbz_with_cover(tmp_path, "Nains Redwin.cbz", file_seed)  # a medium match, not a strong one


def test_a_cover_that_looks_like_the_files_decides_a_medium_match_nobody_applied(tmp_path):
    env, web, path = _vote_env(tmp_path, file_seed=1, album_seed=1)
    report = env.session.run([path])
    result = report.results[0]
    assert result.outcome == "tagged" and env.lib.get_file(path)["album_id"] is not None
    assert env.lib.last_import(path)["outcome"] == "tagged"


def test_a_cover_that_differs_leaves_the_file_skipped(tmp_path):
    env, web, path = _vote_env(tmp_path, file_seed=1, album_seed=2)
    web.pages["https://www.bedetheque.com/media/Couvertures/Couv_253769.jpg"] = jpeg(art(3))  # the other candidate the vote then tries: not the file's either
    report = env.session.run([path])
    assert report.results[0].outcome == "skipped" and env.lib.last_import(path)["outcome"] == "skipped"


def _unattended(env, tmp_path):
    """As the folder watch runs it (`--unattended`): no `--auto`, nobody to ask, what is skipped is put aside."""
    env.session.auto, env.session.prompter, env.session.park = None, None, True
    env.session.settings.collection_path = str(tmp_path / "collection")  # where the holding folder would be (the file is in no source: it is not moved)


def test_the_unattended_import_lets_the_cover_decide_a_match_it_is_not_sure_of(tmp_path):
    """The folder watch left such files with no album and never looked at a cover: only `--auto=all` did."""
    env, web, path = _vote_env(tmp_path, file_seed=1, album_seed=1)
    _unattended(env, tmp_path)
    result = env.session.run([path]).results[0]
    assert result.outcome == "tagged" and env.lib.get_file(path)["album_id"] is not None
    assert COVER_URL in web.calls


@pytest.mark.parametrize("auto_all", ["strong", "medium"])
def test_the_unattended_import_never_takes_an_unsure_match_on_its_title_alone(tmp_path, auto_all):
    env, web, path = _vote_env(tmp_path, file_seed=1, album_seed=2, auto_all=auto_all)  # `auto_all` is for `--auto=all`, not for the watch
    web.pages["https://www.bedetheque.com/media/Couvertures/Couv_253769.jpg"] = jpeg(art(3))
    _unattended(env, tmp_path)
    assert env.session.run([path]).results[0].outcome == "skipped" and not (env.lib.get_file(path) or {}).get("album_id")
    assert COVER_URL in web.calls  # the cover was looked at before giving up


def test_the_vote_can_be_turned_off(tmp_path):
    env, web, path = _vote_env(tmp_path, file_seed=1, album_seed=1, cover_vote=False)
    assert env.session.run([path]).results[0].outcome == "skipped"
    assert COVER_URL not in web.calls  # nothing was requested for it


def test_a_vote_needs_a_clear_winner_and_a_good_enough_cover(tmp_path):
    from types import SimpleNamespace

    env, web, path = _vote_env(tmp_path, file_seed=1, album_seed=1)
    env.session.run([path])  # the vote decided it; now ask the vote itself about two candidates with the same cover
    candidates = env.source.candidates("Nains Redwin", limit=2)
    matches = [SimpleNamespace(candidate=c, score=80.0) for c, _ in candidates]
    env.session.settings.match.cover_vote_import_min = 100
    covers_by_id = {m.candidate.source_id: jpeg(art(1)) for m in matches}
    env.session._candidate_cover = lambda candidate, fetched: covers_by_id[candidate.source_id]
    env.session._cover_urls = lambda pool: {}  # nothing to request: the covers are given
    if len(matches) > 1:
        assert env.session._vote(path, matches) is None  # two identical covers: no clear winner


def test_two_files_of_one_album_share_one_cover_download(tmp_path):
    from bdnex.importer.session_types import ImportResult

    web = web_with_cover()
    env = env_for(web, check=False, download=False)
    path = cbz_with_cover(tmp_path, FILE, 1)
    env.session.run([path])
    album_id = env.lib.get_file(path)["album_id"]
    assert env.lib.get_album(album_id)["cover_file"] is None
    env.session.settings.cover.download = True
    import threading

    asked, gate = [], threading.Event()
    real = env.source.fetch_cover
    env.source.fetch_cover = lambda url: (asked.append(url), gate.wait(5), real(url))[2]  # the download is in flight until `gate` opens
    first, second = ImportResult(path, "tagged", album_id=album_id), ImportResult(path + "2", "tagged", album_id=album_id)
    env.session._queue_cover(first)
    env.session._queue_cover(second)  # a spare version, or a duplicate of the file: the same picture
    assert len(env.session._cover_jobs) == 2 and env.session._cover_jobs[0][1] is env.session._cover_jobs[1][1]
    gate.set()
    env.session._cover_jobs[0][1].result()
    assert asked == [COVER_URL]  # one request, not two (each one waits its polite delay, and both wrote the same temporary file)
    env.session._drop_covers()


def test_saving_a_cover_from_several_threads_at_once_leaves_one_clean_file(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    pictures = [b"\x89PNG" + bytes([n]) * 300 for n in range(8)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        relative = list(pool.map(lambda data: covers.save_cover(tmp_path, "bedetheque", "55", data), pictures))
    assert set(relative) == {"bedetheque/55/cover.png"}
    folder = tmp_path / "bedetheque" / "55"
    assert [p.name for p in folder.iterdir()] == ["cover.png"]  # no temporary file left behind
    assert (folder / "cover.png").read_bytes() in pictures  # one of them, whole


def test_a_vote_where_a_competitor_has_no_cover_or_the_winner_is_another_volume_decides_nothing(tmp_path):
    from types import SimpleNamespace

    env, web, path = _vote_env(tmp_path, file_seed=1, album_seed=1)
    env.session.run([path])
    found = [c for c, _ in env.source.candidates("Nains Redwin", limit=2)]
    assert len(found) == 2, "the fixture must offer two candidates for this test to mean anything"
    first, second = found
    matches = [SimpleNamespace(candidate=first, score=80.0), SimpleNamespace(candidate=second, score=80.0)]
    env.session.settings.match.cover_vote_import_min = 1
    env.session._cover_urls = lambda pool: {}
    env.session._candidate_cover = lambda candidate, fetched: jpeg(art(1)) if candidate is first else None  # the other cover did not come
    assert env.session._vote(path, matches) is None  # one cover compared: it did not beat anything


# ---------------------------------------------------------------- the vote tries the next candidates when the first covers are not the file's
def _retry_env(tmp_path, album_of, scores=(90, 85, 80, 75, 72, 60, 40), **match):
    """A file with the cover of art(1); candidates ranked as ``scores`` say; ``album_of[i]`` is the art seed of candidate i's cover."""
    from types import SimpleNamespace

    env, web, path = _vote_env(tmp_path, file_seed=1, album_seed=1, cover_vote=False, **{"cover_vote_tries": 5, **match})  # (five unless a test says: the default is ten)
    env.session.settings.match.cover_vote = True
    matches = [SimpleNamespace(candidate=SimpleNamespace(source_id=str(i), volume=None, url=f"u{i}"), score=float(score)) for i, score in enumerate(scores)]
    asked = []

    def cover_of(candidate, fetched):
        asked.append(candidate.source_id)
        return jpeg(art(album_of[int(candidate.source_id)]))

    env.session._cover_urls = lambda pool: {}
    env.session._candidate_cover = cover_of
    return env, path, matches, asked


def test_the_vote_tries_the_next_candidates_when_the_first_three_covers_are_not_the_files(tmp_path):
    env, path, matches, asked = _retry_env(tmp_path, album_of=[2, 3, 4, 1, 5, 5, 5])  # the fourth is the right one
    winner = env.session._vote(path, matches)
    assert winner is not None and winner[0].source_id == "3"
    assert asked == ["0", "1", "2", "3", "4"]  # five tries, no more


def test_the_vote_does_not_try_more_when_the_first_three_covers_already_look_like_the_files(tmp_path):
    env, path, matches, asked = _retry_env(tmp_path, album_of=[1, 2, 3, 1, 1, 1, 1])
    winner = env.session._vote(path, matches)
    assert winner is not None and winner[0].source_id == "0"
    assert asked == ["0", "1", "2"]  # nothing to retry: no extra request


def test_a_vote_with_tries_set_to_three_never_looks_further(tmp_path):
    env, path, matches, asked = _retry_env(tmp_path, album_of=[2, 3, 4, 1, 1, 1, 1], cover_vote_tries=3)
    assert env.session._vote(path, matches) is None and asked == ["0", "1", "2"]


def test_the_vote_stops_after_the_tries_and_never_takes_a_candidate_far_below_a_medium_score(tmp_path):
    env, path, matches, asked = _retry_env(tmp_path, album_of=[2, 3, 4, 5, 5, 1, 1])  # the right cover is the sixth and the seventh
    assert env.session._vote(path, matches) is None
    assert asked == ["0", "1", "2", "3", "4"]  # five tries
    env, path, matches, asked = _retry_env(tmp_path, album_of=[2, 3, 4, 1, 1, 1, 1], scores=(90, 85, 80, 30, 20, 10, 5), cover_vote_tries=7)
    assert env.session._vote(path, matches) is None and asked == ["0", "1", "2"]  # 30 says too little about the album: below the floor of 35, whatever the medium threshold


def test_an_album_far_under_medium_is_compared_when_another_scores_above_it(tmp_path):
    """`Le Politique descend du singe`: 89 for another book of the same author, 46 for the right album, whose cover was never fetched (the pool was only the
    albums from `medium_threshold` up, and the retry only went 25 points under it: 55 with a threshold of 80)."""
    env, path, matches, asked = _retry_env(tmp_path, album_of=[2, 1], scores=(89, 46), medium_threshold=80.0, cover_vote_tries=3)
    winner = env.session._vote(path, matches)
    assert winner is not None and winner[0].source_id == "1" and asked == ["0", "1"]


def test_a_retried_cover_must_also_beat_the_others_clearly(tmp_path):
    env, path, matches, asked = _retry_env(tmp_path, album_of=[2, 3, 4, 1, 1, 5, 5])  # the fourth and the fifth look the same
    assert env.session._vote(path, matches) is None and asked == ["0", "1", "2", "3", "4"]


def _editions_env(tmp_path, monkeypatch, editions_of, scores, **match):
    """Candidate 0 has editions `a`, `b`, `c` whose covers score as ``scores`` say; no main cover is the file's; what the vote downloads is recorded."""
    from bdnex.importer import session_vote
    from bdnex.library.editions import Ranked

    env, path, matches, asked = _retry_env(tmp_path, album_of=[2, 3, 4, 5, 5, 5, 5], **{"cover_vote_tries": 3, **match})
    env.session.settings.cover.download = True
    downloaded = []
    monkeypatch.setattr(session_vote.editions, "editions_of", editions_of)
    monkeypatch.setattr(session_vote.editions, "download_covers",
                        lambda settings, source, album, options, limit=None, stop=None: downloaded.append((album["source_id"], options[0]["id"])) or 1)
    monkeypatch.setattr(session_vote.editions, "rank", lambda settings, album, options, local, pages=None: [Ranked(options[0], scores[options[0]["id"]], None)])
    return env, path, matches, downloaded


def test_the_vote_weighs_every_edition_of_an_album_before_it_goes_on_to_another(tmp_path, monkeypatch):
    first = "0"
    env, path, matches, downloaded = _editions_env(
        tmp_path, monkeypatch, lambda lib, album: [{"id": "a"}, {"id": "b"}, {"id": "c"}] if album["source_id"] == first else [], {"a": 3.0, "b": 2.0, "c": 82.0})
    winner = env.session._vote(path, matches)
    assert winner is not None and winner[0].source_id == first  # a reprint's cover (the third edition) is the file's: the first album wins
    assert downloaded == [(first, "a"), (first, "b"), (first, "c")]  # one edition at a time, in the site's order; the albums with one edition cost nothing more


def test_the_editions_stop_at_the_first_cover_that_is_the_files(tmp_path, monkeypatch):
    first = "0"
    env, path, matches, downloaded = _editions_env(
        tmp_path, monkeypatch, lambda lib, album: [{"id": "a"}, {"id": "b"}, {"id": "c"}] if album["source_id"] == first else [], {"a": 3.0, "b": 70.0, "c": 82.0})
    assert env.session._vote(path, matches)[0].source_id == first
    assert downloaded == [(first, "a"), (first, "b")]  # 40 or more is obviously the right album: the third is never requested


def test_the_other_albums_editions_are_not_fetched_once_one_cover_is_the_files(tmp_path, monkeypatch):
    every = lambda lib, album: [{"id": "a"}, {"id": "b"}]  # noqa: E731
    env, path, matches, downloaded = _editions_env(tmp_path, monkeypatch, every, {"a": 3.0, "b": 75.0})
    assert env.session._vote(path, matches)[0].source_id == "0"
    assert {album for album, _ in downloaded} == {"0"}  # candidates 1 and 2 were not looked at further


def test_an_album_whose_page_is_not_stored_has_it_read_to_learn_its_editions(tmp_path, monkeypatch):
    """The album list holds only addresses: the editions of a candidate whose page was never read were invisible to the vote."""
    state = {"read": []}

    def editions_of(lib, album):
        return [{"id": "a"}, {"id": "b"}] if album["url"] in state["read"] else []

    env, path, matches, downloaded = _editions_env(tmp_path, monkeypatch, editions_of, {"a": 3.0, "b": 80.0}, cover_vote_tries=1)

    def prefetch(urls, *a, **k):
        for url in urls:
            state["read"].append(url)
            yield url, None

    monkeypatch.setattr(env.session.source, "prefetch", prefetch)
    winner = env.session._vote(path, matches)
    assert state["read"] == ["u0"] and winner is not None and winner[0].source_id == "0"  # its page was read, then its editions weighed
    assert downloaded == [("0", "a"), ("0", "b")]


def test_the_editions_are_not_weighed_when_covers_are_not_downloaded(tmp_path, monkeypatch):
    from bdnex.importer import session_vote

    env, path, matches, asked = _retry_env(tmp_path, album_of=[2, 3, 4, 5, 5, 5, 5], cover_vote_tries=3)
    env.session.settings.cover.download = False
    monkeypatch.setattr(session_vote.editions, "editions_of", lambda lib, album: (_ for _ in ()).throw(AssertionError("looked at the editions")))
    assert env.session._vote(path, matches) is None


def _other_covers(web):
    """Every cover address the page does not set is another picture (the vote may look at five candidates)."""
    class Pages(dict):
        def __missing__(self, url):
            if "/media/Couvertures/" in url:
                return jpeg(art(9))
            raise KeyError(url)

    web.pages = Pages(web.pages)


def _scored(env, score, monkeypatch):
    """The matcher's answer with every score set to ``score`` (the medium threshold is 70, the vote looks down to 45)."""
    from dataclasses import replace

    from bdnex.importer import pipeline
    from bdnex.importer.matching import find_matches

    real = find_matches
    env.session.settings.match.medium_threshold = 70.0  # the fixtures of this file pin their own: here it is the default
    monkeypatch.setattr(pipeline, "find_matches", lambda source, path, *a, **k: [replace(m, score=score, ceiling=score, doubt=None) for m in real(source, path, *a, **k)])


def test_a_best_guess_a_little_under_medium_is_decided_by_its_cover_too(tmp_path, monkeypatch):
    env, web, path = _vote_env(tmp_path, file_seed=1, album_seed=1)
    _other_covers(web)
    _scored(env, 50.0, monkeypatch)  # "no match: under 70", but within the 25 points the vote looks at
    result = env.session.run([path]).results[0]
    assert result.outcome == "tagged" and env.lib.get_file(path)["album_id"] is not None
    assert COVER_URL in web.calls


def test_a_best_guess_far_under_medium_costs_no_request(tmp_path, monkeypatch):
    env, web, path = _vote_env(tmp_path, file_seed=1, album_seed=1)
    _scored(env, 30.0, monkeypatch)
    assert env.session.run([path]).results[0].outcome == "skipped" and COVER_URL not in web.calls


def test_the_report_of_a_file_the_vote_could_not_decide_says_the_covers_were_compared(tmp_path, monkeypatch):
    env, web, path = _vote_env(tmp_path, file_seed=1, album_seed=2)
    _other_covers(web)
    _scored(env, 50.0, monkeypatch)
    result = env.session.run([path]).results[0]
    assert result.outcome == "skipped" and "cover vote:" in result.note and "none clearly the file's" in result.note


def test_a_cover_in_the_middle_of_the_real_range_wins_when_the_others_are_far_behind(tmp_path):
    from types import SimpleNamespace

    env, web, path = _vote_env(tmp_path, file_seed=1, album_seed=1)
    env.session.run([path])
    found = [c for c, _ in env.source.candidates("Nains Redwin", limit=2)]
    assert len(found) == 2
    matches = [SimpleNamespace(candidate=c, score=80.0) for c in found]
    assert env.session.settings.match.cover_vote_import_min == 40  # the default: right covers score 52 at the median, 18% reach 60
    env.session._cover_urls = lambda pool: {}
    scores = iter([48.0, 0.0])  # what the real covers score: 52 at the median, 0 for another book
    import bdnex.importer.session_vote as vote

    original = vote.covers.sift_similarity
    vote.covers.sift_similarity = lambda a, b: next(scores)
    try:
        env.session._candidate_cover = lambda candidate, fetched: jpeg(art(1))
        winner = env.session._vote(path, matches)
    finally:
        vote.covers.sift_similarity = original
    assert winner is not None and winner[0] is found[0] and winner[2] == 48.0


def test_a_best_guess_a_little_under_medium_with_another_cover_stays_skipped(tmp_path, monkeypatch):
    env, web, path = _vote_env(tmp_path, file_seed=1, album_seed=2)  # not the file's picture
    _other_covers(web)
    _scored(env, 50.0, monkeypatch)
    assert env.session.run([path]).results[0].outcome == "skipped"


def test_a_best_guess_whose_cover_is_weakly_alike_is_linked_and_flagged_for_review(tmp_path, monkeypatch):
    import bdnex.importer.session_vote as vote

    env, web, path = _vote_env(tmp_path, file_seed=1, album_seed=1)
    _other_covers(web)
    _scored(env, 50.0, monkeypatch)
    env.session.settings.cover.match_percentage = 3
    scores = iter([20.0, 0.0, 0.0, 0.0, 0.0, 0.0])  # the first candidate's cover: alike a little (under 40), the others: not at all
    monkeypatch.setattr(vote.covers, "sift_similarity", lambda a, b: next(scores))
    monkeypatch.setattr(env.session, "_check_cover", lambda result: None)  # the check of the page that follows is another comparison: this test is about the vote
    result = env.session.run([path]).results[0]
    row = env.lib.get_file(path)
    assert row["album_id"] is not None and row["review"] and "weakly alike (20%)" in row["review"]
    assert "weakly alike" in (result.note or "")


def test_a_best_guess_whose_cover_is_not_alike_at_all_stays_a_proposal_nothing_is_linked(tmp_path, monkeypatch):
    import bdnex.importer.session_vote as vote

    env, web, path = _vote_env(tmp_path, file_seed=1, album_seed=1)
    _other_covers(web)
    _scored(env, 50.0, monkeypatch)
    env.session.settings.cover.match_percentage = 3
    monkeypatch.setattr(vote.covers, "sift_similarity", lambda a, b: 1.0)
    assert env.session.run([path]).results[0].outcome == "skipped" and (env.lib.get_file(path) or {}).get("album_id") is None


def test_a_better_cover_than_the_best_guess_s_stops_it_being_linked(tmp_path, monkeypatch):
    import bdnex.importer.session_vote as vote

    env, web, path = _vote_env(tmp_path, file_seed=1, album_seed=1)
    _other_covers(web)
    _scored(env, 50.0, monkeypatch)
    env.session.settings.cover.match_percentage = 3
    scores = iter([10.0, 38.0, 0.0, 0.0, 0.0, 0.0])  # another candidate's cover is much more alike (but not enough to win): the first is not the one to link
    monkeypatch.setattr(vote.covers, "sift_similarity", lambda a, b: next(scores))
    assert env.session.run([path]).results[0].outcome == "skipped"


def test_a_file_waiting_for_the_vote_says_so_instead_of_looking_skipped_for_good(tmp_path, monkeypatch):
    env, web, path = _vote_env(tmp_path, file_seed=1, album_seed=1)
    _scored(env, 50.0, monkeypatch)
    monkeypatch.setattr(env.session, "_cover_votes", lambda report: None)  # the line seen during step 1, before the vote runs
    note = env.session.run([path]).results[0].note
    assert "cover vote at the end of the run" in note
    _scored(env, 30.0, monkeypatch)  # far under medium: never queued, so the line must not promise a vote
    assert "cover vote" not in (env.session.run([path]).results[0].note or "")


def test_the_vote_is_announced_as_a_phase_with_its_progress(tmp_path, monkeypatch):
    env, web, path = _vote_env(tmp_path, file_seed=1, album_seed=2)
    _other_covers(web)
    _scored(env, 50.0, monkeypatch)
    phases = []
    env.session.phase = lambda step, title: phases.append((step, title))
    env.session.run([path])
    assert [step for step, _ in phases if step == "vote"] == ["vote"] and "1 undecided" in phases[-1][1]


def _matches_of(env, path, monkeypatch):
    from bdnex.importer import pipeline

    _scored(env, 50.0, monkeypatch)
    return pipeline.find_matches(env.session.source, path)


def test_a_cover_that_did_not_come_lets_nobody_win_but_keeps_the_best_guess_as_a_weak_link(tmp_path, monkeypatch):
    env, web, path = _vote_env(tmp_path, file_seed=1, album_seed=1)
    matches = _matches_of(env, path, monkeypatch)
    # the first candidate's cover is a clear match, but another candidate's cover did not come: it could be the right one
    monkeypatch.setattr(env.session, "_compare_covers", lambda p, local, pool: ([(70.0, pool[0])], 1))
    assert env.session._vote(path, matches) is None
    assert env.session._vote_weak is not None and env.session._vote_weak[2] == 70.0
    assert "did not come" in env.session._vote_said


def test_one_failing_extra_cover_does_not_erase_what_the_first_covers_said(tmp_path, monkeypatch):
    env, web, path = _vote_env(tmp_path, file_seed=1, album_seed=1)
    matches = _matches_of(env, path, monkeypatch)
    env.session.settings.cover.match_percentage = 3
    calls = []

    def compare(p, local, pool):
        calls.append(len(pool))
        return ([(20.0, pool[0])], 0) if len(calls) == 1 else None  # the first round compared, the extra round got nothing

    monkeypatch.setattr(env.session, "_compare_covers", compare)
    monkeypatch.setattr(env.session.settings.match, "medium_threshold", 0.0)
    env.session._vote(path, matches)
    assert len(calls) <= 2 and env.session._vote_weak is not None  # the 20 % of the title's best guess survives as a weak link


def test_the_best_cover_of_another_tome_does_not_stop_the_title_s_best_guess_from_being_linked_to_look_at(tmp_path, monkeypatch):
    env, web, path = _vote_env(tmp_path, file_seed=1, album_seed=1)
    matches = _matches_of(env, path, monkeypatch)
    import bdnex.importer.matching as matching
    from dataclasses import replace

    monkeypatch.setattr(matching, "volumes_for", lambda p: [3])
    first = replace(matches[0], candidate=replace(matches[0].candidate, volume=3))
    other = replace(first, candidate=replace(first.candidate, volume=4, source_id="999999"))
    matches = [first, other]
    env.session.settings.cover.match_percentage = 3
    monkeypatch.setattr(env.session, "_compare_covers", lambda p, local, pool: ([(45.0, other), (30.0, first)], 0))
    assert env.session._vote(path, matches) is None
    assert env.session._vote_weak is not None and env.session._vote_weak[0] is first.candidate


def test_the_covers_of_the_next_files_are_requested_while_the_current_one_is_compared(tmp_path, monkeypatch):
    env, web, path = _vote_env(tmp_path, file_seed=1, album_seed=1)
    matches = _matches_of(env, path, monkeypatch)
    from concurrent.futures import ThreadPoolExecutor

    env.session._vote_executor = ThreadPoolExecutor(max_workers=2)
    try:
        env.session._prefetch_covers([(path, matches), (path, matches)], 1)
        assert env.session._vote_prefetch, "the second file's covers were not requested ahead"
    finally:
        env.session._vote_executor.shutdown(wait=True)
        env.session._vote_executor = None


def test_candidates_of_another_volume_do_not_take_the_places_of_the_vote(tmp_path, monkeypatch):
    from dataclasses import replace

    import bdnex.importer.matching as matching

    env, web, path = _vote_env(tmp_path, file_seed=1, album_seed=1)
    base = _matches_of(env, path, monkeypatch)[0]
    monkeypatch.setattr(matching, "volumes_for", lambda p: [5])
    wrong = [replace(base, candidate=replace(base.candidate, volume=v, source_id=str(900 + v))) for v in (1, 2, 3, 4)]
    right = replace(base, candidate=replace(base.candidate, volume=5, source_id="905"))
    one_shot = replace(base, candidate=replace(base.candidate, volume=None, source_id="906"))
    pool = env.session._pool_of(wrong + [right, one_shot], [5])
    assert [m.candidate.source_id for m in pool] == ["905", "906"]  # the four other tomes are out; a candidate with no volume stays
    assert len(env.session._pool_of(wrong + [right], [])) == 3  # a file that names no volume: as before


def test_the_vote_names_the_file_on_the_line_of_its_match(tmp_path):
    """Nothing above a vote's lines says which file they are about, so the match line does (the normal flow has the file's own line above it)."""
    env, web, path = _vote_env(tmp_path, file_seed=1, album_seed=1)
    lines = []
    env.session.progress, env.session.verbosity = lines.append, 1
    env.session.run([path])
    match = [line for line in lines if line.lstrip().startswith("match:") and "cover vote" in line]
    assert match and "Nains Redwin.cbz → BD-Nains-Tome-1" in match[0]
    assert any(f"cover vote: Nains Redwin.cbz: an edition of" in line or "cover vote [" in line for line in lines)



def test_a_candidate_whose_title_has_the_files_number_stays_in_the_vote_pool(tmp_path, monkeypatch):
    """`La Légende des 20 siècles`: the file's 20 was taken for a volume, so tome 1 (the right album) was dropped from the vote and its cover never fetched."""
    from dataclasses import replace

    import bdnex.importer.matching as matching

    env, web, path = _vote_env(tmp_path, file_seed=1, album_seed=1)
    base = _matches_of(env, path, monkeypatch)[0]
    monkeypatch.setattr(matching, "volumes_for", lambda p: [20])
    tome_one = replace(base, candidate=replace(base.candidate, volume=1, source_id="901"), title_number=True)  # the 20 is a word of its title
    other_tome = replace(base, candidate=replace(base.candidate, volume=11, source_id="911"))  # a plain tome 11
    pool = env.session._pool_of([tome_one, other_tome], [20])
    assert [m.candidate.source_id for m in pool] == ["901"]  # kept; the tome that is only another volume is still out


def test_the_vote_goes_down_the_list_three_at_a_time_up_to_ten_and_stops_when_a_cover_is_the_files(tmp_path):
    scores = (90, 88, 86, 84, 82, 80, 78, 76, 74, 72)
    env, path, matches, asked = _retry_env(tmp_path, album_of=[2, 3, 4, 5, 5, 5, 5, 5, 1, 5], scores=scores, cover_vote_tries=10)  # the right cover is the ninth
    winner = env.session._vote(path, matches)
    assert winner is not None and winner[0].source_id == "8"
    assert asked == [str(i) for i in range(9)]  # three waves of three: the tenth is not asked, the right one was found in the third
    env, path, matches, asked = _retry_env(tmp_path, album_of=[2, 3, 4, 1, 5, 5, 5, 5, 5, 5], scores=scores, cover_vote_tries=10)  # the fourth
    assert env.session._vote(path, matches)[0].source_id == "3" and asked == [str(i) for i in range(6)]  # two waves, then it stops


def test_the_vote_asks_the_matcher_for_a_longer_list_and_only_adds_to_the_one_it_has(tmp_path, monkeypatch):
    """The matcher keeps five; the right album of a title many albums share is often sixth or seventh on the title alone."""
    import bdnex.importer.matching as matching
    from dataclasses import replace

    env, web, path = _vote_env(tmp_path, file_seed=1, album_seed=1)
    base = _matches_of(env, path, monkeypatch)[0]
    mine = [base]
    extra = [replace(base, candidate=replace(base.candidate, source_id=str(700 + n)), score=60.0 - n) for n in range(6)]
    asked = []
    monkeypatch.setattr(matching, "find_matches", lambda source, p, limit=5: asked.append(limit) or [base, *extra][:limit])
    got = env.session._deeper(path, mine)
    assert asked == [env.session.settings.match.cover_vote_tries]  # as many as the vote may compare
    assert got[0] is base and [m.candidate.source_id for m in got[1:]] == [m.candidate.source_id for m in extra][:len(got) - 1]  # appended, none twice
    env.session.settings.match.cover_vote_tries = 1
    assert env.session._deeper(path, mine) == mine  # nothing to add for one try


def test_a_partial_record_is_read_through_its_address_and_a_full_one_as_it_is(tmp_path, monkeypatch):
    """A partial record (made from the album list) has no editions: the page, once read and stored, has. Only its address is passed on then."""
    env, path, matches, asked = _retry_env(tmp_path, album_of=[2, 3, 4, 5, 5, 5, 5])
    candidate = matches[0].candidate
    monkeypatch.setattr(env.session.library, "find_album", lambda source, source_id: 7)
    monkeypatch.setattr(env.session.library, "get_album", lambda album_id: {"source_id": "x", "url": "https://x/partial", "extra": {"partial": True}})
    assert env.session._album_record(candidate) == {"source": env.session.source.name, "source_id": candidate.source_id, "url": candidate.url, "cover_url": None}
    full = {"source_id": "x", "url": "https://x/full", "extra": {"editions": [{"id": "a"}, {"id": "b"}]}}
    monkeypatch.setattr(env.session.library, "get_album", lambda album_id: full)
    assert env.session._album_record(candidate) is full


def test_the_albums_not_looked_at_further_still_count_in_the_vote_and_the_page_reader_is_closed(tmp_path, monkeypatch):
    """After a match the other albums keep their main-cover score (the winner must lead them), and the pages not asked for are not waited for."""
    from bdnex.importer import covers

    closed = []

    def prefetch(urls, *a, **k):
        try:
            for url in urls:
                yield url, None
        finally:
            closed.append(True)

    env, path, matches, downloaded = _editions_env(
        tmp_path, monkeypatch, lambda lib, album: [{"id": "a"}, {"id": "b"}] if album["source_id"] == "0" else [], {"a": 3.0, "b": 75.0})
    monkeypatch.setattr(env.session.source, "prefetch", prefetch)
    local = covers.front_cover(path, "cbz")
    pool = env.session._pool_of(matches, [])
    scored, missing = env.session._compare_covers(path, local, pool)
    assert [m.candidate.source_id for _, m in scored] == ["0", "1", "2"] and scored[0][0] == 75.0  # all three, the first with its edition's score
    assert closed == [True]


# ---------------------------------------------------------------- the vote and the editions
REPRINT_URL = "https://www.bedetheque.com/media/Couvertures/Couv_999999.jpg"
TWO_EDITIONS = [{"id": "245127", "label": "Tome 1", "badge": "EO", "cover_url": COVER_URL},
                {"id": "999999", "label": "Tome 1 b2017", "cover_url": REPRINT_URL}]


def _with_two_editions(monkeypatch):
    from bdnex.library import editions

    real = editions.editions_of
    monkeypatch.setattr(editions, "editions_of", lambda library, album: TWO_EDITIONS if album else real(library, album))


def test_a_file_decided_by_the_vote_with_the_reprints_cover_is_that_edition(tmp_path, monkeypatch):
    _with_two_editions(monkeypatch)
    env, web, path = _vote_env(tmp_path, file_seed=2, album_seed=1)  # the file's cover is not the original's
    web.pages[REPRINT_URL] = jpeg(art(2))  # ... it is the reprint's
    _unattended(env, tmp_path)
    result = env.session.run([path]).results[0]
    row = env.lib.get_file(path)
    assert row["album_id"] is not None
    assert row["edition"] == "999999" and row["cover_score"] is not None


def test_a_file_decided_by_the_vote_on_an_album_already_complete_is_compared_too(tmp_path, monkeypatch):
    """The vote reads an album's page to learn its editions: the album is complete when the file is linked, and the cover was then never compared
    (no score, no edition) because only an album still to be fetched was queued for it."""
    from helpers import ALBUM_URL

    from bdnex.importer.bedetheque.bedetheque import Bedetheque

    _with_two_editions(monkeypatch)
    env, web, path = _vote_env(tmp_path, file_seed=2, album_seed=1)
    web.pages[REPRINT_URL] = jpeg(art(2))
    _unattended(env, tmp_path)
    env.lib.add_album(Bedetheque.album_info(env.source, ALBUM_URL))  # (the page was read and stored: the album is complete)
    result = env.session.run([path]).results[0]
    row = env.lib.get_file(path)
    assert row["album_id"] is not None
    assert row["edition"] == "999999" and row["cover_score"] is not None


def test_a_strong_match_on_an_album_already_complete_is_compared_too(tmp_path, monkeypatch):
    from helpers import ALBUM_URL

    from bdnex.importer.bedetheque.bedetheque import Bedetheque

    _with_two_editions(monkeypatch)
    web = FakeWeb()
    web.pages[COVER_URL] = jpeg(art(1))
    web.pages[REPRINT_URL] = jpeg(art(2))
    env = env_for(web, check=True, download=True)
    env.lib.add_album(Bedetheque.album_info(env.source, ALBUM_URL))
    path = cbz_with_cover(tmp_path, "Nains Redwin.cbz", 2)
    result = env.session.run([path]).results[0]
    row = env.lib.get_file(path)
    assert result.outcome == "tagged" and row["cover_score"] is not None and row["edition"] == "999999"
