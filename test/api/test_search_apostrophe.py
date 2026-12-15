"""The search bar: a word with an apostrophe (`l'oiseau du temps`) is searched, not refused as a bad query."""

import pytest

pytest.importorskip("fastapi")

from api.test_web_features import env  # noqa: E402,F401
from api.test_web_more import HEADERS, client  # noqa: E402


def test_an_apostrophe_in_the_search_is_not_a_bad_query(env):
    settings, book, album = env
    web = client(settings)
    got = web.get("/api/albums", params={"q": "l'oiseau du temps"}, headers=HEADERS)
    assert got.status_code == 200
    assert web.get("/api/albums", params={"q": "'never closed"}, headers=HEADERS).status_code == 400
