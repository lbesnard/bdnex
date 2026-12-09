"""The side bar says when a newer release exists: the look is cached, silent when it fails, and off when `api.check_updates` is false."""
import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

from bdnex.api import updates  # noqa: E402
from bdnex.api.app import create_app  # noqa: E402
from bdnex.config import build_settings  # noqa: E402

LATEST = {"version": "9.9.9", "url": "https://github.com/lbesnard/bdnex/releases/tag/v9.9.9"}
NEWER = {"version": "9.9.9", "url": LATEST["url"]}
LATEST["releases"] = [{**LATEST, "date": "2026-12-01", "notes": "## Fixed\n- a thing"}]


@pytest.fixture(autouse=True)
def fresh():
    updates.forget()
    yield
    updates.forget()


def test_versions_compare_as_numbers_not_as_text():
    assert updates.numbers("v0.27.1") == (0, 27, 1) and updates.numbers("0.9.0.dev3+g1") == (0, 9, 0) and updates.numbers("unknown") == ()
    assert updates.numbers("0.10.0") > updates.numbers("0.9.0")  # as text "0.10" < "0.9"
    assert updates.newer("0.26.0", lambda: LATEST, now=1) == NEWER
    updates.forget()
    assert updates.newer("9.9.9", lambda: LATEST, now=1) is None and updates.newer("10.0.0", lambda: LATEST, now=2) is None  # the same or a newer one: nothing to say
    updates.forget()
    assert updates.newer("unknown", lambda: LATEST, now=1) == NEWER  # a version it cannot read is older than any release


def test_it_looks_at_most_every_hour_and_a_quarter_after_a_failure():
    calls = []

    def fetch():
        calls.append(1)
        return LATEST if len(calls) > 1 else None

    assert updates.EVERY == 3600  # the page says a new release within the hour
    assert updates.newer("0.1.0", fetch, now=1000) is None and len(calls) == 1  # failed
    assert updates.newer("0.1.0", fetch, now=1000 + updates.RETRY - 1) is None and len(calls) == 1  # too soon to ask again
    assert updates.newer("0.1.0", fetch, now=1000 + updates.RETRY) == NEWER and len(calls) == 2
    assert updates.newer("0.1.0", fetch, now=1000 + updates.RETRY + updates.EVERY - 1) == NEWER and len(calls) == 2
    assert updates.newer("0.1.0", fetch, now=1000 + updates.RETRY + updates.EVERY) == NEWER and len(calls) == 3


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
    def release(tag, **more):
        return {"tag_name": tag, "html_url": f"https://github.com/lbesnard/bdnex/releases/tag/{tag}", "published_at": "2026-12-01T10:00:00Z", "body": "## Fixed\n- a thing", **more}

    seen["answer"] = Answer(200, [release("v0.29.0"), release("v0.30.0"), release("v0.31.0-rc1", prerelease=True), release("v0.32.0", draft=True), release("nightly"),
                                  {"tag_name": "v1.0.0", "html_url": "https://evil.example/x"}])  # the link is only ever followed on GitHub
    got = updates._fetch()
    assert [r["version"] for r in got["releases"]] == ["0.30.0", "0.29.0"]  # newest first; no draft, no pre-release, no tag that is no version, no foreign link
    assert got["version"] == "0.30.0" and got["url"].endswith("/tag/v0.30.0") and got["releases"][0]["date"] == "2026-12-01" and "a thing" in got["releases"][0]["notes"]
    assert seen["url"].startswith("https://api.github.com/repos/lbesnard/bdnex/releases") and seen["headers"]["User-Agent"] == "bdnex-update-check" and seen["timeout"] <= 5
    seen["answer"] = Answer(200, [release("text-model-v1"), release("text-model-v2"), release("v0.29.0")])  # the model's own releases are not versions of bdnex
    assert [r["version"] for r in updates._fetch()["releases"]] == ["0.29.0"]
    seen["answer"] = Answer(200, [release("v0.30.0", body="x" * 50000)])
    assert len(updates._fetch()["releases"][0]["notes"]) == updates.NOTES_MAX
    seen["answer"] = Answer(404, {})  # no release yet
    assert updates._fetch() is None
    seen["answer"] = Answer(200, [])
    assert updates._fetch() is None


def test_the_releases_say_which_is_new_and_which_is_this_one():
    found = {"version": "0.32.0", "url": "u", "releases": [{"version": v, "url": "u", "date": "", "notes": ""} for v in ("0.32.0", "0.31.0", "0.30.0")]}
    got = updates.releases("0.31.0", lambda: found, now=1)
    assert [(r["version"], r["newer"], r["current"]) for r in got] == [("0.32.0", True, False), ("0.31.0", False, True), ("0.30.0", False, False)]
    updates.forget()
    assert updates.releases("0.31.0", lambda: None, now=1) == []


def web(tmp_path, **api):
    settings = build_settings({"config_version": 2, "collection_path": str(tmp_path / "c"), "library": str(tmp_path / "lib.sqlite"), "api": api})[0]
    return TestClient(create_app(settings), base_url="http://localhost")


def test_the_route_says_the_newer_release_and_makes_no_request_when_turned_off(tmp_path, monkeypatch):
    asked = []
    monkeypatch.setattr(updates, "_fetch", lambda: asked.append(1) or LATEST)
    got = web(tmp_path).get("/api/update").json()
    assert got["enabled"] and got["newer"] == {"version": "9.9.9", "url": LATEST["url"]} and [r["version"] for r in got["releases"]] == ["9.9.9"] and got["releases"][0]["newer"] and got["current"] and asked == [1]
    updates.forget()
    asked.clear()
    off = web(tmp_path, check_updates=False).get("/api/update").json()
    assert off["enabled"] is False and off["newer"] is None and off["releases"] == [] and asked == []


def test_the_page_asks_once_and_shows_the_link_under_the_version():
    from pathlib import Path

    static = Path(__file__).resolve().parents[2] / "bdnex" / "api" / "static"
    page, app, css = (static / "index.html").read_text(), (static / "app.js").read_text(), (static / "app.css").read_text()
    row = page[page.index('class="buildrow"'):page.index("</aside>")]
    assert row.index('id="build"') < row.index('id="update"') < row.index('class="source"') and 'id="update"' in row and "hidden" in row.split('id="update"')[1].split(">")[0]
    assert 'api("/api/update")' in app and "app.updateAsked" in app and ".update" in css
    assert "setInterval(checkUpdate" in app  # again every few minutes: a release shows without a restart
    assert "releasesDialog" in app and '["#update", "#build"]' in app and "dialog.releases" in css  # a click on the version or the note lists the releases and their notes
    assert "innerHTML" not in app.split("function notesOf")[1].split("function drawMode")[0]  # release notes are text, never markup
