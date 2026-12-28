"""The source's rating of an album: stars, text, the average of a series."""

import pytest

from bdnex import ratings


@pytest.mark.parametrize("value, stars", [(4.1, "★★★★☆"), (4.5, "★★★★★"), (0.4, "☆☆☆☆☆"), (5, "★★★★★"), (1.49, "★☆☆☆☆")])
def test_stars_round_to_the_nearest_whole_star(value, stars):
    assert ratings.stars(value) == stars


@pytest.mark.parametrize("value", [None, 0, 0.0, -1, 5.1, "x"])
def test_no_rating_is_no_stars(value):
    assert ratings.rated(value) is None and ratings.stars(value) == "" and ratings.text(value, 9) == ""


def test_text_has_the_votes_when_they_are_known():
    assert ratings.text(4.12, 87) == "★★★★☆ 4.1 (87 votes)"
    assert ratings.text(4.0, 1) == "★★★★☆ 4.0 (1 vote)"
    assert ratings.text(4.0) == "★★★★☆ 4.0" and ratings.text(4.0, 0) == "★★★★☆ 4.0"


def test_votes_are_read_from_the_album_extra_and_nothing_else_passes():
    assert ratings.votes_of({"extra": {"rating_votes": 12}}) == 12
    for bad in ({}, {"extra": None}, {"extra": {"rating_votes": "12"}}, {"extra": {"rating_votes": True}}, {"extra": {"rating_votes": -3}}):
        assert ratings.votes_of(bad) is None


def test_a_series_is_the_mean_of_its_rated_albums_each_counted_once():
    mean, albums, votes = ratings.average([(5.0, 2), (3.0, 300), (0, 50), (None, None)])  # (0 and None: nobody rated)
    assert (mean, albums, votes) == (4.0, 2, 302)  # not weighted by votes: one popular album is not the series
    assert ratings.average([]) == (None, 0, 0) and ratings.average([(0, 5)]) == (None, 0, 0)


# ------------------------------------------------------------------ the weighted rating
def test_few_votes_count_for_less_than_many():
    mean = 3.9
    thin, solid = ratings.weighted(5.0, 2, mean), ratings.weighted(4.6, 300, mean)
    assert solid > thin  # (a 5.0 from two votes is not better than a 4.6 from three hundred)
    assert ratings.weighted(4.6, 300, mean) == pytest.approx(4.6, abs=0.03)  # (many votes: the site's own number)
    assert ratings.weighted(5.0, 10, 3.0) == pytest.approx(4.0)  # (ten votes weigh as much as the prior: halfway)
    assert ratings.weighted(5.0, 0, mean) == pytest.approx(mean)  # (no vote: the mean)


def test_the_weighted_rating_keeps_the_site_s_number_when_it_cannot_do_better():
    assert ratings.weighted(4.2, None, 3.9) == 4.2  # (votes not read)
    assert ratings.weighted(4.2, 5, 0.0) == 4.2  # (nothing to pull toward)
    assert ratings.weighted(0, 50, 3.9) is None and ratings.weighted(None, 50, 3.9) is None  # (nobody rated it)


@pytest.mark.parametrize("mean", [3.9, 0.0, -1.0])
def test_the_sql_and_the_python_agree(mean):
    import json
    import sqlite3

    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE a(rating REAL, extra TEXT)")
    rows = [(4.8, 3), (4.1, 120), (3.0, None), (0, 7), (None, None), (5.0, 1)]
    rows += [(5.1, 2), (4.2, 0), (4.2, True), (4.2, False), (4.2, -3), (4.2, "12"), (4.2, 1.5)]
    conn.executemany("INSERT INTO a VALUES (?, ?)", [(r, None if v is None else json.dumps({"rating_votes": v})) for r, v in rows])
    found = [r[0] for r in conn.execute(f"SELECT {ratings.weighted_sql(mean)} FROM a ORDER BY rowid")]
    expected = [ratings.weighted(r, ratings.votes_of({"extra": {"rating_votes": v}}), mean) for r, v in rows]
    assert [None if x is None else round(x, 9) for x in found] == [None if x is None else round(x, 9) for x in expected]


def test_a_series_is_the_mean_of_its_albums_weighted_ratings():
    pairs = [(5.0, 2), (4.0, 100)]
    assert ratings.weighted_average(pairs, 3.9) == pytest.approx((ratings.weighted(5.0, 2, 3.9) + ratings.weighted(4.0, 100, 3.9)) / 2)
    assert ratings.weighted_average([(0, 5)], 3.9) is None
