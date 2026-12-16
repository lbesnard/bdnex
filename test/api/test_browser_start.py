"""The browser of the page tests starts again when Chromium comes up and never answers.

No real Chromium here: it can hang by itself, which is the whole point, and a test that counts the starts would then count one too many."""

import pytest

import browser as helper


def starts(monkeypatch, hangs: int):
    """``Page`` with its start replaced: the first ``hangs`` starts never answer. Returns ``(profiles started with, how many were stopped)``."""
    profiles, stopped = [], []

    def start(self, browser, profile, width, height):
        profiles.append(profile)
        if len(profiles) <= hangs:
            raise AssertionError("the browser did not answer")

    monkeypatch.setattr(helper.Page, "_start", start)
    monkeypatch.setattr(helper.Page, "close", lambda self: stopped.append(profiles[-1]))
    return profiles, stopped


def test_a_browser_that_answers_is_started_once(monkeypatch):
    profiles, stopped = starts(monkeypatch, hangs=0)
    helper.Page("chromium", "profile")
    assert profiles == ["profile"] and stopped == []


@pytest.mark.parametrize("hangs", range(1, helper.STARTS))
def test_a_browser_that_hangs_is_stopped_and_started_again_with_a_fresh_profile(monkeypatch, hangs):
    profiles, stopped = starts(monkeypatch, hangs)
    helper.Page("chromium", "profile")
    assert len(profiles) == len(set(profiles)) == hangs + 1
    assert stopped == profiles[:-1]  # each one that hung is stopped before the next, the one that answered is not


def test_a_browser_that_never_comes_up_still_fails(monkeypatch):
    profiles, stopped = starts(monkeypatch, hangs=99)
    with pytest.raises(AssertionError, match="did not answer"):
        helper.Page("chromium", "profile")
    assert len(profiles) == helper.STARTS and stopped == profiles
