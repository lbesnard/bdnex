"""The browser of the page tests starts again when Chromium comes up and never answers."""

import pytest

import browser as helper


def test_a_browser_that_hangs_on_its_start_is_stopped_and_started_again(tmp_path, monkeypatch):
    found = helper.find_browser()
    if not found:
        pytest.skip("no Chromium or Chrome to look at the page with")
    real, started = helper.Page._send, []

    def send(self, method, *args, **params):
        if method == "Target.createTarget":
            started.append(self._process)
            if len(started) == 1:
                raise AssertionError("the browser did not answer")
        return real(self, method, *args, **params)

    monkeypatch.setattr(helper.Page, "_send", send)
    page = helper.Page(found, str(tmp_path / "profile"))
    try:
        assert len(started) == 2
        assert started[0].poll() is not None  # the one that hung is gone
        assert page.run("return 6 * 7;") == 42
    finally:
        page.close()


def test_a_browser_that_never_comes_up_still_fails(tmp_path, monkeypatch):
    found = helper.find_browser()
    if not found:
        pytest.skip("no Chromium or Chrome to look at the page with")
    started = []

    def send(self, method, *args, **params):
        started.append(self._process)
        raise AssertionError("the browser did not answer")

    monkeypatch.setattr(helper.Page, "_send", send)
    with pytest.raises(AssertionError, match="did not answer"):
        helper.Page(found, str(tmp_path / "profile"))
    assert len(started) == helper.STARTS and all(process.poll() is not None for process in started)
