"""A link from a file to its book in Komga: paired by name and size, and a clear word when Komga is not set up."""

import types

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from api.test_web_features import client, env  # noqa: E402,F401
from bdnex.api import komga_api  # noqa: E402
from bdnex.library import Library  # noqa: E402
from test_komga import FakeSession  # noqa: E402


def with_komga(settings, **komga):
    values = {"url": None, "api_key": None, "username": None, "password": None, "lock": True, "timeout": 5, **komga}
    return types.SimpleNamespace(komga=types.SimpleNamespace(**values))


@pytest.fixture(autouse=True)
def fresh_cache():
    komga_api._cache.update(at=0.0, key=None, books=[], loading=False, error=None, error_at=0.0, thread=None)


def file_row(settings):
    with Library.for_settings(settings) as lib:
        return lib.file_by_id(1)


def test_without_an_address_or_a_key_it_says_what_to_put(env):
    settings, book, album = env
    web = client(settings)
    got = web.get("/api/files/1/komga").json()
    assert got["state"] == "not_configured" and "komga.url" in got["message"] and "komga.api_key" in got["message"]
    assert komga_api.link_for(with_komga(settings, url="http://k:25600"), file_row(settings))["state"] == "not_configured"  # an address, no login


def test_a_file_is_paired_by_name_and_size_and_the_link_is_the_book_page(env):
    settings, book, album = env
    row = file_row(settings)
    books = [{"id": "b1", "url": "/k/" + row["path"].rsplit("/", 1)[-1], "sizeBytes": row["size"]}, {"id": "b2", "url": "/k/Other.cbz", "sizeBytes": 3}]
    got = komga_api.link_for(with_komga(settings, url="http://k:25600/", api_key="key"), row, session=FakeSession(books))
    assert got == {"state": "found", "url": "http://k:25600/book/b1", "how": "name and size"}


def test_a_file_komga_does_not_have_is_said_not_guessed(env):
    settings, book, album = env
    got = komga_api.link_for(with_komga(settings, url="http://k", api_key="key"), file_row(settings), session=FakeSession([{"id": "b2", "url": "/k/Other.cbz", "sizeBytes": 3}]))
    assert got["state"] == "none" and "does not have" in got["message"]


def test_the_books_are_listed_once_for_many_clicks(env):
    settings, book, album = env
    session = FakeSession([])
    config = with_komga(settings, url="http://k", api_key="key")
    for _ in range(3):
        komga_api.link_for(config, file_row(settings), session=session)
    assert sum(1 for c in session.calls if c[1].endswith("books/list")) == 1


def test_a_komga_that_cannot_be_reached_is_an_answer_not_a_crash(env):
    settings, book, album = env

    class Broken(FakeSession):
        def request(self, method, url, **kwargs):
            raise __import__("requests").ConnectionError("down")

    got = komga_api.link_for(with_komga(settings, url="http://k", api_key="key"), file_row(settings), session=Broken([]))
    assert got["state"] == "error" and "can not reach Komga" in got["message"]


def test_an_unknown_file_and_the_login(env):
    settings, book, album = env
    assert client(settings).get("/api/files/9999/komga").status_code == 404
    assert client(settings, token="s3cret").get("/api/files/1/komga").status_code == 401


def test_the_list_of_books_is_read_in_the_background_and_an_old_one_is_served_at_once(env, monkeypatch):
    settings, book, album = env
    row = file_row(settings)
    config = with_komga(settings, url="http://k", api_key="key")
    reads = []

    class Fake:
        def __init__(self, *_a, **_k):
            pass

        def books(self):
            reads.append(1)
            return [{"id": "b1", "url": "/k/" + row["path"].rsplit("/", 1)[-1], "sizeBytes": row.get("size")}]

    monkeypatch.setattr(komga_api.komga, "Client", Fake)
    first = komga_api.link_for(config, row)  # nothing kept yet: the reading starts, the answer is "loading", not a wait
    assert first["state"] == "loading"
    komga_api._cache["thread"].join(5)
    assert komga_api.warm(config)["state"] == "ready" and len(reads) == 1
    assert komga_api.link_for(config, row)["state"] in ("found", "none") and len(reads) == 1  # kept: no second reading
    real = komga_api.time.monotonic
    monkeypatch.setattr(komga_api.time, "monotonic", lambda: real() + komga_api.REFRESH + 1)  # the list is old: still served at once, and read again behind
    assert komga_api.link_for(config, row)["state"] in ("found", "none")
    komga_api._cache["thread"].join(5)
    assert len(reads) == 2


def test_the_status_route_starts_the_reading_and_says_when_komga_is_not_set_up(env):
    settings, book, album = env
    assert client(settings).get("/api/komga/status").json()["state"] == "not_configured"
