"""``bdnex/net.py``: the rules for asking another computer for something, and that nothing else does it by itself. Nothing here uses the network."""

import ast
import io
from pathlib import Path

import pytest
import requests

import bdnex
from bdnex import net

# ------------------------------------------------------- nothing goes around it
ASKS = {"get", "post", "put", "patch", "delete", "head", "options", "request", "Session", "session"}
OTHER_WAYS = {"urllib.request", "http.client", "httpx", "aiohttp", "urllib3"}
ELSEWHERE = {"net.py": "this is the place", "fetchers.py": "the page fetcher: your FlareSolverr, with its own pauses and retries"}


def _requests_by_hand(source: str) -> list[int]:
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom):
            if node.module in OTHER_WAYS or (node.module == "urllib" and any(n.name == "request" for n in node.names)) \
                    or (node.module == "requests" and any(n.name in ASKS for n in node.names)):
                found.append(node.lineno)
        elif isinstance(node, ast.Import):
            found.extend(node.lineno for n in node.names if n.name in OTHER_WAYS)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if isinstance(node.func.value, ast.Name) and node.func.value.id == "requests" and node.func.attr in ASKS:
                found.append(node.lineno)
    return found


def test_only_net_makes_requests():
    package = Path(bdnex.__file__).parent
    found = {name: lines for path in package.rglob("*.py")
             if (name := path.relative_to(package).as_posix()) not in ELSEWHERE and (lines := _requests_by_hand(path.read_text(encoding="utf-8")))}
    assert not found, f"ask through `bdnex.net` (module: line numbers): {found}"


@pytest.mark.parametrize("code", ["import requests\nrequests.get(u)", "requests.post(u)", "requests.Session()", "from requests import get",
                                  "import urllib.request", "from urllib import request", "from urllib.request import urlopen", "import httpx"])
def test_the_check_sees_each_way_of_doing_it(code):
    assert _requests_by_hand(code)


@pytest.mark.parametrize("code", ["net.get(u)", "from urllib.parse import quote", "except_ = requests.RequestException", "d.get(k)"])
def test_the_check_leaves_the_rest_alone(code):
    assert not _requests_by_hand(code)


# ------------------------------------------------------------------ its rules
def answer(status=200, body=b"ok", headers=None):
    response = requests.Response()
    response.status_code = status
    response.raw = io.BytesIO(body)
    response.headers.update(headers or {})
    return response


class Web:
    """``requests.get`` that answers from a list, and counts."""

    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def __call__(self, url, **kwargs):
        self.asked.append((url, kwargs))
        next_ = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(next_, Exception):
            raise next_
        return next_() if callable(next_) else next_


class Clock:
    def __init__(self, monkeypatch):
        self.now, self.slept = 1000.0, []
        monkeypatch.setattr(net.time, "monotonic", lambda: self.now)
        monkeypatch.setattr(net.time, "sleep", self.sleep)

    def sleep(self, seconds):
        self.slept.append(round(seconds, 2))
        self.now += seconds


def web(monkeypatch, *answers):
    fake = Web(*answers)
    monkeypatch.setattr(requests, "get", fake)
    return fake


def test_the_answer_is_the_usual_one_and_there_is_always_a_timeout(monkeypatch):
    fake = web(monkeypatch, answer(body=b'{"a": 1}'))
    got = net.get("https://site/x", headers={"User-Agent": "me"})
    assert got.status_code == 200 and got.content == b'{"a": 1}' and got.json() == {"a": 1}
    assert fake.asked[0][1]["timeout"] == net.TIMEOUT and fake.asked[0][1]["headers"] == {"User-Agent": "me"}


@pytest.mark.parametrize("ask", [lambda: net.get("https://site/x", max_bytes=10), lambda: net.download("https://site/x", max_bytes=10)])
def test_an_answer_too_big_is_dropped(monkeypatch, ask):
    web(monkeypatch, lambda: answer(body=b"x" * 11))
    with pytest.raises(net.TooLarge):
        ask()


def test_two_requests_to_one_site_are_apart_and_another_site_does_not_wait(monkeypatch):
    clock = Clock(monkeypatch)
    monkeypatch.setattr(net, "GAP", 2.0)
    web(monkeypatch, lambda: answer())
    net.get("https://site/a")
    net.get("https://other/a")
    assert clock.slept == []
    net.get("https://SITE/b")
    assert clock.slept == [2.0]


@pytest.mark.parametrize("trouble", [requests.ConnectionError("down"), requests.Timeout("slow"), 500, 502, 403])
def test_a_site_that_keeps_failing_is_left_alone_longer_each_time(monkeypatch, trouble):
    clock = Clock(monkeypatch)
    fake = web(monkeypatch, (lambda: answer(trouble)) if isinstance(trouble, int) else trouble)

    def ask():
        try:
            net.get("https://site/x")
        except net.SiteResting:
            raise
        except requests.RequestException:
            pass

    for _ in range(net.FAILURES_BEFORE_REST):
        ask()
    with pytest.raises(net.SiteResting):
        ask()
    assert len(fake.asked) == net.FAILURES_BEFORE_REST  # nothing was sent
    clock.now += net.REST + 1
    ask()  # one try, which fails: now twice as long
    clock.now += net.REST + 1
    with pytest.raises(net.SiteResting):
        ask()
    clock.now += net.REST
    ask()
    assert len(fake.asked) == net.FAILURES_BEFORE_REST + 2


def test_a_good_answer_in_between_starts_the_count_again_and_a_missing_page_is_a_good_answer(monkeypatch):
    bad = [lambda: answer(500)] * (net.FAILURES_BEFORE_REST - 1)
    fake = web(monkeypatch, *bad, lambda: answer(404), *bad, lambda: answer(200))
    for _ in range(2 * net.FAILURES_BEFORE_REST):
        net.get("https://site/x")
    assert len(fake.asked) == 2 * net.FAILURES_BEFORE_REST


@pytest.mark.parametrize("header, wait", [({"Retry-After": "120"}, 120), ({}, net.REST), ({"Retry-After": "Wed, 21 Oct"}, net.REST),
                                          ({"Retry-After": "99999"}, net.LONGEST_REST)])
def test_too_many_requests_rests_at_once_as_long_as_asked(monkeypatch, header, wait):
    clock = Clock(monkeypatch)
    web(monkeypatch, lambda: answer(429, headers=header), lambda: answer())
    assert net.get("https://site/x").status_code == 429
    clock.now += wait - 1
    with pytest.raises(net.SiteResting):
        net.get("https://site/x")
    clock.now += 2
    net.get("https://site/x")


@pytest.mark.parametrize("status, resting", [(404, False), (503, True)])
def test_downloads_count_too(monkeypatch, status, resting):
    web(monkeypatch, lambda: answer(status))
    for _ in range(net.FAILURES_BEFORE_REST):
        with pytest.raises(requests.HTTPError):
            net.download("https://site/x")
    with pytest.raises(net.SiteResting if resting else requests.HTTPError):
        net.download("https://site/x")


def test_a_resting_site_is_an_error_the_callers_already_expect():
    assert issubclass(net.SiteResting, requests.RequestException) and issubclass(net.SiteResting, OSError)


@pytest.mark.parametrize("ask", [lambda: net.get("https://site/x"), lambda: net.download("https://site/x")])
def test_answers_are_read_piece_by_piece(monkeypatch, ask):
    """Without `stream`, `requests` reads everything into memory before the size limit is looked at."""
    fake = web(monkeypatch, lambda: answer())
    ask()
    assert fake.asked[0][1]["stream"] is True


def test_a_download_that_can_not_connect_counts_against_the_site(monkeypatch):
    web(monkeypatch, requests.ConnectionError("down"))
    for _ in range(net.FAILURES_BEFORE_REST):
        with pytest.raises(requests.ConnectionError):
            net.download("https://site/x")
    with pytest.raises(net.SiteResting):
        net.download("https://site/x")
