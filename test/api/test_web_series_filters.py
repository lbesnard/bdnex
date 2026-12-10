"""The Series page's list: filters, sort, and leaving intégrales and hors-séries out of what is missing."""

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from api.test_web_more import client, env  # noqa: E402,F401
from bdnex.library import AlbumInfo, Library, SeriesInfo  # noqa: E402
from bdnex.library.series_list import special_kinds  # noqa: E402


@pytest.mark.parametrize("label, kinds", [
    ("INT", {"integrale"}), ("INT01", {"integrale"}), ("INT Integrale", {"integrale"}), ("INTTL2 L ange noir", {"integrale"}),
    ("INTFL L integrale", {"integrale"}), ("Integrale", {"integrale"}), ("INT 2", {"integrale"}),
    ("HS", {"hs"}), ("HS02 Les inedits", {"hs"}), ("HS04TL Bill a du cachet", {"hs"}), ("HS 1", {"hs"}), ("Hors Serie", {"hs"}),
    ("INTHS1", {"integrale", "hs"}),
    ("TL1 Album photo", {"other"}), ("TT", {"other"}), ("COF", {"other"}), ("Cof2 Integrale 4 albums", {"other"}), ("REC2018 Edition", {"other"}),
    ("ESPOIR", set()), ("VOL2 Chroniques", set()), ("Interdit aux grands", set()), ("Tome 8D1 La Dimension", set()), ("L histoire", set()), ("", set()), (None, set())])
def test_what_is_an_integrale_or_a_hors_serie(label, kinds):
    assert special_kinds(None, label) == kinds


def test_a_numbered_tome_is_never_a_special():
    assert special_kinds(3, "INT") == set()


def entry(source_id, title, volume=None):
    return {"source_id": str(source_id), "title": title, "volume": volume, "url": f"https://www.bedetheque.com/BD-x-{source_id}.html"}


@pytest.fixture
def listed(env):
    """The series "Autre": you have its one tome (album 10); the site also lists an intégrale, a hors-série and a limited printing."""
    settings, _, _ = env
    with Library.for_settings(settings) as lib:
        sid = lib.conn.execute("SELECT id FROM series WHERE name = 'Autre'").fetchone()[0]
        lib.add_series(SeriesInfo("bedetheque", "1", "Autre", extra={"albums": [entry(10, "Titre", 10), entry(901, "INT01"), entry(902, "HS02 Les inedits"), entry(903, "TT01 La favorite")]}))
    return settings, sid


def row(web, sid, **params):
    return next(s for s in web.get("/api/series", params=params).json()["items"] if s["id"] == sid)


def test_excluded_specials_are_not_missing_nor_counted(listed):
    settings, sid = listed
    web = client(settings)
    assert (row(web, sid)["known"], len(row(web, sid)["missing"])) == (4, 3)
    left = lambda w: [m["source_id"] for m in row(web, sid, without=w)["missing"]]  # noqa: E731
    assert left("integrale") == ["902", "903"] and left("hs") == ["901", "903"] and left("other") == ["901", "902"]
    none = row(web, sid, without="integrale,hs,other")
    assert (none["owned"], none["known"], none["missing"]) == (1, 1, [])
    incomplete = web.get("/api/series", params={"without": "integrale,hs,other", "missing": "true"}).json()["items"]
    assert sid not in [s["id"] for s in incomplete]  # every tome is there: no longer incomplete


def test_a_special_you_own_leaves_the_count_too(listed):
    settings, sid = listed
    with Library.for_settings(settings) as lib:
        mine = lib.add_album(AlbumInfo("bedetheque", "901", "L'intégrale", series=SeriesInfo("bedetheque", "1", "Autre"), alternate_number="INT01"))
        local = lib.add_album(AlbumInfo("manual", "m1", "Un bonus", series=SeriesInfo("bedetheque", "1", "Autre"), alternate_number="HS 1"))
        lib.conn.execute("UPDATE albums SET series_id = ? WHERE id = ?", (sid, local))
        for n, album in enumerate((mine, local)):
            lib.conn.execute("INSERT INTO files(path, md5, format, size, mtime, album_id) VALUES (?, ?, 'cbz', 1, 0, ?)", (f"extra{n}.cbz", f"m{n}", album))
        lib.conn.commit()
    web = client(settings)
    assert row(web, sid)["owned"] == 3
    got = row(web, sid, without="integrale,hs,other")
    assert (got["owned"], got["known"]) == (1, 1)


def test_the_volumes_say_which_are_specials(listed):
    settings, sid = listed
    volumes = client(settings).get(f"/api/series/{sid}").json()["volumes"]
    assert {v["title"]: v["special"] for v in volumes} == {"Titre": [], "INT01": ["integrale"], "HS02 Les inedits": ["hs"], "TT01 La favorite": ["other"]}


def test_filters_and_sort(listed):
    settings, sid = listed
    with Library.for_settings(settings) as lib:
        other = lib.add_album(AlbumInfo("bedetheque", "500", "Z", series=SeriesInfo("bedetheque", "50", "Zorro"), volume=1, year=1971, genres=["Western"]))
        lib.conn.execute("INSERT INTO files(path, md5, format, size, mtime, album_id) VALUES ('z.cbz', 'mz', 'cbz', 1, 0, ?)", (other,))
        lib.conn.commit()
    web = client(settings)
    names = lambda **p: [s["name"] for s in web.get("/api/series", params=p).json()["items"]]  # noqa: E731
    everything = names()
    assert everything[-1] == "Zorro" and "Autre" in everything
    assert names(desc="true")[0] == "Zorro"
    assert names(genre="Western") == ["Zorro"]
    assert names(year=1971) == ["Zorro"]
    assert names(year=1800) == []
    assert names(sort="missing", desc="true")[0] == "Autre"
    got = web.get("/api/series", params={"genre": "Western"}).json()
    assert ["Western", 1] in got["genres"] and [1971, 1] in got["years"]  # the choices count the whole library, whatever is filtered
    assert got["count"] == 1 and got["total"] == len(everything)
    assert "extra" not in got["items"][0]  # megabytes the list does not show
    assert web.get("/api/series", params={"sort": "colour"}).status_code == 400
    assert web.get("/api/series", params={"without": "covers"}).status_code == 400
