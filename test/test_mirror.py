"""`bdnex mirror`: the album list says what exists, the library what is here; the rest is fetched, with its series page and cover."""

import io

import pytest
import yaml

from bdnex.config import load_config
from bdnex.importer import mirror
from bdnex.importer.bedetheque import Bedetheque
from bdnex.library import Library
from bdnex.ui import init_cmd
from helpers import FakeWeb


@pytest.fixture
def world(tmp_path, monkeypatch):
    conf = tmp_path / "bdnex.yaml"
    conf.write_text(yaml.safe_dump({"config_version": 2, "library": str(tmp_path / "lib.sqlite")}))
    monkeypatch.setenv("BDNEX_CONFIG", str(conf))
    web = FakeWeb()
    library = Library(tmp_path / "lib.sqlite")
    source = Bedetheque(library, fetch=web, sleep=lambda s: None, parallel=2)
    source.update_sitemaps()
    yield web, library, source, load_config().settings
    library.close()


def only_redwin(found):
    return [c for c in found.to_fetch if c.source_id == "245127"]


def test_the_plan_says_what_the_list_has_and_the_library_lacks(world):
    web, library, source, settings = world
    found = mirror.plan(source, library)
    assert found.in_list > 1 and found.complete == 0 and len(found.missing) == found.in_list and not found.unread
    assert [c.source_id for c in found.missing].count("245127") == 1


def test_a_run_stores_the_album_its_series_and_its_cover_and_a_second_run_finds_nothing_left(world):
    web, library, source, settings = world
    wanted = only_redwin(mirror.plan(source, library))
    result = mirror.Mirror(source, library, settings, workers=2).run(wanted)
    assert result.albums == 1 and result.covers == 1 and not result.failed and not result.stopped
    album = library.get_album(library.find_album("bedetheque", "245127"))
    assert album["title"] == "Redwin de la Forge" and album["extra"].get("partial") is not True and album["cover_file"]
    assert library.cache_get("bedetheque", "series", next(u for u in web.calls if "serie-" in u))  # the series page is kept too
    again = mirror.plan(source, library)
    assert again.complete == 1 and all(c.source_id != "245127" for c in again.to_fetch) and not again.no_cover


def test_pages_are_stored_compressed_and_read_back_whole(tmp_path):
    with Library(tmp_path / "l.sqlite") as library:
        html = "<html>" + "<p>Les 40 commandements</p>" * 500 + "</html>"
        library.cache_put("bedetheque", "album", "u", html)
        stored = library.conn.execute("SELECT content FROM source_cache").fetchone()[0]
        assert len(stored) < len(html) / 5 and library.cache_get("bedetheque", "album", "u") == html.encode()
        library.conn.execute("INSERT INTO source_cache(source, kind, url, content) VALUES ('bedetheque','album','old',?)", (b"<html>old</html>",))
        assert library.cache_get("bedetheque", "album", "old") == b"<html>old</html>"  # a page stored before: still readable
        library.cache_put("bedetheque", "sitemap", "s", "<urlset/>")
        assert library.conn.execute("SELECT content FROM source_cache WHERE kind='sitemap'").fetchone()[0] == b"<urlset/>"


def test_failures_in_a_row_stop_the_run_and_say_why(world):
    web, library, source, settings = world
    wanted = [c for c in mirror.plan(source, library).missing if c.source_id != "245127"][:25]  # the fake web has no page for them
    result = mirror.Mirror(source, library, settings, workers=2).run(wanted)
    assert result.stopped and "failures in a row" in result.stopped and result.albums == 0 and result.left > 0


def test_the_preview_counts_and_fetches_nothing(world, capsys):
    web, library, source, settings = world
    library.close()
    before = len(web.calls)
    out = io.StringIO()
    assert init_cmd.run(["--mirror", "-n"], out=out, bar_stream=io.StringIO()) == 0
    assert "Album list" in out.getvalue() and "To do" in out.getvalue()
    assert len(web.calls) == before


def test_an_album_only_matched_is_fetched_too_and_a_missing_cover_alone_is_found(world):
    web, library, source, settings = world
    candidate = only_redwin(mirror.plan(source, library))[0]
    library.add_album(source.partial_info(candidate))  # what an import without --fetch leaves: the page is not read
    found = mirror.plan(source, library)
    assert [c.source_id for c in found.unread] == ["245127"] and "245127" not in [c.source_id for c in found.missing]
    mirror.Mirror(source, library, settings, workers=1, with_covers=False).run(found.unread)
    after = mirror.plan(source, library)
    assert not after.unread and [sid for sid, _ in after.no_cover] == ["245127"]  # read, but no cover saved (--no-covers)
    result = mirror.Mirror(source, library, settings, workers=1).run([], after.no_cover)
    assert result.covers == 1 and not mirror.plan(source, library).no_cover


def test_upgrading_from_v10_keeps_a_copy_and_compresses_the_pages_stored_before(tmp_path, capsys):
    import glob
    import sqlite3

    from bdnex.library import SCHEMA_VERSION
    from bdnex.library.schema import MIGRATIONS

    path = tmp_path / "lib.sqlite"
    html = b"<html>" + b"<p>Les 40 commandements</p>" * 800 + b"</html>"
    conn = sqlite3.connect(path)  # a library as bdnex v10 left it: the pages are plain
    for number, script in enumerate(MIGRATIONS[:10], start=1):
        conn.executescript(script)
    conn.execute("PRAGMA user_version = 10")
    for n in range(5):
        conn.execute("INSERT INTO source_cache(source, kind, url, content) VALUES ('bedetheque', 'album', ?, ?)", (f"u{n}", html))
    conn.execute("INSERT INTO source_cache(source, kind, url, content) VALUES ('bedetheque', 'sitemap', 's', ?)", (b"<urlset/>",))
    conn.commit()
    conn.close()
    with Library(path) as library:
        assert library.schema_version == SCHEMA_VERSION
        stored = library.conn.execute("SELECT LENGTH(content) FROM source_cache WHERE kind = 'album'").fetchall()
        assert all(size < len(html) / 5 for (size,) in stored) and library.cache_get("bedetheque", "album", "u3") == html
        assert library.conn.execute("SELECT content FROM source_cache WHERE kind = 'sitemap'").fetchone()[0] == b"<urlset/>"
    assert glob.glob(f"{path}.bak-v10")  # the copy the upgrade keeps (plain pages inside)
    assert "compressing the 5 stored pages" in capsys.readouterr().err


def test_the_mirror_options_need_mirror_and_a_script_must_say_yes(world, capsys, monkeypatch):
    import sys

    with pytest.raises(SystemExit):
        init_cmd.run(["--limit", "5"], out=io.StringIO())
    assert "only for `bdnex init --mirror`" in capsys.readouterr().err
    monkeypatch.setattr(sys, "stdin", io.StringIO())  # no terminal to ask on
    with pytest.raises(SystemExit):
        init_cmd.run(["--mirror", "--skip-list"], out=io.StringIO())
    assert "add --yes" in capsys.readouterr().err


def test_the_old_names_still_work_and_say_what_they_became():
    from bdnex.ui.commands import RENAMED

    assert RENAMED["fields"](["x"]) == ["ls", "--fields", "x"]
    assert RENAMED["mirror"](["-n", "--limit", "5"])[:2] == ["init", "--mirror"] and "--yes" in RENAMED["mirror"]([])


# ---- the parsed album list is kept in the library
def test_the_parsed_album_list_is_kept_and_read_back_without_parsing_the_sitemaps(world, monkeypatch, tmp_path):
    from bdnex.importer.bedetheque import sitemap

    web, library, source, settings = world
    first = list(source.catalogue())  # parsed, then stored
    assert first and library.cache_get("bedetheque", "index", "sitemaps") is not None
    again = Bedetheque(library, fetch=web, sleep=lambda s: None)
    monkeypatch.setattr(sitemap, "parse_sitemap", lambda content: (_ for _ in ()).throw(AssertionError("the sitemaps were parsed again")))
    assert again.catalogue() == first  # the same candidates: address, name, volume


def test_a_sitemap_fetched_again_makes_the_stored_list_stale_and_a_damaged_one_is_ignored(world):
    web, library, source, settings = world
    first = list(source.catalogue())
    stored = library.cache_get("bedetheque", "index", "sitemaps")
    library.conn.execute("UPDATE source_cache SET content = content || x'20' WHERE kind = 'sitemap' AND rowid = (SELECT MIN(rowid) FROM source_cache WHERE kind = 'sitemap')")
    library.conn.commit()  # another size: the signature changes
    assert Bedetheque(library, fetch=web, sleep=lambda s: None).catalogue() == first  # parsed again, same albums
    assert library.cache_get("bedetheque", "index", "sitemaps") != stored  # and stored again for the new sitemaps
    library.cache_put("bedetheque", "index", "sitemaps", b"not a stored list")
    assert Bedetheque(library, fetch=web, sleep=lambda s: None).catalogue() == first


def test_a_read_only_library_reads_the_list_and_keeps_nothing(world, tmp_path):
    web, library, source, settings = world
    library.conn.execute("DELETE FROM source_cache WHERE kind = 'index'")
    library.conn.commit()
    library.close()
    with Library(tmp_path / "lib.sqlite", readonly=True) as reader:
        assert len(Bedetheque(reader, fetch=web, sleep=lambda s: None).catalogue()) > 1  # no error, only no speed-up


# ------------------------------------------------------------------ the command's own words and answers (mirror_cmd.mirror_albums)
def mirror_args(*argv):
    import argparse

    from bdnex.ui import mirror_cmd

    parser = argparse.ArgumentParser()
    parser.add_argument("--mirror", action="store_true")
    mirror_cmd.add_options(parser)
    return parser.parse_args(["--mirror", *argv])


def test_no_album_list_is_said_and_nothing_is_fetched(tmp_path, monkeypatch, capsys):
    from bdnex.ui import mirror_cmd

    conf = tmp_path / "bdnex.yaml"
    conf.write_text(yaml.safe_dump({"config_version": 2, "library": str(tmp_path / "lib.sqlite")}))
    monkeypatch.setenv("BDNEX_CONFIG", str(conf))
    web = FakeWeb()
    with Library(tmp_path / "lib.sqlite") as library:
        source = Bedetheque(library, fetch=web, sleep=lambda s: None)  # update_sitemaps() was never run
        out = io.StringIO()
        assert mirror_cmd.mirror_albums(mirror_args("--yes"), load_config().settings, library, source, out=out, bar_stream=io.StringIO()) == 1
    assert "There is no album list yet" in capsys.readouterr().err and web.calls == [] and out.getvalue() == ""


def test_a_no_to_the_question_fetches_nothing_and_says_so(world):
    from bdnex.ui import mirror_cmd

    web, library, source, settings = world
    before, asked, out = len(web.calls), [], io.StringIO()
    code = mirror_cmd.mirror_albums(mirror_args(), settings, library, source, out=out, bar_stream=io.StringIO(),
                                    ask=lambda question: asked.append(question) or False)
    assert code == 0 and len(web.calls) == before and library.stats()["albums"] == 0
    assert len(asked) == 1 and "album page(s)" in asked[0] and "Nothing fetched." in out.getvalue()


def test_the_estimate_counts_pages_and_covers_and_no_covers_drops_the_covers(world):
    from bdnex.ui import mirror_cmd

    web, library, source, settings = world
    total = mirror.plan(source, library).in_list
    with_covers, without = io.StringIO(), io.StringIO()
    mirror_cmd.mirror_albums(mirror_args("-n"), settings, library, source, out=with_covers)
    mirror_cmd.mirror_albums(mirror_args("-n", "--no-covers"), settings, library, source, out=without)
    assert f"{total:,} album page(s)" in with_covers.getvalue() and f"{total:,} cover(s)" in with_covers.getvalue()
    assert " 0 cover(s)" in without.getvalue() and f"{total:,} album page(s)" in without.getvalue()


def test_covers_only_fetches_no_page_and_a_complete_library_has_nothing_to_do(world):
    from bdnex.ui import mirror_cmd

    web, library, source, settings = world
    out = io.StringIO()
    assert mirror_cmd.mirror_albums(mirror_args("-n", "--covers-only"), settings, library, source, out=out) == 0
    assert " 0 album page(s)" in out.getvalue() and "Nothing to fetch" in out.getvalue()


def test_a_limited_run_says_how_many_it_takes_and_what_failed(world):
    from bdnex.ui import mirror_cmd

    web, library, source, settings = world
    out = io.StringIO()
    mirror_cmd.mirror_albums(mirror_args("--limit", "2", "--no-covers", "--workers", "1"), settings, library, source, out=out, bar_stream=io.StringIO())
    text = out.getvalue()
    assert "This run: the first 2" in text and "Done" in text and "album(s) stored" in text
    assert library.stats()["albums"] <= 2  # (the fake web has the page of one album only: the others are the failures)


def test_a_run_that_fails_and_stops_lists_ten_failures_says_how_many_more_and_exits_1(world, monkeypatch):
    from bdnex.ui import mirror_cmd

    web, library, source, settings = world
    monkeypatch.setattr(mirror, "STOP_AFTER_FAILURES", 15)  # it stops after this many in a row, and requests already on their way may add more: always over ten
    out = io.StringIO()
    code = mirror_cmd.mirror_albums(mirror_args("--no-covers", "--workers", "1"), settings, library, source, out=out, bar_stream=io.StringIO())
    text = out.getvalue()
    assert code == 1  # it stopped on failures: a script must know
    assert text.count("  failed: ") == 10 and "... and " in text and "more (`-vv` says all)" in text
    assert "stopped after 15 failures in a row" in text and "left for the next run" in text


def test_covers_only_and_no_covers_cancel_each_other(capsys):
    import argparse

    from bdnex.ui import mirror_cmd

    parser = argparse.ArgumentParser()
    parser.add_argument("--mirror", action="store_true")
    mirror_cmd.add_options(parser)
    with pytest.raises(SystemExit):
        mirror_cmd.check_options(parser.parse_args(["--mirror", "--covers-only", "--no-covers"]), parser)
    assert "cancel each other" in capsys.readouterr().err
    mirror_cmd.check_options(parser.parse_args(["--mirror", "--covers-only"]), parser)  # either alone is fine
    mirror_cmd.check_options(parser.parse_args(["--mirror", "--no-covers"]), parser)
