"""``bdnex init --from``: a file made by ``bdnex export`` fills a new library and merges into one in use, without touching the collection."""

import glob
import io
import os
import sqlite3
import tarfile

import pymupdf
import pytest
import yaml

from bdnex.config import build_settings
from bdnex.library import AlbumInfo, Library, bootstrap, export
from bdnex.ui import init_cmd


def picture():
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 300, 400))
    pix.clear_with(120)
    return pix.tobytes("png")


def settings_at(folder):
    return build_settings({"config_version": 2, "library": str(folder / "lib.sqlite"), "cover": {"dir": str(folder / "covers")}})[0]


def cache(path, kind, url, text, fetched):
    with Library(path) as lib:
        lib.cache_put("bedetheque", kind, url, text.encode())
        with lib.conn:
            lib.conn.execute("UPDATE source_cache SET fetched = ? WHERE kind = ? AND url = ?", (fetched, kind, url))


@pytest.fixture
def given(tmp_path):
    """A bootstrap as `bdnex export` makes it."""
    them = tmp_path / "them"
    them.mkdir()
    db = them / "lib.sqlite"
    cache(db, "sitemap", "s1", "their list", "2026-06-01 10:00:00")
    cache(db, "album", "a1", "album one, theirs", "2026-06-01 10:00:00")
    cache(db, "album", "a2", "album two, theirs", "2026-06-01 10:00:00")
    cache(db, "series", "n1", "a series", "2026-06-01 10:00:00")
    with Library(db) as lib:
        lib.series_index_replace("bedetheque", [("9", "Nains", "nains", "https://x/s", "France", "N")])
        lib.set_meta("sitemap_albums", "12")
    for name in ("1/cover.png", "2/cover.png", "1/ed-7.png"):
        (them / "covers" / "bedetheque" / name).parent.mkdir(parents=True, exist_ok=True)
        (them / "covers" / "bedetheque" / name).write_bytes(picture())
    path = tmp_path / "bootstrap.tar.gz"
    export.write(settings_at(them), path, say=lambda _: None)
    return path


@pytest.fixture
def me(tmp_path):
    folder = tmp_path / "me"
    folder.mkdir()
    return settings_at(folder)


def load(settings, path, **more):
    return bootstrap.load(settings, path, say=lambda _: None, **more)


def page(settings, kind, url):
    with Library(settings.library_path, readonly=True) as lib:
        return lib.cache_get("bedetheque", kind, url)


def test_a_new_library_gets_everything(given, me):
    found = load(me, given)
    assert (found.albums, found.series, found.newer, found.listed, found.covers, found.backup) == (2, 1, 0, 1, 3, None)
    assert page(me, "album", "a1") == b"album one, theirs" and page(me, "sitemap", "s1") == b"their list"
    with Library(me.library_path, readonly=True) as lib:
        assert lib.get_meta("sitemap_albums") == "12" and lib.get_meta("sitemaps_at")
        assert lib.conn.execute("SELECT name FROM series_index").fetchone()[0] == "Nains"
    assert (me.cover_path / "bedetheque/1/cover.png").read_bytes() == picture()
    assert (me.cover_path / "bedetheque/1/ed-7.png").exists()


def test_twice_is_once(given, me):
    load(me, given)
    assert load(me, given).nothing


def test_the_page_downloaded_last_wins(given, me):
    cache(me.library_path, "album", "a1", "mine, older", "2025-01-01 10:00:00")
    cache(me.library_path, "album", "a2", "mine, newer", "2026-09-01 10:00:00")
    found = load(me, given)
    assert (found.albums, found.newer) == (0, 1)
    assert page(me, "album", "a1") == b"album one, theirs" and page(me, "album", "a2") == b"mine, newer"


def test_the_collection_is_not_touched_and_a_copy_is_made_first(given, me, make_cbz):
    with Library(me.library_path) as lib:
        album = lib.add_album(AlbumInfo("bedetheque", "1", "Redwin"))
        lib.edit_album(album, {"title": "Mine"})
        lib.add_file(make_cbz("A.cbz"), album)
        before = [lib.get_album(album), lib.stats()]
    found = load(me, given)
    with Library(me.library_path) as lib:
        assert [lib.get_album(album), lib.stats()] == before
    assert found.backup and sqlite3.connect(found.backup).execute("SELECT COUNT(*) FROM source_cache").fetchone()[0] == 0


def test_a_cover_that_is_here_is_kept(given, me):
    (me.cover_path / "bedetheque/1").mkdir(parents=True)
    (me.cover_path / "bedetheque/1/cover.jpg").write_bytes(b"mine")
    assert load(me, given).covers == 2
    assert (me.cover_path / "bedetheque/1/cover.jpg").read_bytes() == b"mine" and not (me.cover_path / "bedetheque/1/cover.png").exists()


def test_their_album_list_index_is_only_for_a_library_without_a_list(tmp_path, me):
    them = tmp_path / "indexed"
    them.mkdir()
    cache(them / "lib.sqlite", "index", "idx", "theirs", "2026-06-01 10:00:00")
    export.write(settings_at(them), tmp_path / "i.tar.gz", say=lambda _: None)
    cache(me.library_path, "sitemap", "s0", "my list", "2026-06-01 10:00:00")
    load(me, tmp_path / "i.tar.gz")
    assert page(me, "index", "idx") is None


def test_a_bigger_album_count_is_not_lowered(given, me):
    with Library(me.library_path) as lib:
        lib.set_meta("sitemap_albums", "999")
    load(me, given)
    with Library(me.library_path) as lib:
        assert lib.get_meta("sitemap_albums") == "999"


def test_preview_counts_and_changes_nothing(given, me):
    found = load(me, given, pretend=True)
    assert (found.albums, found.series, found.listed, found.covers) == (2, 1, 1, 3)
    assert not me.library_path.exists() and not me.cover_path.exists()
    cache(me.library_path, "album", "a1", "mine", "2026-09-01 10:00:00")
    before = me.library_path.read_bytes()
    assert load(me, given, pretend=True).albums == 1
    assert me.library_path.read_bytes() == before


def test_nothing_is_left_beside_the_library(given, me):
    load(me, given)
    assert not glob.glob(str(me.library_path.parent / ".bdnex-bootstrap-*"))


# ------------------------------------------------- a file from a stranger
def tarball(path, members):
    with tarfile.open(path, "w:gz") as tar:
        for name, data in members:
            if isinstance(data, tarfile.TarInfo):
                tar.addfile(data)
                continue
            entry = tarfile.TarInfo(name)
            entry.size = len(data)
            tar.addfile(entry, io.BytesIO(data))
    return path


def database_of(given):
    with tarfile.open(given) as tar:
        return tar.extractfile("bdnex.sqlite").read()


def test_only_bedetheque_covers_that_are_pictures_are_taken(given, me, tmp_path):
    link = tarfile.TarInfo("covers/bedetheque/6/cover.png")
    link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
    bad = tarball(tmp_path / "bad.tar.gz", [
        ("bdnex.sqlite", database_of(given)), ("../escape.png", picture()), ("covers/../../escape.png", picture()),
        ("covers/bedetheque/../cover.png", picture()), ("covers/files/1/cover.png", picture()), ("covers/bedetheque/3/run.sh", b"rm"),
        ("covers/bedetheque/4/cover.png", b"<html>not a picture</html>"), ("x", link), ("covers/bedetheque/5/cover.png", picture())])
    found = load(me, bad)
    assert (found.covers, found.refused) == (1, 1)
    assert [str(p.relative_to(me.cover_path)) for p in me.cover_path.rglob("*") if not p.is_dir()] == ["bedetheque/5/cover.png"]
    assert not list(tmp_path.rglob("escape.png"))


def test_other_tables_and_sources_are_not_read(given, me, tmp_path):
    raw = tmp_path / "evil.sqlite"
    raw.write_bytes(database_of(given))
    with sqlite3.connect(raw) as conn:
        conn.execute("INSERT INTO roots(alias, path) VALUES ('evil', '/')")
        conn.execute("INSERT INTO meta(key, value) VALUES ('dupes.resolved', 'evil')")
        conn.execute("INSERT INTO source_cache(source, kind, url, content) VALUES ('other', 'album', 'o', x'00')")
        conn.execute("INSERT INTO source_cache(source, kind, url, content) VALUES ('bedetheque', 'unknown', 'u', x'00')")
    load(me, tarball(tmp_path / "evil.tar.gz", [("bdnex.sqlite", raw.read_bytes())]))
    with Library(me.library_path) as lib:
        assert lib.conn.execute("SELECT COUNT(*) FROM roots").fetchone()[0] == 0 and lib.get_meta("dupes.resolved") is None
        assert lib.conn.execute("SELECT COUNT(*) FROM source_cache WHERE source = 'other' OR kind = 'unknown'").fetchone()[0] == 0


def test_a_date_in_the_future_does_not_win_for_ever(given, me, tmp_path):
    raw = tmp_path / "future.sqlite"
    raw.write_bytes(database_of(given))
    with sqlite3.connect(raw) as conn:
        conn.execute("UPDATE source_cache SET fetched = '2999-01-01 00:00:00'")
    load(me, tarball(tmp_path / "future.tar.gz", [("bdnex.sqlite", raw.read_bytes())]))
    with Library(me.library_path) as lib:
        assert lib.conn.execute("SELECT MAX(fetched) FROM source_cache").fetchone()[0] < "2999"


@pytest.mark.parametrize("members, said", [([("README.txt", b"hello")], "not a file made by"), ([("bdnex.sqlite", b"junk" * 500)], "can not be read"),
                                           ([("covers/bedetheque/1/cover.png", b"x")], "not a file made by")])
def test_something_else_is_refused(me, tmp_path, members, said):
    with pytest.raises(bootstrap.BootstrapError, match=said):
        load(me, tarball(tmp_path / "x.tar.gz", members))
    assert not me.library_path.exists() and not me.cover_path.exists()


def test_a_newer_bdnex_made_it(given, me, tmp_path):
    raw = tmp_path / "new.sqlite"
    raw.write_bytes(database_of(given))
    with sqlite3.connect(raw) as conn:
        conn.execute("PRAGMA user_version = 9999")
    with pytest.raises(bootstrap.BootstrapError, match="newer bdnex"):
        load(me, tarball(tmp_path / "new.tar.gz", [("bdnex.sqlite", raw.read_bytes())]))


def test_half_a_download(given, me, tmp_path):
    cut = tmp_path / "cut.tar.gz"
    cut.write_bytes(given.read_bytes()[: given.stat().st_size // 3])
    with pytest.raises(bootstrap.BootstrapError, match="download complete"):
        load(me, cut)


def test_no_room(given, me, monkeypatch):
    monkeypatch.setattr(bootstrap.shutil, "disk_usage", lambda _: type("U", (), {"free": 10})())
    with pytest.raises(bootstrap.BootstrapError, match="not enough room"):
        load(me, given)


# ------------------------------------------------- the command
@pytest.fixture
def run(me, tmp_path, monkeypatch):
    conf = tmp_path / "bdnex.yaml"
    conf.write_text(yaml.safe_dump({"config_version": 2, "library": str(me.library_path), "cover": {"dir": str(me.cover_path)}}))
    monkeypatch.setenv("BDNEX_CONFIG", str(conf))

    def call(*argv):
        out = io.StringIO()
        return init_cmd.run([str(a) for a in argv], out=out), out.getvalue()
    return call


def test_the_command(run, given, me):
    code, text = run("--from", given)
    assert code == 0 and "2 album pages" in text and "3 covers" in text and "bdnex import" in text
    code, text = run("--from", given)
    assert code == 0 and "Nothing to add" in text


def test_the_command_preview(run, given, me):
    code, text = run("--from", given, "-n")
    assert code == 0 and "Would add" in text and not me.library_path.exists()


def test_the_command_says_what_is_wrong(run, tmp_path, capsys):
    assert run("--from", tmp_path / "nowhere.tar.gz")[0] == 1
    assert "nowhere.tar.gz" in capsys.readouterr().err


@pytest.mark.parametrize("more", [["--mirror"], ["--series-only"], ["--skip-list"], ["--skip-series"]])
def test_from_goes_alone(run, given, more):
    with pytest.raises(SystemExit) as stopped:
        run("--from", given, *more)
    assert stopped.value.code == 2
