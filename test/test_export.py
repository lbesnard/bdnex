"""``bdnex export``: what was downloaded goes in the file, nothing about the collection does."""

import io
import sqlite3
import tarfile

import pytest
import yaml

from bdnex.library import AlbumInfo, Library, SeriesInfo
from bdnex.ui import export_cmd
from helpers import ALBUM_URL, FakeWeb
from importer.test_session import Env, make_settings

SECRET = "my-private-thing"


@pytest.fixture
def env(tmp_path, monkeypatch, make_cbz):
    db, covers = tmp_path / "lib.sqlite", tmp_path / "covers"
    conf = tmp_path / "bdnex.yaml"
    conf.write_text(yaml.safe_dump({"config_version": 2, "library": str(db), "collection_path": str(tmp_path / "comics"),
                                    "cover": {"dir": str(covers)}, "comicvine": {"api_key": SECRET}}))
    monkeypatch.setenv("BDNEX_CONFIG", str(conf))
    with Library(db) as lib:
        album = lib.add_album(AlbumInfo("bedetheque", "1", "Redwin", series=SeriesInfo("bedetheque", "s", "Nains"), volume=1,
                                        publisher="Soleil", credits={"Writer": ["Jarry"]}, genres=["Fantasy"]))
        lib.edit_album(album, {"title": SECRET})
        lib.add_file(make_cbz(f"{SECRET}.cbz"), album)
        lib.log_import(make_cbz(f"{SECRET}.cbz"), "tagged")
        for kind in ("sitemap", "index", "letter", "series", "album"):
            lib.cache_put("bedetheque", kind, f"https://x/{kind}", f"the {kind}".encode())
        lib.cache_put("bedetheque", "something-new", "https://x/new", SECRET.encode())
        lib.cache_put("bdgest", "bdgest_top", "https://x/top", SECRET.encode())
        lib.set_meta("sitemap_albums", "12")
        lib.set_meta("dupes.resolved", SECRET)
        with lib.conn:
            lib.conn.execute("INSERT INTO roots(alias, path) VALUES ('downloads', ?)", (f"/{SECRET}",))
            lib.conn.execute("INSERT INTO undo_log(label, ops) VALUES (?, ?)", (SECRET, b"x"))
            lib.conn.execute("INSERT INTO series_index VALUES ('bedetheque', '9', 'Nains', 'nains', 'https://x/s', 'France', 'N')")
            lib.conn.execute("INSERT INTO bdtheque_pages(url, content, fetched) VALUES ('https://x/bdt', 'page', 'today')")
    for name in ("bedetheque/1/cover.jpg", "bedetheque/1/ed-7.png", "bedetheque/1/notes.txt", f"bedetheque/1/{SECRET}.jpg",
                 f"files/{SECRET}.jpg", "comicvine/5/cover.jpg", "bdgest/top.jpg"):
        (covers / name).parent.mkdir(parents=True, exist_ok=True)
        (covers / name).write_bytes(b"picture")
    return tmp_path


def export(*argv):
    out = io.StringIO()
    return export_cmd.run([str(a) for a in argv], out=out), out.getvalue()


def opened(env):
    with tarfile.open(env / "out.tar.gz") as tar:
        tar.extract("bdnex.sqlite", env / "unzipped", filter="data")
    return sqlite3.connect(env / "unzipped" / "bdnex.sqlite")


def test_the_downloads_are_in_it(env):
    code, text = export(env / "out.tar.gz")
    assert code == 0 and "1 album pages, 1 series pages, 2 covers" in text
    opened(env).close()
    with Library(env / "unzipped" / "bdnex.sqlite") as lib:  # it opens as a library
        for kind in ("sitemap", "index", "letter", "series", "album"):
            assert lib.cache_get("bedetheque", kind, f"https://x/{kind}") == f"the {kind}".encode()
        assert lib.get_meta("sitemap_albums") == "12"
        assert lib.conn.execute("SELECT name FROM series_index").fetchone()[0] == "Nains"
        assert lib.conn.execute("SELECT COUNT(*) FROM bdtheque_pages").fetchone()[0] == 1


def test_nothing_else_is(env):
    assert export(env / "out.tar.gz")[0] == 0
    conn = opened(env)
    allowed = {"source_cache", "series_index", "bdtheque_pages", "meta"}
    for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'").fetchall():
        if table not in allowed:
            assert conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0] == 0, table
    assert {r for r in conn.execute("SELECT source, kind FROM source_cache")} == {("bedetheque", k) for k in ("sitemap", "index", "letter", "series", "album")}
    assert {r[0] for r in conn.execute("SELECT key FROM meta")} <= {"paths", "sitemap_albums", "sitemaps_at", "series_summaries_filled"}
    conn.close()
    assert SECRET.encode() not in (env / "unzipped" / "bdnex.sqlite").read_bytes()  # not even in a free page of the file


def test_only_the_downloaded_covers(env):
    assert export(env / "out.tar.gz")[0] == 0
    with tarfile.open(env / "out.tar.gz") as tar:
        assert sorted(tar.getnames()) == ["README.txt", "bdnex.sqlite", "covers/bedetheque/1/cover.jpg", "covers/bedetheque/1/ed-7.png"]


def test_it_does_not_say_who_made_it(env):
    assert export(env / "out.tar.gz")[0] == 0
    with tarfile.open(env / "out.tar.gz") as tar:
        assert {(m.uid, m.gid, m.uname, m.gname) for m in tar.getmembers()} == {(0, 0, "", "")}


def test_without_covers(env):
    assert export(env / "out.tar.gz", "--no-covers")[0] == 0
    with tarfile.open(env / "out.tar.gz") as tar:
        assert sorted(tar.getnames()) == ["README.txt", "bdnex.sqlite"]


def test_the_library_is_not_changed(env):
    before = (env / "lib.sqlite").read_bytes()
    assert export(env / "out.tar.gz")[0] == 0
    assert (env / "lib.sqlite").read_bytes() == before
    assert not list(env.glob(".bdnex-export-*"))


def test_preview_writes_nothing(env):
    code, text = export(env / "out.tar.gz", "-n")
    assert code == 0 and "Would be in" in text and not (env / "out.tar.gz").exists()


def test_a_file_that_exists_is_left_alone(env):
    (env / "out.tar.gz").write_bytes(b"mine")
    code, text = export(env / "out.tar.gz")
    assert code == 1 and "exists already" in text and (env / "out.tar.gz").read_bytes() == b"mine"


def test_it_must_be_a_tar_gz(env):
    assert export(env / "out.sqlite")[0] == 2 and not (env / "out.sqlite").exists()


def test_a_failure_leaves_no_half_file(env, monkeypatch):
    def full(*a, **k):
        raise OSError("no space left")
    monkeypatch.setattr(tarfile.TarFile, "add", full)
    code, text = export(env / "out.tar.gz")
    assert code == 1 and "no space left" in text
    assert not list(env.glob("*.tar.gz*")) and not list(env.glob(".bdnex-export-*"))


def test_someone_elses_import_from_the_export_needs_no_page(tmp_path, make_cbz, monkeypatch):
    web = FakeWeb()
    mine = tmp_path / "mine.sqlite"
    env = Env(web, make_settings(), None)
    env.source.update_sitemaps()
    env.source.album_info = lambda url, recache=False: type(env.source).album_info(env.source, ALBUM_URL, recache)
    assert env.session.run([make_cbz("Nains - T01 - Redwin de la forge.cbz")]).results[0].outcome == "tagged"
    env.lib.backup_to(mine)
    from bdnex.library import export as core

    theirs = tmp_path / "theirs.sqlite"
    core._database(str(mine), str(theirs))
    other = Env(web, make_settings(), None)
    with sqlite3.connect(theirs) as conn:
        conn.backup(other.lib.conn)
    other.source.album_info = lambda url, recache=False: type(other.source).album_info(other.source, ALBUM_URL, recache)
    assert other.lib.stats()["albums"] == 0
    web.calls.clear()
    assert other.session.run([make_cbz("Nains - T01 - Redwin de la forge.cbz")]).results[0].outcome == "tagged"
    assert not [url for url in web.calls if "Couvertures" not in url]
