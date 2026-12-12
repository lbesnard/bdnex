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
