"""You say a series is complete: nothing is missing from it, whatever the site lists (`series.complete`, schema v26)."""

import io
import json

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from api.test_web_more import HEADERS, client, env  # noqa: E402,F401
from bdnex.library import AlbumInfo, Library, SeriesInfo  # noqa: E402
from bdnex.ui import missing_cmd, series_cmd  # noqa: E402


@pytest.fixture
def listed(env):
    """The series "Autre" (one album owned) whose page lists three albums: two are missing."""
    settings, _, _ = env
    with Library.for_settings(settings) as lib:
        sid = lib.conn.execute("SELECT id FROM series WHERE name = 'Autre'").fetchone()[0]
        albums = [{"source_id": str(n), "title": f"Titre {n}", "volume": n, "url": f"https://www.bedetheque.com/BD-x-{n}.html"} for n in (10, 4, 5)]
        lib.add_series(SeriesInfo("bedetheque", "1", "Autre", extra={"albums": albums}))
    return settings, sid


def row(web, sid):
    return next(s for s in web.get("/api/series").json()["items"] if s["id"] == sid)


def test_a_series_marked_complete_has_nothing_missing(listed):
    settings, sid = listed
    web = client(settings, allow_changes=True)
    assert row(web, sid)["complete"] is False and len(row(web, sid)["missing"]) == 2
    assert web.post(f"/api/series/{sid}/complete", json={"complete": True}, headers=HEADERS).json() == {"complete": True}
    got = row(web, sid)
    assert got["complete"] is True and got["missing"] == [] and got["known"] == 3 and got["owned"] == 1  # what it holds is still said
    assert web.get(f"/api/series/{sid}").json()["complete"] is True
    assert [s["id"] for s in web.get("/api/series", params={"missing": "true"}).json()["items"]] == []  # "only incomplete" leaves it out
    with Library.for_settings(settings, readonly=True) as lib:
        assert missing_cmd.gaps(lib, [])[0] == []  # the shopping list too


def test_marking_is_a_change_it_can_be_taken_back_and_undone(listed):
    settings, sid = listed
    assert client(settings).post(f"/api/series/{sid}/complete", json={"complete": True}, headers=HEADERS).status_code == 403
    web = client(settings, allow_changes=True)
    assert web.post("/api/series/9999/complete", json={}, headers=HEADERS).status_code == 404
    web.post(f"/api/series/{sid}/complete", json={"complete": True}, headers=HEADERS)
    assert web.post("/api/undo", headers=HEADERS).status_code == 200
    assert row(web, sid)["complete"] is False
    web.post(f"/api/series/{sid}/complete", json={"complete": True}, headers=HEADERS)
    web.post(f"/api/series/{sid}/complete", json={"complete": False}, headers=HEADERS)
    assert len(row(web, sid)["missing"]) == 2


def test_reading_the_series_page_again_keeps_your_word(listed):
    settings, sid = listed
    web = client(settings, allow_changes=True)
    web.post(f"/api/series/{sid}/complete", json={"complete": True}, headers=HEADERS)
    with Library.for_settings(settings) as lib:
        more = [{"source_id": str(n), "title": f"Titre {n}", "volume": n, "url": f"u{n}"} for n in range(4, 11)]
        lib.add_series(SeriesInfo("bedetheque", "1", "Autre", extra={"albums": more}))  # a fetch that finds more albums
    got = row(web, sid)
    assert got["complete"] is True and got["missing"] == [] and got["known"] == 7


def test_the_command_marks_one_series_and_refuses_a_loose_word(listed, env, capsys):
    settings, sid = listed
    out = io.StringIO()
    assert series_cmd.run(["autre", "--complete"], out=out) == 0 and "complete (by you)" in out.getvalue()
    out = io.StringIO()
    series_cmd.run(["autre", "--json"], out=out)
    assert json.loads(out.getvalue())[0]["complete"] is True
    assert series_cmd.run(["--complete"], out=io.StringIO()) == 2  # no words: it would mark everything
    with Library.for_settings(settings) as lib:
        lib.add_series(SeriesInfo("bedetheque", "2", "Autre chose"))
        lib.add_album(AlbumInfo("bedetheque", "99", "T", series=SeriesInfo("bedetheque", "2", "Autre chose"), volume=1))
    assert series_cmd.run(["autre", "--complete"], out=io.StringIO()) == 1 and "2 series match" in capsys.readouterr().err  # two series: none is marked
    assert series_cmd.run(["autre", "--not-complete"], out=io.StringIO()) == 1
    assert series_cmd.run(["autre", "chose", "--not-complete", "--complete"], out=io.StringIO()) == 2
