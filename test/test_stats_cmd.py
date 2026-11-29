"""bdnex stats and bdnex fields."""

import io
import json

import pytest
import yaml

from bdnex.library import AlbumInfo, Library
from bdnex.library.query import ALL_FIELDS
from bdnex.ui import ls_cmd, stats_cmd


@pytest.fixture
def lib_path(tmp_path, monkeypatch, make_cbz):
    db = tmp_path / "lib.sqlite"
    conf = tmp_path / "bdnex.yaml"
    conf.write_text(yaml.safe_dump({"config_version": 2, "library": str(db)}))
    monkeypatch.setenv("BDNEX_CONFIG", str(conf))
    with Library(db) as lib:
        full = lib.add_album(AlbumInfo("bedetheque", "1", "Lu", language="fr"))
        thin = lib.add_album(AlbumInfo("bedetheque", "2", "Pas lu", language="fr", extra={"partial": True}))
        lib.add_file(make_cbz("a.cbz", pages=3), full)
        lib.add_file(make_cbz("b.cbz", pages=4), thin)
        lib.add_file(make_cbz("c.cbz", pages=2), None)
    return db


def test_every_query_field_has_a_line_of_help():
    assert [name for name in ALL_FIELDS if name not in stats_cmd.FIELD_HELP] == []
    assert [name for name in stats_cmd.FIELD_HELP if name not in ALL_FIELDS] == []  # and none is left over


def test_fields_lists_each_field_with_its_kind():
    out = io.StringIO()
    assert ls_cmd.run(["--fields"], out=out) == 0  # no library needed to read the list
    text = out.getvalue()
    assert "year" in text and "number" in text and "complete" in text and "yes/no" in text


def test_stats_counts_albums_read_or_not_and_files(lib_path):
    out = io.StringIO()
    assert stats_cmd.run(["--json"], out=out) == 0
    data = json.loads(out.getvalue())
    assert data["albums"] == {"total": 2, "complete": 1, "partial": 1, "series": 0, "oneshots": 2}
    assert data["files"]["total"] == 3 and data["files"]["linked"] == 2 and data["files"]["unlinked"] == 1
    assert data["files"]["by_format"]["cbz"]["files"] == 3


def test_stats_text_and_a_query_narrow_it(lib_path):
    out = io.StringIO()
    assert stats_cmd.run(["title:lu", "--json"], out=out) == 0
    assert json.loads(out.getvalue())["albums"]["total"] == 2  # "Lu" is inside "Pas lu"
    out = io.StringIO()
    stats_cmd.run([], out=out)
    assert "Albums: 2" in out.getvalue() and "only matched (partial): 1" in out.getvalue()


# ----------------------------------------------------------------------- stats --by
def test_a_bar_is_exact_to_an_eighth_of_a_cell():
    assert stats_cmd.bar(10, 10, 4) == "████" and stats_cmd.bar(5, 10, 4) == "██" and stats_cmd.bar(1, 10, 4) == "▍"
    assert stats_cmd.bar(1, 1000, 4) == "▏" and stats_cmd.bar(0, 10) == ""  # a small value still shows


@pytest.fixture
def shelf(tmp_path, monkeypatch, make_cbz):
    conf = tmp_path / "bdnex.yaml"
    conf.write_text(yaml.safe_dump({"config_version": 2, "library": str(tmp_path / "lib.sqlite")}))
    monkeypatch.setenv("BDNEX_CONFIG", str(conf))
    with Library(tmp_path / "lib.sqlite") as lib:
        for i, (publisher, year, genres) in enumerate([("Dargaud", 1985, ["Aventure"]), ("Dargaud", 1991, ["Aventure", "Humour"]),
                                                       ("Glénat", 1994, ["Humour"]), (None, None, [])]):
            album = lib.add_album(AlbumInfo("b", str(i), f"T{i}", publisher=publisher, year=year, genres=genres))
            lib.add_file(make_cbz(f"{i}.cbz"), album)
        lib.add_album(AlbumInfo("b", "99", "Not owned", publisher="Delcourt", year=2001))  # listed, no file
    return tmp_path


def by(*argv):
    out = io.StringIO()
    return stats_cmd.run(["--by", *argv], out=out), out.getvalue()


def test_by_publisher_counts_the_albums_you_own_with_a_bar_each(shelf):
    code, text = by("publisher")
    lines = text.splitlines()
    assert code == 0 and lines[0].startswith("Albums by publisher") and "(4 counted)" in lines[0]
    assert lines[1].split()[:2] == ["Dargaud", "2"] and "█" in lines[1]  # the biggest first
    assert "Delcourt" not in text and "unknown" in text  # not owned: not counted; no publisher: unknown
    assert "Delcourt" in by("publisher", "--all")[1]


def test_by_decade_reads_as_a_timeline_and_by_genre_counts_each_genre(shelf):
    assert [line.split()[0] for line in by("decade")[1].splitlines()[1:]] == ["1980s", "1990s", "unknown"]
    genres = dict((line.split()[0], int(line.split()[1])) for line in by("genre")[1].splitlines()[1:])
    assert genres == {"Aventure": 2, "Humour": 2, "unknown": 1}


def test_by_json_and_top_and_a_query(shelf):
    code, text = by("publisher", "--json")
    assert json.loads(text)[0] == {"publisher": "Dargaud", "albums": 2}
    assert "2 more" in by("publisher", "--top", "1")[1]
    assert "Glénat" not in by("publisher", "year:1985")[1]
