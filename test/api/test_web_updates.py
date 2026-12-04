"""The side bar says when a newer release exists: the look is cached, silent when it fails, and off when `api.check_updates` is false."""
import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

from bdnex.api import updates  # noqa: E402
from bdnex.api.app import create_app  # noqa: E402
from bdnex.config import build_settings  # noqa: E402

LATEST = {"version": "9.9.9", "url": "https://github.com/lbesnard/bdnex/releases/tag/v9.9.9"}


@pytest.fixture(autouse=True)
def fresh():
    updates.forget()
    yield
    updates.forget()


def test_versions_compare_as_numbers_not_as_text():
    assert updates.numbers("v0.27.1") == (0, 27, 1) and updates.numbers("0.9.0.dev3+g1") == (0, 9, 0) and updates.numbers("unknown") == ()
    assert updates.numbers("0.10.0") > updates.numbers("0.9.0")  # as text "0.10" < "0.9"
    assert updates.newer("0.26.0", lambda: LATEST, now=1) == LATEST
    updates.forget()
    assert updates.newer("9.9.9", lambda: LATEST, now=1) is None and updates.newer("10.0.0", lambda: LATEST, now=2) is None  # the same or a newer one: nothing to say
    updates.forget()
    assert updates.newer("unknown", lambda: LATEST, now=1) == LATEST  # a version it cannot read is older than any release


def test_it_looks_at_most_every_twelve_hours_and_an_hour_after_a_failure():
    calls = []

    def fetch():
        calls.append(1)
        return LATEST if len(calls) > 1 else None

    assert updates.newer("0.1.0", fetch, now=1000) is None and len(calls) == 1  # failed
    assert updates.newer("0.1.0", fetch, now=1000 + updates.RETRY - 1) is None and len(calls) == 1  # too soon to ask again
    assert updates.newer("0.1.0", fetch, now=1000 + updates.RETRY) == LATEST and len(calls) == 2
    assert updates.newer("0.1.0", fetch, now=1000 + updates.RETRY + updates.EVERY - 1) == LATEST and len(calls) == 2
    assert updates.newer("0.1.0", fetch, now=1000 + updates.RETRY + updates.EVERY) == LATEST and len(calls) == 3


def test_a_network_error_is_silence_not_an_error():
    def boom():
        raise OSError("no network")

    assert updates.newer("0.1.0", boom, now=1) is None


def test_the_answer_of_github_is_read_and_a_bad_one_ignored(monkeypatch):
    import requests

    class Answer:
        def __init__(self, status, data):
            self.status_code, self._data = status, data

        def json(self):
            return self._data

    seen = {}

    def get(url, **kw):
        seen.update(url=url, **kw)
        return seen["answer"]

    monkeypatch.setattr(requests, "get", get)
    seen["answer"] = Answer(200, {"tag_name": "v0.30.0", "html_url": "https://github.com/lbesnard/bdnex/releases/tag/v0.30.0"})
    assert updates._fetch() == {"version": "0.30.0", "url": "https://github.com/lbesnard/bdnex/releases/tag/v0.30.0"}
    assert seen["url"].startswith("https://api.github.com/repos/lbesnard/bdnex/") and seen["headers"]["User-Agent"] == "bdnex-update-check" and seen["timeout"] <= 5
    seen["answer"] = Answer(404, {})  # no release yet
    assert updates._fetch() is None
    seen["answer"] = Answer(200, {"tag_name": "v1.0.0", "html_url": "https://evil.example/x"})  # the link is only ever followed on GitHub
    assert updates._fetch() is None
    seen["answer"] = Answer(200, {"tag_name": "nightly", "html_url": "https://github.com/lbesnard/bdnex/releases/tag/nightly"})
    assert updates._fetch() is None


def web(tmp_path, **api):
    settings = build_settings({"config_version": 2, "collection_path": str(tmp_path / "c"), "library": str(tmp_path / "lib.sqlite"), "api": api})[0]
    return TestClient(create_app(settings), base_url="http://localhost")


def test_the_route_says_the_newer_release_and_makes_no_request_when_turned_off(tmp_path, monkeypatch):
    asked = []
    monkeypatch.setattr(updates, "_fetch", lambda: asked.append(1) or LATEST)
    got = web(tmp_path).get("/api/update").json()
    assert got == {"enabled": True, "newer": LATEST} and asked == [1]
    updates.forget()
    asked.clear()
    assert web(tmp_path, check_updates=False).get("/api/update").json() == {"enabled": False, "newer": None} and asked == []


def test_the_page_asks_once_and_shows_the_link_under_the_version():
    from pathlib import Path

    static = Path(__file__).resolve().parents[2] / "bdnex" / "api" / "static"
    page, app, css = (static / "index.html").read_text(), (static / "app.js").read_text(), (static / "app.css").read_text()
    row = page[page.index('class="buildrow"'):page.index("</aside>")]
    assert row.index('id="build"') < row.index('id="update"') < row.index('class="source"') and 'id="update"' in row and "hidden" in row.split('id="update"')[1].split(">")[0]
    assert 'api("/api/update")' in app and "app.updateAsked" in app and ".update" in css
