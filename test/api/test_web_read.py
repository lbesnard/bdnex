"""Read / reading / unread, as Komga says it: on the rows of the Library, in the Filters, and as an eye on the page. Nothing of it without Komga."""

import time

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

from api.page import demo, show  # noqa: E402,F401
from browser import browse  # noqa: E402,F401
from bdnex.api import browse_api, komga_api  # noqa: E402
from bdnex.api.app import create_app  # noqa: E402
from bdnex.library import Library, reading  # noqa: E402


@pytest.fixture(autouse=True)
def clean():
    before = dict(komga_api._cache)
    reading._known.clear()
    komga_api._read.clear()
    yield
    reading._known.clear()
    komga_api._read.clear()
    komga_api._cache.clear()
    komga_api._cache.update(before)


def book(row, progress):
    return {"id": f"b{row['id']}", "url": "/komga/" + row["path"], "sizeBytes": row["size"], "media": {"pagesCount": 48}, "readProgress": progress}


@pytest.fixture
def komga(demo):  # noqa: F811
    """The demo library with a Komga that knows three of its files: one read, one half read, one not opened."""
    demo.komga.url, demo.komga.api_key = "http://komga.invalid", "key"
    with Library.for_settings(demo, readonly=True) as lib:
        rows = lib.conn.execute("SELECT id, path, size FROM files WHERE album_id IS NOT NULL ORDER BY id LIMIT 3").fetchall()
    books = [book(rows[0], {"page": 48, "completed": True}), book(rows[1], {"page": 23, "completed": False}), book(rows[2], None)]
    komga_api._cache.update(at=time.monotonic(), key=komga_api._key(demo), books=books, loading=False, error=None)
    return demo, [r["id"] for r in rows]


@pytest.fixture
def web(komga):
    return TestClient(create_app(komga[0]), base_url="http://localhost")


@pytest.mark.parametrize("progress, state", [(None, "unread"), ({}, "unread"), ({"page": 0, "completed": False}, "unread"),
                                             ({"page": 1, "completed": False}, "reading"), ({"page": 48, "completed": True}, "read"), ({"completed": True}, "read")])
def test_what_a_book_says(progress, state):
    assert reading.of_book({"readProgress": progress, "media": {"pagesCount": 48}})["state"] == state


def test_the_rows_say_it(web, komga):
    ids = komga[1]
    rows = {r["file_id"]: r.get("read") for r in web.get("/api/browse/files", params={"limit": 500}).json()["items"]}
    assert rows[ids[0]] == {"state": "read", "page": 48, "pages": 48}
    assert rows[ids[1]] == {"state": "reading", "page": 23, "pages": 48}
    assert rows[ids[2]] == {"state": "unread", "page": 0, "pages": 48}
    assert [v for k, v in rows.items() if k not in ids and v] == []


@pytest.mark.parametrize("value, which", [("read", 0), ("reading", 1), ("unread", 2)])
def test_the_filter(web, komga, value, which):
    assert web.get("/api/browse/ids", params={"facet": f"Read:{value}"}).json()["ids"] == [komga[1][which]]


def test_the_filters_count_them(web):
    group = next(g for g in web.get("/api/browse/facets").json()["groups"] if g["name"] == "Read")
    assert {v["value"]: v["count"] for v in group["values"]} == {"read": 1, "reading": 1, "unread": 1}


def test_one_file_says_it(web, komga):
    assert web.get(f"/api/browse/file/{komga[1][1]}").json()["read"]["page"] == 23


def test_nothing_without_komga(demo):  # noqa: F811
    client = TestClient(create_app(demo), base_url="http://localhost")
    assert "Read" not in [g["name"] for g in client.get("/api/browse/facets").json()["groups"]]
    assert not any(r.get("read") for r in client.get("/api/browse/files").json()["items"])


def test_a_new_list_from_komga_is_seen(web, komga):
    ids = komga[1]
    web.get("/api/browse/files")
    books = [dict(b, readProgress={"page": 48, "completed": True}) for b in komga_api._cache["books"]]
    komga_api._cache.update(at=time.monotonic() + 1, books=books)
    assert sorted(web.get("/api/browse/ids", params={"facet": "Read:read"}).json()["ids"]) == sorted(ids)


def test_komga_that_cannot_be_reached_does_not_break_the_library(demo, monkeypatch):  # noqa: F811
    demo.komga.url, demo.komga.api_key = "http://komga.invalid", "key"
    monkeypatch.setattr(komga_api, "warm", lambda settings: {"state": "error", "message": "down"})
    komga_api._cache.update(at=0.0, key=None, books=[])
    client = TestClient(create_app(demo), base_url="http://localhost")
    assert client.get("/api/browse/files").status_code == 200


def test_the_eye_is_on_the_read_and_the_half_read_only(show, komga):  # noqa: F811
    ids = komga[1]
    page = show("#/library")
    page.wait("document.querySelector('.read-eye')", 30)
    said = page.run("""const out = {}; for (const i of (await api('/api/browse/files', { params: { limit: 500 } })).items) { const e = readEye(i); out[i.file_id] = e ? e.title : null; } return out;""")
    assert said[str(ids[0])] == "Read (Komga)" and said[str(ids[1])] == "Reading: page 23 of 48 (Komga)" and said[str(ids[2])] is None


def test_the_names_line_up_with_and_without_an_eye(show, komga):  # noqa: F811
    page = show("#/library")
    page.wait("document.querySelector('.read-eye:not(.none)')", 30)
    lefts = page.run("""return [...document.querySelectorAll('td .heart')].map(h => h.closest('td')).map(td => {
        const badge = td.querySelector('.heart').nextElementSibling.nextElementSibling; return Math.round(badge.getBoundingClientRect().left - td.getBoundingClientRect().left); });""")
    assert len(lefts) > 3 and len(set(lefts)) == 1, lefts
