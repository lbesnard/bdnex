"""The one repair of the series summaries an older bdnex could not read (#593): what it puts right, what it leaves, and that it runs once."""

import io
import sqlite3
import time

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
        before = state(lib)
        assert lib.summaries_to_repair()
        said = lib.repair_series_summaries(apply=False)
        assert state(lib) == before and lib.summaries_to_repair()  # a preview
        assert lib.repair_series_summaries() == said == {"pages": 2, "series": 1, "albums": 2, "done": 1}
        series, albums = state(lib)
        assert not lib.summaries_to_repair()
    assert series == {"1": "La série.", "2": "Vieux.", "3": None}
    assert albums == {"1": "La série.", "2": "Le tome.", "3": None, "4": "Son texte.", "5": "Vieux.", "6": "Mien.\n Son texte.",
                      "7": None, "8": None, "9": None, "10": "Des tags du fichier."}


def test_an_album_that_was_right_does_not_ask_to_be_written_again(db):
    with Library(db) as lib:
        with lib.change():
            lib.conn.execute("UPDATE albums SET changed_at = NULL")
        lib.repair_series_summaries()
        changed = {r["source_id"] for r in lib.conn.execute("SELECT source_id FROM albums WHERE changed_at IS NOT NULL")}
    assert "4" in changed and not changed & {"5", "6", "8", "10"}


def test_a_new_library_has_nothing_to_repair(tmp_path):
    with Library(tmp_path / "new.sqlite") as lib:
        assert not lib.summaries_to_repair()


def test_pages_in_a_layout_it_does_not_know_are_not_marked_done(tmp_path):
    with Library(tmp_path / "lib.sqlite") as lib:
        lib.delete_meta(SUMMARIES_FILLED)
        for n in range(50):
            add(lib, str(n), SeriesInfo("bedetheque", str(n), f"S{n}", url=url(n)), None)
            lib.cache_put("bedetheque", "series", url(n), "<p class='yet-another'>Un texte.</p>")
        assert lib.repair_series_summaries()["done"] == 0 and lib.summaries_to_repair()
        lib.cache_put("bedetheque", "series", url(7), NEW_PAGE.format("Un texte."))
        assert lib.repair_series_summaries()["done"] == 1 and not lib.summaries_to_repair()


def test_a_repair_that_fails_leaves_everything_as_it_was(db, monkeypatch):
    def full(self, key, value=None):
        raise sqlite3.OperationalError("database or disk is full")
    with Library(db) as lib:
        before = state(lib)
        with monkeypatch.context() as patch:
            patch.setattr(Library, "set_meta", full)
            with pytest.raises(sqlite3.OperationalError):
                lib.repair_series_summaries()
        assert state(lib) == before and lib.summaries_to_repair()


# ------------------------------------------------------------------------------------------------ a series of your own, over the site's
def own(lib, name):
    row = lib.conn.execute("SELECT url, summary FROM series WHERE source = 'manual' AND name = ?", (name,)).fetchone()
    return (row["url"], row["summary"]) if row else None


@pytest.fixture
def two(tmp_path):
    """Two series of the site, two albums each."""
    with Library(tmp_path / "two.sqlite") as lib:
        for n in (1, 2):
            lib.cache_put("bedetheque", "series", url(n), NEW_PAGE.format(f"Texte {n}."))
            for ident in (f"{n}1", f"{n}2"):
                add(lib, ident, SeriesInfo("bedetheque", str(n), f"Site {n}", summary=f"Texte {n}.", url=url(n)), None)
        yield lib


def ident_of(lib, source_id):
    return lib.find_album("bedetheque", source_id)


def test_a_series_of_my_own_keeps_the_sites_address_and_summary_under_my_name(two):
    for ident in ("11", "12"):
        two.assign_series(ident_of(two, ident), "Mon nom")
    assert two.get_album(ident_of(two, "11"))["series"] == "Mon nom" and own(two, "Mon nom") == (url(1), "Texte 1.")


def test_the_page_read_again_updates_it_and_my_name_stays(two):
    album = ident_of(two, "11")
    two.assign_series(album, "Mon nom")
    two.cache_put("bedetheque", "series", url(1), NEW_PAGE.format("Texte corrigé."))
    page = AlbumInfo("bedetheque", "11", "T11", series=SeriesInfo("bedetheque", "1", "Site 1", summary="Texte corrigé.", url=url(1)), volume=11, extra={"album_url": "https://x"})
    assert [line for line in two.preview_merge(page) if line.startswith("series")] == ["series summary: 'Texte 1.' -> 'Texte corrigé.'"]
    two.merge_album(page)
    assert two.get_album(album)["series"] == "Mon nom" and own(two, "Mon nom") == (url(1), "Texte corrigé.")
    assert two.preview_merge(page) == []


def test_a_series_of_my_own_that_mixes_two_of_the_site_has_no_one_text(two):
    first, other = ident_of(two, "11"), ident_of(two, "21")
    two.assign_series(first, "Mélange")
    two.assign_series(other, "Mélange")
    assert own(two, "Mélange") == (None, None)
    two.make_oneshot(other)
    assert own(two, "Mélange") == (url(1), "Texte 1.")  # one series again
    two.assign_series(other, "Mélange")  # (a one-shot now: the site's series is remembered)
    assert own(two, "Mélange") == (None, None)
    two.assign_series(other, "Ailleurs")
    assert own(two, "Mélange") == (url(1), "Texte 1.") and own(two, "Ailleurs") == (url(2), "Texte 2.")


def test_of_several_the_one_with_my_name_is_taken(two):
    first, other = ident_of(two, "11"), ident_of(two, "21")
    with two.change():
        two.conn.execute("""UPDATE albums SET extra = json_set(extra, '$."Série"', CASE id WHEN ? THEN 'Mélange' ELSE 'Mélange (Publicitaire)' END)""", (first,))
    for album in (other, first):
        two.assign_series(album, "mélange")
    assert own(two, "mélange") == (url(1), "Texte 1.")


def test_an_album_without_a_number_still_says_its_series(two):
    """bdnex reads it as a one-shot, yet its page names the series (`Le meilleur des années 60`, in `Achille Talon`)."""
    from bdnex.importer.bedetheque.parser import build_album_info

    fields = {"album_url": "https://a/BD-77.html", "Série": "Site 1", "Titre": "Le meilleur"}
    page = build_album_info(fields, url(1))
    assert page.series is None and page.site_series == url(1)
    assert build_album_info({**fields, "Série": "(AUT) Greg"}, url(1)).site_series is None  # a miscellany is no series
    album = two.add_album(page)
    two.assign_series(album, "Mon nom")
    assert own(two, "Mon nom") == (None, None)  # (its page is not stored here)
    two.merge_album(build_album_info(fields, url(1)))
    assert own(two, "Mon nom") == (url(1), "Texte 1.")
    two.cache_put("bedetheque", "album", "https://a/BD-78.html", '<div class="bdt-ah"></div>')
    assert two._site_series_on_page("https://a/BD-78.html") is None  # a page with no album in it


def test_an_import_into_a_series_of_my_own_follows_the_same_rule(two):
    album = two.add_album(AlbumInfo("bedetheque", "99", "T99"))
    two.assign_series(album, "À moi")
    assert own(two, "À moi") == (None, None)  # a one-shot: nothing to take
    two.add_album(AlbumInfo("bedetheque", "99", "T99", series=SeriesInfo("bedetheque", "2", "Site 2", url=url(2)), volume=9))
    assert own(two, "À moi") == (url(2), "Texte 2.")


def test_without_its_page_the_summary_the_library_has_is_kept(two):
    two.cache_delete("bedetheque", "series", url(1))
    two.assign_series(ident_of(two, "11"), "Mon nom")
    two.assign_series(ident_of(two, "12"), "Mon nom")  # the site's series has gone from the library now
    two.assign_series(ident_of(two, "21"), "Mon nom 2")
    assert own(two, "Mon nom") == (url(1), "Texte 1.")


def test_the_repair_finds_the_sites_series_of_an_older_library(two, monkeypatch):
    """An older bdnex did not note it: the album's stored page says it."""
    from bdnex.importer.bedetheque import parser

    monkeypatch.setattr(parser, "parse_album_page", lambda html, address: ({"album_url": address, "Série": "S", "Tome": 1, "Titre": "T"}, html or None))
    for ident, name in (("11", "Un"), ("12", "Deux"), ("21", "Deux")):
        album = ident_of(two, ident)
        two.assign_series(album, name)
        with two.change():
            two.conn.execute("UPDATE albums SET url = ?, extra = json_remove(extra, '$.site_series') WHERE id = ?", (f"https://a/BD-{ident}.html", album))
        two.cache_put("bedetheque", "album", f"https://a/BD-{ident}.html", url(ident[0]))
    with two.change():
        two.conn.execute("UPDATE series SET url = NULL, summary = NULL WHERE source = 'manual'")
    two.delete_meta(SUMMARIES_FILLED)
    said = two.repair_series_summaries(apply=False)
    assert own(two, "Un") == (None, None)  # a preview
    assert two.repair_series_summaries() == said and said["series"] == 1 and said["albums"] == 4
    assert own(two, "Un") == (url(1), "Texte 1.") and own(two, "Deux") == (None, None)
    assert {i: two.get_album(ident_of(two, i))["summary"] for i in ("11", "12", "21")} == {"11": "Texte 1.", "12": "Texte 1.", "21": "Texte 2."}  # each its own site's
    assert two.get_album(ident_of(two, "12"))["extra"]["site_series"] == url(1)


# ------------------------------------------------------------------------------------------------ the command and the server's task
@pytest.fixture
def conf(db, tmp_path, monkeypatch):
    path = tmp_path / "bdnex.yaml"
    path.write_text(f"config_version: 2\nlibrary: {db}\n")
    monkeypatch.setenv("BDNEX_CONFIG", str(path))
    return db


def test_the_command_previews_and_repairs(conf):
    from bdnex.ui import import_cmd

    out = io.StringIO()
    assert import_cmd.run(["--reparse", "--summaries", "-n"], out=out) == 0 and "2 album summaries would be put right" in out.getvalue()
    with Library(conf) as lib:
        assert lib.summaries_to_repair()
    out = io.StringIO()
    assert import_cmd.run(["--reparse", "--summaries"], out=out) == 0
    assert "1 of 2 stored series page(s)" in out.getvalue() and "[2/2]" in out.getvalue()


def test_the_server_queues_it_once_and_the_other_tasks_wait_for_it(conf, monkeypatch):
    pytest.importorskip("fastapi")
    import threading

    from bdnex.api.jobs import Job, JobManager, progress_of
    from bdnex.api.repairs import queue_repairs
    from bdnex.config import load_config

    settings, go = load_config().settings, threading.Event()
    real = Library.repair_series_summaries
    monkeypatch.setattr(Library, "repair_series_summaries", lambda self, **given: go.wait(20) and real(self, **given))
    jobs = JobManager(settings)
    assert queue_repairs(settings, jobs)
    later = [jobs.submit("An edit", lambda log: None), jobs.start("komga-show", queue=True), jobs._enqueue(Job(0, "x", "On the site", [], lane="site"), lambda log: 0)]  # (two lanes)
    time.sleep(0.2)
    repair = next(job for job in jobs.jobs.values() if job.command == "series-summaries")
    assert repair.status == "running" and [job.status for job in later] == ["queued"] * 3
    go.set()
    deadline = time.time() + 20
    while any(job.status in ("queued", "running") for job in jobs.jobs.values()) and time.time() < deadline:
        time.sleep(0.05)
    assert repair.status == "done" and progress_of(repair) == "2/2"
    with Library(conf, readonly=True) as lib:
        assert state(lib)[0]["1"] == "La série."
    assert not queue_repairs(settings, jobs)  # the next start


def test_a_read_only_server_does_not_repair(conf):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from bdnex.api.app import create_app
    from bdnex.config import load_config

    with TestClient(create_app(load_config().settings, allow_changes=False)):  # (`with`: its startup runs)
        pass
    with Library(conf, readonly=True) as lib:
        assert lib.summaries_to_repair()
