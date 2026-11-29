import sqlite3

import pytest

from bdnex.library import AlbumInfo, Library, SeriesInfo, SCHEMA_VERSION
from bdnex.library.database import SchemaTooNewError


@pytest.fixture
def lib():
    with Library(":memory:") as library:
        yield library


def nains(**kw):
    base = dict(
        source="bedetheque", source_id="245127", title="Redwin de la Forge",
        series=SeriesInfo("bedetheque", "47467", "Nains", summary="abstract"),
        volume=1, publisher="Soleil Productions", isbn="978-2-302-04644-3",
        year=2015, month=6, day=3, pages=56, language="fr", rating=4.25,
        credits={"Writer": ["Jarry, Nicolas"], "Penciller": ["Goux, Pierre-Denis"],
                 "Colorist": ["Digikore Studios"]},
        genres=["Fantasy"], extra={"Origine": "Europe"})
    base.update(kw)
    return AlbumInfo(**base)


def oneshot():
    return AlbumInfo(source="bedetheque", source_id="999", title="Seul au monde",
                     credits={"Writer": ["Doe, Jane"]})


def test_schema_created_and_versioned(lib):
    assert lib.schema_version == SCHEMA_VERSION
    tables = {r[0] for r in lib.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"files", "albums", "series", "people", "album_credits", "genres",
            "album_genres", "publishers", "source_cache", "import_log"} <= tables


def test_reopen_does_not_remigrate(tmp_path):
    path = tmp_path / "sub" / "lib.sqlite"
    Library(path).close()
    with Library(path) as again:
        assert again.schema_version == SCHEMA_VERSION


def test_newer_schema_refused(tmp_path):
    path = tmp_path / "lib.sqlite"
    Library(path).close()
    conn = sqlite3.connect(path)
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    conn.commit()
    conn.close()
    with pytest.raises(SchemaTooNewError):
        Library(path)


def test_an_older_schema_opened_read_only_names_a_command_that_actually_migrates_it(tmp_path, monkeypatch):
    """A read-only open never migrates (``ls``, ``stats``...): it refuses and says to run a command that writes to the
    library instead. The one it names must really not be read-only itself, or the advice is circular."""
    import io

    import yaml
    from bdnex.library.schema import MIGRATIONS
    from bdnex.ui import review_cmd

    path = tmp_path / "lib.sqlite"
    old = sqlite3.connect(path)
    for statement in MIGRATIONS[:4]:
        old.executescript(statement)
    old.execute("PRAGMA user_version = 4")
    old.commit()
    old.close()
    with pytest.raises(SchemaTooNewError, match=r"run `bdnex` once"):
        Library(path, readonly=True)
    conf = tmp_path / "bdnex.yaml"
    conf.write_text(yaml.safe_dump({"config_version": 2, "library": str(path)}))
    monkeypatch.setenv("BDNEX_CONFIG", str(conf))
    out = io.StringIO()
    assert review_cmd.run([], out=out) == 0 and "Nothing to review" in out.getvalue()  # nothing flagged: it changes nothing else
    with Library(path, readonly=True) as lib:  # no longer refused: the mismatch is gone, with no other side effect
        assert lib.schema_version == SCHEMA_VERSION


def test_add_series_album_roundtrip(lib):
    album_id = lib.add_album(nains())
    album = lib.get_album(album_id)
    assert album["kind"] == "series"
    assert album["series"] == "Nains"
    assert album["publisher"] == "Soleil Productions"
    assert album["volume"] == 1 and album["year"] == 2015
    assert album["credits"]["Writer"] == ["Jarry, Nicolas"]
    assert album["genres"] == ["Fantasy"]
    assert album["extra"] == {"Origine": "Europe"}


def test_oneshot_has_no_series(lib):
    album = lib.get_album(lib.add_album(oneshot()))
    assert album["kind"] == "oneshot"
    assert album["series"] is None


def test_kind_series_constraint_enforced(lib):
    with pytest.raises(sqlite3.IntegrityError):
        lib.conn.execute(
            "INSERT INTO albums(kind, title, source, source_id) VALUES ('series', 't', 's', '1')")


def test_add_album_is_idempotent_and_updates(lib):
    first = lib.add_album(nains())
    second = lib.add_album(nains(title="Redwin", credits={"Writer": ["Someone Else"]}, genres=[]))
    assert first == second
    album = lib.get_album(first)
    assert album["title"] == "Redwin"
    assert album["credits"] == {"Writer": ["Someone Else"]}
    assert album["genres"] == []
    assert lib.stats()["albums"] == 1


def test_shared_people_and_series_are_deduplicated(lib):
    lib.add_album(nains())
    lib.add_album(nains(source_id="245128", title="Tome 2", volume=2))
    assert lib.stats()["series"] == 1
    assert lib.stats()["people"] == 3


def test_find_album(lib):
    album_id = lib.add_album(oneshot())
    assert lib.find_album("bedetheque", "999") == album_id
    assert lib.find_album("bedetheque", "nope") is None


def test_cache_roundtrip_and_clear(lib):
    lib.cache_put("bedetheque", "album", "http://x/1", "héllo")
    assert lib.cache_get("bedetheque", "album", "http://x/1").decode() == "héllo"
    lib.cache_put("bedetheque", "album", "http://x/1", b"new")
    assert lib.cache_get("bedetheque", "album", "http://x/1") == b"new"
    lib.cache_put("bedetheque", "series", "http://x/s", b"s")
    assert lib.cache_clear("bedetheque", "album") == 1
    assert lib.cache_get("bedetheque", "album", "http://x/1") is None
    assert lib.cache_get("bedetheque", "series", "http://x/s") == b"s"
    assert lib.cache_clear("bedetheque") == 1


def test_import_log(lib):
    lib.log_import("/tmp/a.cbz", "skipped", score=0.1)
    lib.log_import("/tmp/a.cbz", "tagged", score=0.9)
    last = lib.last_import("/tmp/a.cbz")
    assert last["outcome"] == "tagged" and last["score"] == 0.9
    assert lib.last_import("/tmp/none.cbz") is None


def test_deleting_album_keeps_file(lib, make_cbz):
    album_id = lib.add_album(oneshot())
    path = make_cbz()
    lib.add_file(path, album_id)
    with lib.conn:
        lib.conn.execute("DELETE FROM albums WHERE id = ?", (album_id,))
    assert lib.get_file(path)["album_id"] is None


def test_an_upgrade_keeps_a_copy_of_the_old_library(tmp_path):
    import sqlite3
    from bdnex.library.schema import MIGRATIONS
    path = tmp_path / "lib.sqlite"
    old = sqlite3.connect(path)
    for statement in MIGRATIONS[:4]:
        old.executescript(statement)
    old.execute("PRAGMA user_version = 4")
    old.execute("INSERT INTO publishers(name) VALUES ('Soleil')")
    old.commit()
    old.close()
    with Library(path) as lib:
        assert lib.schema_version == len(MIGRATIONS)
    copy = sqlite3.connect(tmp_path / "lib.sqlite.bak-v4")
    assert copy.execute("PRAGMA user_version").fetchone()[0] == 4
    assert copy.execute("SELECT name FROM publishers").fetchone()[0] == "Soleil"


def test_a_new_or_current_library_makes_no_backup(tmp_path):
    with Library(tmp_path / "lib.sqlite"):
        pass
    with Library(tmp_path / "lib.sqlite"):
        pass
    assert [p.name for p in tmp_path.iterdir() if ".bak" in p.name] == []


def test_a_read_only_library_can_be_closed_by_another_thread(tmp_path):
    import threading
    with Library(tmp_path / "lib.sqlite"):
        pass
    opened, stay, ready = {}, threading.Event(), threading.Event()

    def open_it():  # stays alive while the other thread closes the library (a finished thread's id can be reused)
        opened["lib"] = Library(tmp_path / "lib.sqlite", readonly=True)
        ready.set()
        stay.wait(5)

    opener = threading.Thread(target=open_it)
    opener.start()
    ready.wait(5)
    failures = []

    def close_it():
        try:
            opened["lib"].close()
        except Exception as err:
            failures.append(err)

    closer = threading.Thread(target=close_it)  # a web request is set up and torn down in different worker threads
    closer.start()
    closer.join()
    stay.set()
    opener.join()
    assert failures == []


def test_one_series_is_deleted_only_when_no_album_refers_to_it(lib):
    from bdnex.library import AlbumInfo, SeriesInfo

    used = lib.add_album(AlbumInfo("bedetheque", "1", "Un", series=SeriesInfo("bedetheque", "s1", "Nains"), volume=1))
    other = lib.add_album(AlbumInfo("bedetheque", "2", "Deux", series=SeriesInfo("bedetheque", "s2", "Elfes"), volume=1))
    first, second = lib.series_id_of(used), lib.series_id_of(other)
    assert first and second and first != second and lib.series_id_of(None) is None and lib.series_id_of(9999) is None
    assert lib.delete_series_if_unused(first) is False  # an album still refers to it
    lib.delete_album_if_unused(used)
    assert lib.delete_series_if_unused(first) is True and lib.delete_series_if_unused(first) is False  # gone, nothing to do twice
    assert lib.delete_series_if_unused(None) is False
    assert lib.series_id_of(other) == second and lib.stats()["series"] == 1  # the other series is left alone


BASE = "https://www.bedetheque.com/BD-Batman-Annee-un-INT-"
OWN = BASE + "Vengeance-Oblige-45144.html"
EDITION = BASE + "d2012-Annee-un-167752.html"


def batman(url):
    return AlbumInfo(source="bedetheque", source_id="45144", title="Vengeance Oblige", url=url, summary="Quand il avait six ans")


def stub():
    return AlbumInfo(source="bedetheque", source_id="167752", title="Batman Annee un INT d2012 Annee un", url=EDITION, extra={"partial": True})


def test_a_page_read_at_another_editions_address_does_not_replace_the_albums_own_address(lib):
    album = lib.add_album(batman(OWN))
    lib.add_album(batman(EDITION))  # the same album, seen through the page of another edition
    assert lib.get_album(album)["url"] == OWN


def test_the_stub_made_from_the_editions_address_is_folded_into_the_real_album(lib, tmp_path):
    made = lib.add_album(stub())
    path = tmp_path / "Batman - Année Un (Digital).cbz"
    path.write_bytes(b"x")
    lib.add_unread_file(path, made)
    lib.set_attr("file", lib.get_file(path)["id"], "checked", f"other:{made}")
    real = lib.add_album(batman(EDITION))  # its page says it is album 45144
    assert lib.find_album("bedetheque", "167752") is None  # the stub is gone
    assert lib.get_file(path)["album_id"] == real  # the file is on the album that holds the data
    assert lib.attrs_of("file", lib.get_file(path)["id"]).get("checked") == f"other:{real}"


def test_the_second_file_of_a_folded_stub_becomes_a_spare_version(lib, tmp_path):
    real = lib.add_album(batman(OWN))
    first, second = tmp_path / "a.cbz", tmp_path / "b.cbz"
    for path in (first, second):
        path.write_bytes(b"x")
    lib.add_unread_file(first, real)
    made = lib.add_album(stub())
    lib.add_unread_file(second, made)
    lib.add_album(batman(EDITION))
    assert lib.get_file(first)["spare"] == 0 and lib.get_file(second)["album_id"] == real and lib.get_file(second)["spare"] == 1


def test_check_fix_repairs_an_album_already_stored_under_another_address(lib, tmp_path):
    from bdnex.library import health

    made = lib.add_album(stub())
    path = tmp_path / "Batman - Année Un (Digital).cbz"
    path.write_bytes(b"x")
    lib.add_unread_file(path, made)
    real = lib.add_album(batman(OWN))
    lib.cache_put("bedetheque", "album", OWN, "<html>")
    with lib.conn:  # what an older version left behind: the album under the edition's address, the file on the stub
        lib.conn.execute("UPDATE albums SET url = ? WHERE id = ?", (EDITION, real))
    assert [r["id"] for r in lib.wrong_album_addresses()] == [real]
    assert lib.repair_album_addresses() == (1, 1)
    assert lib.get_album(real)["url"] == OWN and lib.get_file(path)["album_id"] == real and lib.wrong_album_addresses() == []
    assert lib.repair_album_addresses() == (0, 0)  # nothing left to do
