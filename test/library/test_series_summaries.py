"""The one repair of the series summaries an older bdnex could not read (#593): what it puts right, what it leaves, and that it runs once."""

import sqlite3

import pytest

from bdnex.library import AlbumInfo, Library, SeriesInfo
from bdnex.library.database import SUMMARIES_FILLED

NEW_PAGE = '<section class="bdt-sh"><h1>S</h1><p class="bdt-sh-resume">{}</p></section>'


def url(name):
    return f"https://www.bedetheque.com/serie-{name}-BD-S.html"


def add(lib, ident, series, summary, own=None, partial=False, read=True):
    extra = {**({"album_url": "https://x"} if read else {}), **({"description": own} if own else {}), **({"partial": True} if partial else {})}
    return lib.add_album(AlbumInfo("bedetheque", ident, f"T{ident}", series=series, volume=int(ident), summary=summary, extra=extra))


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "lib.sqlite"
    with Library(path) as lib:
        bare, old = SeriesInfo("bedetheque", "1", "Bare", url=url(1)), SeriesInfo("bedetheque", "2", "Old", summary="Vieux.", url=url(2))
        nothing = SeriesInfo("bedetheque", "3", "Nothing", url=url(3))
        lib.cache_put("bedetheque", "series", url(1), NEW_PAGE.format("La série."))
        lib.cache_put("bedetheque", "series", url(2), NEW_PAGE.format("Autre."))
        lib.cache_put("bedetheque", "series", url(3), "<h1>Nothing</h1>")
        add(lib, "1", bare, None)
        add(lib, "2", bare, "Le tome.", own="Le tome.")
        add(lib, "3", bare, None, partial=True)
        add(lib, "4", old, "Vieux.\n Son texte.", own="Son texte.")
        add(lib, "5", old, "Vieux.")
        lib.edit_album(add(lib, "6", old, "Vieux.\n Son texte.", own="Son texte."), {"summary": "Mien.\n Son texte."})
        lib.edit_album(add(lib, "7", bare, None), {"summary": None})
        add(lib, "8", nothing, None)
        add(lib, "9", bare, None, read=False)
        add(lib, "10", old, "Des tags du fichier.", own="Son texte.")
        lib.delete_meta(SUMMARIES_FILLED)  # as an older bdnex left it
    return path


def state(lib):
    return ({r["source_id"]: r["summary"] for r in lib.conn.execute("SELECT source_id, summary FROM series")},
            {r["source_id"]: r["summary"] for r in lib.conn.execute("SELECT source_id, summary FROM albums")})


def test_only_what_misses_the_right_text_is_put_right(db):
    with Library(db) as lib:
        series, albums = state(lib)
        assert lib.get_meta(SUMMARIES_FILLED)
    assert series == {"1": "La série.", "2": "Vieux.", "3": None}
    assert albums == {"1": "La série.", "2": "Le tome.", "3": None, "4": "Son texte.", "5": "Vieux.", "6": "Mien.\n Son texte.",
                      "7": None, "8": None, "9": None, "10": "Des tags du fichier."}


def test_an_album_that_was_right_does_not_ask_to_be_written_again(db):
    with sqlite3.connect(db) as con:
        con.execute("UPDATE albums SET changed_at = NULL")
    with Library(db) as lib:
        changed = {r["source_id"] for r in lib.conn.execute("SELECT source_id FROM albums WHERE changed_at IS NOT NULL")}
    assert "4" in changed and not changed & {"5", "6", "8", "10"}


def test_it_runs_once_and_never_for_a_new_library(db, tmp_path, monkeypatch):
    with Library(db):
        pass
    monkeypatch.setattr(Library, "_fill_series_summaries", lambda self: pytest.fail("again"))
    for path in (db, tmp_path / "new.sqlite"):
        for _ in range(2):
            with Library(path):
                pass


def test_a_read_only_open_changes_nothing(db):
    with Library(db, readonly=True) as lib:
        assert lib.get_meta(SUMMARIES_FILLED) is None and state(lib)[0]["1"] is None


def test_a_repair_that_fails_leaves_everything_as_it_was_and_is_tried_again(db, monkeypatch):
    real = Library.set_meta

    def full(self, key, value=None):
        raise sqlite3.OperationalError("database or disk is full")
    monkeypatch.setattr(Library, "set_meta", full)
    with Library(db) as lib:  # it opens all the same
        assert state(lib)[0]["1"] is None and state(lib)[1]["4"] == "Vieux.\n Son texte."
    monkeypatch.setattr(Library, "set_meta", real)
    with Library(db) as lib:
        assert state(lib)[0]["1"] == "La série."
