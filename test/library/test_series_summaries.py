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
