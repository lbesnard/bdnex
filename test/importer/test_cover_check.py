"""``cover.check``: compare a file's cover with its album's, keep the score, ask when they differ."""

import sys
import zipfile

import pytest

pytest.importorskip("cv2")

from bdnex.importer.session import ALREADY, PARTIAL, SKIPPED, TAGGED
from helpers import ALBUM_URL, FakeWeb

from .test_covers import art, jpeg
from .test_session import FILE, Bedetheque, Env, make_settings

COVER_URL = "https://www.bedetheque.com/media/Couvertures/Couv_245127.jpg"


class Prompter:
    def __init__(self, answer="keep"):
        self.answer, self.asked = answer, []

    def choose_match(self, path, matches):
        return matches[0].candidate if matches else None

    def cover_mismatch(self, path, album, score, threshold):
        self.asked.append((album, score, threshold))
        return self.answer


def cbz_with_cover(tmp_path, name, seed):
    path = tmp_path / name
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("page-1.jpg", jpeg(art(seed)))
        archive.writestr("page-2.jpg", jpeg(art(99)))
    return str(path)


def env_for(web, prompter=None, check=True, download=False, **kw):
    # the threshold is pinned: these tests are about the mechanism, with covers that score 5-30
    env = Env(web, make_settings(cover={"check": check, "download": download, "match_percentage": 40}), prompter, **kw)
    env.source.update_sitemaps()
    env.source.album_info = lambda url, recache=False: Bedetheque.album_info(env.source, ALBUM_URL, recache)
    return env


def web_with_cover(seed):
    web = FakeWeb()
    web.pages[COVER_URL] = jpeg(art(seed))
    return web


def test_a_cover_that_matches_is_scored_and_causes_no_question(tmp_path):
    web = web_with_cover(1)
    env = env_for(web, Prompter())
    result = env.session.run([cbz_with_cover(tmp_path, FILE, 1)]).results[0]
    assert result.outcome == TAGGED and result.note == "" and env.session.prompter.asked == []
    assert env.lib.get_file(str(tmp_path / FILE))["cover_score"] > 40 and COVER_URL in web.calls


def test_another_cover_asks_and_unlinking_forgets_the_match(tmp_path):
    env = env_for(web_with_cover(1), Prompter("unlink"))
    path = cbz_with_cover(tmp_path, FILE, 2)
    result = env.session.run([path]).results[0]
    (album, score, threshold), = env.session.prompter.asked
    assert threshold == 40 and score < 40 and "Nains" in album
    assert result.outcome == SKIPPED and "unlinked" in result.note
    row = env.lib.get_file(path)
    assert row["album_id"] is None and row["cover_score"] == score
    assert env.lib.last_import(path)["outcome"] == "skipped"


def test_keeping_a_doubtful_match_flags_it_and_keeps_the_score(tmp_path):
    env = env_for(web_with_cover(1), Prompter("keep"))
    path = cbz_with_cover(tmp_path, FILE, 2)
    result = env.session.run([path]).results[0]
    assert result.outcome == TAGGED and "the cover differs" in result.note
    assert env.lib.get_file(path)["album_id"] is not None and env.lib.get_file(path)["cover_score"] < 40
    assert [r["path"] for r in env.lib.query(["cover:..40"], files=True)] == [path]
    assert env.lib.get_file(path)["review"] is None  # you looked at it and kept it: nothing to review


def test_an_unattended_run_flags_the_doubtful_match_for_review(tmp_path):
    env = env_for(web_with_cover(1), None)
    path = cbz_with_cover(tmp_path, FILE, 2)
    result = env.session.run([path]).results[0]
    assert "`bdnex review`" in result.note
    assert "cover differs" in env.lib.get_file(path)["review"]
    assert [r["path"] for r in env.lib.query(["review:true"], files=True)] == [path]
    env.lib.set_file_album(path, None)
    assert env.lib.get_file(path)["review"] is None  # unlinked: no longer a match to question


def test_unattended_runs_keep_the_match_and_say_so(tmp_path):
    env = env_for(web_with_cover(1), None)
    result = env.session.run([cbz_with_cover(tmp_path, FILE, 2)]).results[0]
    assert result.outcome == TAGGED and "the cover differs" in result.note


def test_nothing_is_requested_or_computed_when_the_check_is_off(tmp_path):
    web = web_with_cover(1)
    env = env_for(web, Prompter(), check=False)
    env.session.run([cbz_with_cover(tmp_path, FILE, 2)])
    assert COVER_URL not in web.calls and env.lib.get_file(str(tmp_path / FILE))["cover_score"] is None


def test_the_flag_turns_it_on_for_one_run(tmp_path):
    web = web_with_cover(1)
    env = env_for(web, Prompter(), check=False, cover_check=True)
    env.session.run([cbz_with_cover(tmp_path, FILE, 1)])
    assert COVER_URL in web.calls


def test_a_cover_that_is_not_an_image_is_noted_not_fatal(tmp_path):
    web = FakeWeb()
    web.pages[COVER_URL] = b"<html><body><img src='x'></body></html>"  # what a browser-based fetcher hands back
    env = env_for(web, Prompter())
    result = env.session.run([cbz_with_cover(tmp_path, FILE, 1)]).results[0]
    assert result.outcome == TAGGED and "cover not downloaded" in result.note and "not an image" in result.note


def test_without_opencv_the_import_goes_on_and_says_why(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "cv2", None)
    env = env_for(web_with_cover(1), Prompter())
    messages = []
    env.session.progress = messages.append
    result = env.session.run([cbz_with_cover(tmp_path, FILE, 1)]).results[0]
    assert result.outcome == TAGGED and any("opencv-python-headless" in m for m in messages)


def test_albums_imported_before_get_their_cover_compared_once(tmp_path):
    web = web_with_cover(1)
    env = env_for(web, Prompter(), check=False)
    path = cbz_with_cover(tmp_path, FILE, 1)
    assert env.session.run([path]).results[0].outcome == TAGGED
    assert env.lib.get_file(path)["cover_score"] is None
    env.session.cover_check, env.session.steps = True, frozenset(["fetch"])
    web.calls.clear()
    result = env.session.run([path]).results[0]
    assert result.outcome == ALREADY and env.lib.get_file(path)["cover_score"] > 40 and COVER_URL in web.calls
    web.calls.clear()
    assert env.session.run([path]).results[0].outcome == ALREADY and COVER_URL not in web.calls  # not again


def test_a_preview_checks_nothing(tmp_path):
    web = web_with_cover(1)
    env = env_for(web, Prompter(), pretend=True)
    env.session.run([cbz_with_cover(tmp_path, FILE, 2)])
    assert COVER_URL not in web.calls


def test_the_shipped_threshold_is_3_because_a_right_match_scores_about_50():
    from bdnex.config import load_config

    assert load_config().settings.cover.match_percentage == 3


def test_an_album_you_pinned_is_not_flagged_for_review_when_its_cover_differs(tmp_path):
    # `--album` (the review screen's `o`, `i`, `a`, the web page's link dialog): your choice, the score is kept and nothing is flagged
    web = web_with_cover(1)
    env = env_for(web, None)
    env.session.pinned = env.source.candidate_for(ALBUM_URL)
    path = cbz_with_cover(tmp_path, FILE, 7)  # another picture: the cover differs
    env.session.run([path])
    got = env.lib.get_file(path)
    assert got["album_id"] is not None and got["cover_score"] is not None and got["cover_score"] < 40
    assert got["review"] is None


def test_the_same_low_cover_without_a_pinned_album_is_flagged(tmp_path):
    env = env_for(web_with_cover(1), None)
    path = cbz_with_cover(tmp_path, FILE, 7)
    env.session.run([path])
    assert env.lib.get_file(path)["review"]


# ------------------------------------------------------------------------------------------------------------------ another edition
REPRINT_URL = "https://www.bedetheque.com/media/Couvertures/Couv_999999.jpg"
EDITIONS = [{"id": "245127", "label": "Tome 1", "badge": "EO", "cover_url": COVER_URL},
            {"id": "999999", "label": "Tome 1 a2016", "cover_url": REPRINT_URL}]


def with_editions(monkeypatch, editions_list=EDITIONS):
    from bdnex.library import editions

    real = editions.editions_of
    monkeypatch.setattr(editions, "editions_of", lambda library, album: editions_list if album else real(library, album))


def test_a_file_with_a_reprints_cover_is_that_edition_and_nothing_is_asked(tmp_path, monkeypatch):
    with_editions(monkeypatch)
    web = web_with_cover(1)
    web.pages[REPRINT_URL] = jpeg(art(2))
    env = env_for(web, Prompter(), download=True)
    path = cbz_with_cover(tmp_path, FILE, 2)
    result = env.session.run([path]).results[0]
    row = env.lib.get_file(path)
    assert env.session.prompter.asked == [] and result.outcome == TAGGED
    assert row["edition"] == "999999" and row["cover_score"] > 40 and row["review"] is None
    assert "a2016" in result.note and "the cover differs" not in result.note


def cover_arrives_late(monkeypatch):
    """The download of a cover is a thread: finished before the matching ends, it is weighed at once and a difference is only flagged
    (nothing is asked in the middle of the matching); finished later, it is weighed at the end and asked about. Which one happens depends on
    the speed of the machine, so a test of either pins it: here the end of the run is the one that weighs."""
    from bdnex.importer.session import ImportSession

    real = ImportSession._take_covers
    monkeypatch.setattr(ImportSession, "_take_covers", lambda self, final=False, tick=lambda r: None: real(self, final, tick) if final else None)


def test_a_cover_that_is_no_edition_still_asks_as_before(tmp_path, monkeypatch):
    with_editions(monkeypatch)
    cover_arrives_late(monkeypatch)
    web = web_with_cover(1)
    web.pages[REPRINT_URL] = jpeg(art(3))
    env = env_for(web, Prompter("keep"), download=True)
    path = cbz_with_cover(tmp_path, FILE, 2)
    result = env.session.run([path]).results[0]
    assert len(env.session.prompter.asked) == 1 and env.lib.get_file(path)["edition"] is None and "the cover differs" in result.note


def test_a_cover_weighed_before_the_end_is_flagged_and_nothing_is_asked(tmp_path, monkeypatch):
    from bdnex.importer.session import ImportSession

    with_editions(monkeypatch)
    real = ImportSession._take_covers

    def at_once(self, final=False, tick=lambda r: None):  # the download is already done whenever it is looked at
        for _, future in self._cover_jobs:
            future.result()
        real(self, final, tick)

    monkeypatch.setattr(ImportSession, "_take_covers", at_once)
    web = web_with_cover(1)
    web.pages[REPRINT_URL] = jpeg(art(3))
    env = env_for(web, Prompter("keep"), download=True)
    path = cbz_with_cover(tmp_path, FILE, 2)
    result = env.session.run([path]).results[0]
    assert env.session.prompter.asked == [] and env.lib.get_file(path)["review"] and "the cover differs" in result.note


def test_the_original_cover_matching_never_looks_at_the_other_editions(tmp_path, monkeypatch):
    with_editions(monkeypatch)
    web = web_with_cover(1)
    web.pages[REPRINT_URL] = jpeg(art(1))
    env = env_for(web, Prompter(), download=True)
    path = cbz_with_cover(tmp_path, FILE, 1)
    env.session.run([path])
    assert REPRINT_URL not in web.calls and env.lib.get_file(path)["edition"] is None


def test_a_preview_does_not_choose_an_edition(tmp_path, monkeypatch):
    with_editions(monkeypatch)
    web = web_with_cover(1)
    web.pages[REPRINT_URL] = jpeg(art(2))
    env = env_for(web, Prompter("keep"), download=True, pretend=True)
    env.session.run([cbz_with_cover(tmp_path, FILE, 2)])
    assert REPRINT_URL not in web.calls


def test_a_reprints_cover_that_passes_the_check_is_still_chosen_when_another_edition_is_far_more_alike(tmp_path, monkeypatch):
    """Cover check at its real default (3 %): the file's cover is a little alike the original's (it passes), but a reprint's is the file's own. The
    edition used to be looked at only when the original's cover failed the check, so the file stayed on the original."""
    with_editions(monkeypatch)
    web = web_with_cover(1)
    web.pages[REPRINT_URL] = jpeg(art(2))
    env = env_for(web, Prompter(), download=True)
    env.session.settings.cover.match_percentage = 3
    path = cbz_with_cover(tmp_path, FILE, 2)
    result = env.session.run([path]).results[0]
    row = env.lib.get_file(path)
    assert row["edition"] == "999999" and row["cover_score"] > 40 and "a2016" in result.note and result.outcome == TAGGED


def test_a_cover_that_is_obviously_the_originals_does_not_look_at_the_editions_even_at_the_default_check(tmp_path, monkeypatch):
    with_editions(monkeypatch)
    web = web_with_cover(1)
    web.pages[REPRINT_URL] = jpeg(art(2))
    env = env_for(web, Prompter(), download=True)
    env.session.settings.cover.match_percentage = 3
    path = cbz_with_cover(tmp_path, FILE, 1)
    env.session.run([path])
    assert REPRINT_URL not in web.calls and env.lib.get_file(path)["edition"] is None


def test_a_file_linked_by_hand_to_another_album_is_compared_again(tmp_path, monkeypatch):
    # the page's "choose the album": the link is written at once, then a `--fetch` of the file weighs its cover. The score of the album it
    # was on before must not stand in the way (it left the file "already done": no comparison, no edition)
    with_editions(monkeypatch)
    web = web_with_cover(1)
    web.pages[REPRINT_URL] = jpeg(art(2))
    env = env_for(web, None, download=True)
    path = cbz_with_cover(tmp_path, FILE, 2)
    env.session.run([path])
    album_id = env.lib.get_file(path)["album_id"]
    env.lib.set_file_album(path, None)
    env.lib.set_file_fields(path, cover_score=0.0)  # what it scored against the wrong album
    env.lib.set_file_album(path, album_id)
    assert env.lib.get_file(path)["cover_score"] is None
    env.session.steps = frozenset(["fetch"])
    env.session.run([path])
    got = env.lib.get_file(path)
    assert got["edition"] == "999999" and got["cover_score"] > 40


def test_linking_a_file_to_the_album_it_has_keeps_its_cover_score(tmp_path):
    env = env_for(web_with_cover(1), None)
    path = cbz_with_cover(tmp_path, FILE, 1)
    env.session.run([path])
    before = env.lib.get_file(path)
    env.lib.set_file_album(path, before["album_id"])
    assert env.lib.get_file(path)["cover_score"] == before["cover_score"] is not None


def test_an_album_you_pinned_still_gets_the_edition_its_cover_shows(tmp_path, monkeypatch):
    # you chose the album, not the edition
    with_editions(monkeypatch)
    web = web_with_cover(1)
    web.pages[REPRINT_URL] = jpeg(art(2))
    env = env_for(web, None, download=True)
    env.session.pinned = env.source.candidate_for(ALBUM_URL)
    path = cbz_with_cover(tmp_path, FILE, 2)
    env.session.run([path])
    assert env.lib.get_file(path)["edition"] == "999999"


def test_pinning_the_album_again_leaves_the_edition_you_chose(tmp_path, monkeypatch):
    with_editions(monkeypatch)
    web = web_with_cover(1)
    web.pages[REPRINT_URL] = jpeg(art(2))
    env = env_for(web, None, download=True)
    env.session.pinned = env.source.candidate_for(ALBUM_URL)
    path = cbz_with_cover(tmp_path, FILE, 2)
    env.session.run([path])
    env.lib.set_file_fields(path, edition="245127")  # by hand: the original
    env.session.force = True
    env.session.run([path])
    got = env.lib.get_file(path)
    assert got["edition"] == "245127" and got["review"] is None
