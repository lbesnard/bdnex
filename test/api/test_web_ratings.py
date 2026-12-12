"""The source's rating on the page: the series list (average, sort), a series' volumes, the library's file list and an album's details."""

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from api.test_web_more import client, env  # noqa: E402,F401
from bdnex.library import AlbumInfo, Library, SeriesInfo  # noqa: E402


@pytest.fixture
def rated(env):
    """Two more series with a file each: "Bon" (4.5 and 3.5 stars, 20 and 10 votes) and "Moyen" (2.0, no votes read); "Autre" is not rated."""
    settings, path, album = env
    with Library.for_settings(settings) as lib:
        for name, number, mark, votes in (("Bon", "21", 4.5, 20), ("Bon", "22", 3.5, 10), ("Moyen", "31", 2.0, None)):
            info = AlbumInfo("bedetheque", number, f"{name} {number}", series=SeriesInfo("bedetheque", name, name), volume=int(number[-1]), rating=mark,
                             extra={"rating_votes": votes} if votes else {})
            lib.add_album(info)
    return settings, path, album


def by_name(web, **params):
    return {s["name"]: s for s in web.get("/api/series", params=params).json()["items"]}


def test_a_series_has_the_average_of_its_albums_ratings(rated):
    settings, _, _ = rated
    series = by_name(client(settings))
    assert (series["Bon"]["rating"], series["Bon"]["rated"], series["Bon"]["votes"]) == (4.0, 2, 30)
    assert (series["Moyen"]["rating"], series["Moyen"]["votes"]) == (2.0, 0)
    assert series["Autre"]["rating"] is None and series["Autre"]["rated"] == 0


def test_series_sort_by_rating_best_first_when_descending(rated):
    settings, _, _ = rated
    web = client(settings)
    names = lambda **p: [s["name"] for s in web.get("/api/series", params={"sort": "rating", **p}).json()["items"]]  # noqa: E731
    assert names(desc="true") == ["Bon", "Moyen", "Autre"]
    assert names() == ["Autre", "Moyen", "Bon"]


def test_a_volume_of_a_series_carries_its_rating(rated):
    settings, _, _ = rated
    web = client(settings)
    sid = by_name(web)["Bon"]["id"]
    volumes = {v["volume"]: v for v in web.get(f"/api/series/{sid}").json()["volumes"]}
    assert (volumes[1]["rating"], volumes[1]["votes"]) == (4.5, 20) and volumes[2]["rating"] == 3.5


def test_the_files_list_and_the_details_carry_the_rating(env):
    settings, path, album = env
    with Library.for_settings(settings) as lib:
        lib.add_album(AlbumInfo("bedetheque", "10", "Un autre album", series=SeriesInfo("bedetheque", "1", "Autre"), volume=3, year=2001, rating=4.2,
                                extra={"rating_votes": 87}))
    web = client(settings)
    item = next(i for i in web.get("/api/browse/files").json()["items"] if i["path"].endswith(path.rsplit("/", 1)[-1]))
    assert (item["rating"], item["votes"]) == (4.2, 87)
    detail = web.get(f"/api/browse/file/{item['file_id']}").json()
    assert (detail["album"]["rating"], detail["album"]["votes"]) == (4.2, 87)


def test_a_zero_rating_is_no_rating(env):
    settings, path, _ = env
    with Library.for_settings(settings) as lib:
        lib.add_album(AlbumInfo("bedetheque", "10", "Un autre album", series=SeriesInfo("bedetheque", "1", "Autre"), volume=3, year=2001, rating=0.0))
    item = next(i for i in client(settings).get("/api/browse/files").json()["items"] if i["path"].endswith(path.rsplit("/", 1)[-1]))
    assert item["rating"] is None


def test_the_files_list_sorts_on_the_server(rated):
    settings, _, _ = rated
    web = client(settings)
    assert web.get("/api/browse/files", params={"sort": "bogus"}).status_code == 400
    asc = [i["rating"] for i in web.get("/api/browse/files", params={"sort": "rating"}).json()["items"]]
    desc = [i["rating"] for i in web.get("/api/browse/files", params={"sort": "rating", "desc": "true"}).json()["items"]]
    assert asc == sorted(asc, key=lambda r: (r in (None, 0), r or 0)) and len(asc) == len(desc)


def test_the_weighted_rating_is_in_the_files_the_series_the_volumes_and_the_album(rated):
    from bdnex import ratings

    settings, path, album = rated
    web = client(settings)
    with Library.for_settings(settings, readonly=True) as lib:
        mean = ratings.library_mean(lib.conn)
    series = by_name(web)
    assert series["Bon"]["weighted"] == pytest.approx(ratings.weighted_average([(4.5, 20), (3.5, 10)], mean))
    assert series["Autre"]["weighted"] is None
    # a series with one rating from two votes goes under one with many votes, only in the weighted order
    names = lambda sort: [s["name"] for s in web.get("/api/series", params={"sort": sort, "desc": "true"}).json()["items"]]  # noqa: E731
    assert names("weighted")[:2] == ["Bon", "Moyen"]
    volumes = web.get(f"/api/series/{series['Bon']['id']}").json()["volumes"]
    assert volumes[0]["weighted"] == pytest.approx(ratings.weighted(4.5, 20, mean))
    item = next(i for i in web.get("/api/browse/files").json()["items"] if i["path"].endswith(path.rsplit("/", 1)[-1]))
    assert "weighted" in item
    assert "weighted" in web.get(f"/api/albums/{album}").json()
