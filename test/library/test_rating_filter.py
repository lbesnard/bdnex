"""Filtering on the site's rating: the query language (`rating:4..`) and the Library's Filters group."""

import pytest

from bdnex.config import build_settings
from bdnex.library import AlbumInfo, Library, SeriesInfo, browse


@pytest.fixture
def library(tmp_path):
    lib = Library(tmp_path / "lib.sqlite")
    root = tmp_path / "comics"
    root.mkdir()
    paths = {}
    for name, mark in (("top", 4.8), ("good", 4.2), ("fair", 3.5), ("poor", 2.0), ("zero", 0.0), ("none", None)):
        paths[name] = str(root / f"{name}.cbz")
        (root / f"{name}.cbz").write_bytes(name.encode())
        album = lib.add_album(AlbumInfo("bedetheque", name, name.title(), series=SeriesInfo("bedetheque", name, name), volume=1, rating=mark))
        lib.add_file(paths[name], album)
    return lib, root, paths


def titles(rows):
    return sorted(r["title"] for r in rows)


def test_rating_ranges_in_the_query_language(library):
    lib, _, _ = library
    assert titles(lib.query(["rating:4.."])) == ["Good", "Top"]
    assert titles(lib.query(["rating:..3"])) == ["Poor"]          # 0 means nobody rated it: it is not "under 3"
    assert titles(lib.query(["rating:3..4.5"])) == ["Fair", "Good"]
    assert titles(lib.query(["rating:4.2"])) == ["Good"]


def test_the_rating_filter_counts_and_lists_the_files(library):
    lib, root, paths = library
    settings = build_settings({"config_version": 2, "collection_path": str(root)})[0]
    assert dict(browse.facets(lib)["Rating"]) == {"4.5 and up": 1, "4 to 4.5": 1, "3 to 4": 1, "below 3": 1, "not rated": 2}
    for value, name in (("4.5 and up", "top"), ("4 to 4.5", "good"), ("3 to 4", "fair"), ("below 3", "poor")):
        assert [r.path for r in browse.rows_for_many(lib, settings, [("facet", ("Rating", value))])] == [paths[name]]
    assert sorted(r.path for r in browse.rows_for_many(lib, settings, [("facet", ("Rating", "not rated"))])) == sorted([paths["zero"], paths["none"]])


def test_the_table_sorts_by_a_column_with_unrated_files_last_either_way(library):
    lib, root, paths = library
    settings = build_settings({"config_version": 2, "collection_path": str(root)})[0]
    names = lambda **kw: [r.path.rsplit("/", 1)[-1][:-4] for r in browse.rows_for_many(lib, settings, [], None, 100, 0, **kw)]  # noqa: E731
    assert names() == ["fair", "good", "none", "poor", "top", "zero"]  # (the path order)
    assert names(sort="rating") == ["poor", "fair", "good", "top", "none", "zero"]
    assert names(sort="rating", desc=True) == ["top", "good", "fair", "poor", "none", "zero"]  # (nobody's vote stays last, not first)
    assert names(sort="file", desc=True) == ["zero", "top", "poor", "none", "good", "fair"]
    assert names(sort="album")[:2] == ["fair", "good"]
    assert len(names(sort="rating", desc=True)) == 6
    # a page of a sorted list goes on where the last one stopped
    page = lambda offset: [r.path for r in browse.rows_for_many(lib, settings, [], None, 2, offset, "rating", True)]  # noqa: E731
    assert page(0) + page(2) + page(4) == [paths[n] for n in ("top", "good", "fair", "poor", "none", "zero")]
    with pytest.raises(ValueError):
        browse.rows_for_many(lib, settings, [], None, 10, 0, "nonsense")


def test_every_sortable_column_runs(library):
    lib, root, _ = library
    settings = build_settings({"config_version": 2, "collection_path": str(root)})[0]
    for column in browse.SORTABLE:
        assert len(browse.rows_for_many(lib, settings, [], None, 100, 0, column, True)) == 6


@pytest.fixture
def voted(tmp_path):
    """Two albums of one rating: the one with few votes is pulled toward the mean, the other is not."""
    lib = Library(tmp_path / "v.sqlite")
    root = tmp_path / "comics"
    root.mkdir()
    for name, mark, votes in (("thin", 5.0, 2), ("solid", 4.6, 300), ("mid", 3.0, 40), ("unvoted", 4.0, None)):
        (root / f"{name}.cbz").write_bytes(name.encode())
        album = lib.add_album(AlbumInfo("bedetheque", name, name.title(), series=SeriesInfo("bedetheque", name, name), volume=1, rating=mark,
                                        extra={"rating_votes": votes} if votes is not None else {}))
        lib.add_file(str(root / f"{name}.cbz"), album)
    return lib, root


def test_the_weighted_rating_can_be_sorted_and_searched(voted):
    lib, root = voted
    settings = build_settings({"config_version": 2, "collection_path": str(root)})[0]
    names = lambda **kw: [r.path.rsplit("/", 1)[-1][:-4] for r in browse.rows_for_many(lib, settings, [], None, 100, 0, **kw)]  # noqa: E731
    assert names(sort="rating", desc=True) == ["thin", "solid", "unvoted", "mid"]  # (the site's number: the two votes win)
    assert names(sort="weighted", desc=True) == ["solid", "thin", "unvoted", "mid"]  # (the weighted one: the three hundred votes win, and two votes are pulled down from 5.0 to 4.3)
    assert titles(lib.query(["weighted:4.5.."])) == ["Solid"]
    assert titles(lib.query(["rating:4.5.."])) == ["Solid", "Thin"]


def test_a_row_carries_the_weighted_rating(voted):
    from bdnex import ratings

    lib, root = voted
    settings = build_settings({"config_version": 2, "collection_path": str(root)})[0]
    rows = {r.path.rsplit("/", 1)[-1][:-4]: r for r in browse.rows_for_many(lib, settings, [], None, 100, 0)}
    mean = ratings.library_mean(lib.conn)
    assert rows["thin"].weighted == pytest.approx(ratings.weighted(5.0, 2, mean)) and rows["thin"].weighted < rows["thin"].rating
    assert rows["unvoted"].weighted == 4.0


@pytest.mark.parametrize("votes", [True, False, -3, "12", 1.5, None, 0, 4])
def test_weighted_filter_agrees_with_library_rows(tmp_path, votes):
    lib = Library(":memory:")
    settings = build_settings({"config_version": 2, "collection_path": str(tmp_path)})[0]
    for name, mark, count in (("Top", 4.2, votes), ("Other", 3.6, None)):
        path = tmp_path / f"{name}.cbz"
        path.write_bytes(name.encode())
        album = lib.add_album(AlbumInfo("bedetheque", name, name, rating=mark, extra={"rating_votes": count}))
        lib.add_file(str(path), album)

    top, other = browse.rows_for_many(lib, settings, [], None, 100, 0, sort="weighted", desc=True)
    assert top.rating == 4.2 and other.rating == 3.6
    assert top.votes == (votes if type(votes) is int and votes >= 0 else None)
    assert titles(lib.query(["weighted:4.1.."])) == (["Top"] if top.weighted >= 4.1 else [])
