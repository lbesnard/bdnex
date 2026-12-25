"""The Missing page: the shopping list of `bdnex missing`, with what is on the wishlist."""

import csv
import io

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from api.test_web_more import HEADERS, client, env  # noqa: E402,F401
from api.test_web_favorites import NAINS  # noqa: E402
from bdnex.library import Library, SeriesInfo  # noqa: E402

WISHED = NAINS.rsplit("-", 1)[-1].removesuffix(".html")


@pytest.fixture
def web(env):  # noqa: F811
    """The series "Autre" (volume 3 owned): its page lists volumes 1 and 2 and a hors-série too. Another series has no list."""
    settings, _, _ = env
    with Library.for_settings(settings) as lib:
        albums = [{"source_id": "10", "title": "Un autre album", "volume": 3, "url": "u10"}, {"source_id": WISHED, "title": "L'été", "volume": 2, "url": NAINS},
                  {"source_id": "11", "title": "Le premier", "volume": 1, "url": "u11"}, {"source_id": "12", "title": "HS01 Le hors-série", "volume": None, "url": "u12"}]
        lib.add_series(SeriesInfo("bedetheque", "1", "Autre", extra={"albums": albums}))
    return client(settings, allow_changes=True)


def ask(web, **params):
    answer = web.get("/api/missing", params=params)
    assert answer.status_code == 200, answer.text
    return answer.json()


def test_the_volumes_you_lack_in_order(web):
    got = ask(web)
    assert [(i["series"], i["volume"], i["title"], i["wanted"]) for i in got["items"]] == [("Autre", 1, "Le premier", False), ("Autre", 2, "L'été", False)]
    assert (got["count"], got["series"], got["unknown"]) == (2, 1, 0)


def test_the_filters(web):
    assert [i["volume"] for i in ask(web, specials="true")["items"]] == [1, 2, None]
    assert ask(web, name="autre")["count"] == 2 and ask(web, name="nains")["count"] == 0
    assert ask(web, new=30)["count"] == 0  # (the first read of a page dates nothing)
    assert web.get("/api/missing", params={"new": 0}).status_code == 422


def test_a_wish_is_said_and_can_be_taken_back_from_here(web):
    added = web.post("/api/wishlist", json={"albums": [NAINS], "fetch": False}, headers=HEADERS).json()["added"]
    wished = {i["volume"]: (i["wanted"], i["album_id"]) for i in ask(web)["items"]}
    assert wished == {1: (False, None), 2: (True, added[0]["album_id"])}  # (still missing: a wish is not a file)


def test_the_list_as_text(web):
    assert ask(web, how="list")["text"].splitlines() == ["Autre T01  Le premier", "Autre T02  L'été"]
    rows = list(csv.reader(io.StringIO(ask(web, how="csv")["text"])))
    assert rows[1:] == [["Autre", "1", "Le premier", "u11"], ["Autre", "2", "L'été", NAINS]]
    assert "items" not in ask(web, how="list") and web.get("/api/missing", params={"how": "json"}).status_code == 422
