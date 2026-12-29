"""Finding files by folder, by planned folder, by facet: one join each, indexed."""

import pytest

from bdnex.config import build_settings
from bdnex.library import AlbumInfo, Library, SeriesInfo
from bdnex.library import browse
from bdnex.library.review_batch import CHECKED


@pytest.fixture
def env(tmp_path):
    root = tmp_path / "comics"
    root.mkdir()
    settings = build_settings({"config_version": 2, "collection_path": str(root), "library": str(tmp_path / "l.sqlite"),
                               "paths": {"series": "$category/$series/$series - T$volume:02 - $title"}})[0]
    lib = Library.for_settings(settings)
    nains, naruto = SeriesInfo("b", "n", "Nains"), SeriesInfo("b", "m", "Naruto")
    a1 = lib.add_album(AlbumInfo("b", "1", "Redwin", series=nains, volume=1, language="fr", category="BD", collection="Soleil", publisher="Soleil",
                                 genres=["Fantasy"], credits={"Writer": ["Jarry"]}))
    a2 = lib.add_album(AlbumInfo("b", "2", "Forge", series=nains, volume=2, language="fr", category="BD", genres=["Fantasy", "Humour"]))
    a3 = lib.add_album(AlbumInfo("b", "3", "Naruto 1", series=naruto, volume=1, category="Manga"))
    shot = lib.add_album(AlbumInfo("b", "4", "Maus"))
    files = {}
    for name, album, spare in (("Series/Nains/1.cbz", a1, 0), ("Series/Nains/2.cbz", a2, 0), ("Series/Nains/2 bis.cbz", a2, 1),
                               ("Manga/Naruto/1.cbz", a3, 0), ("OneShot/Maus.cbz", shot, 0), ("OneShot/loose.cbz", None, 0)):
        with lib.conn:
            files[name] = lib.conn.execute("INSERT INTO files(path, album_id, md5, size, format, spare) VALUES (?, ?, 'm', 1, 'cbz', ?)",
                                           (name, album, spare)).lastrowid
    lib.set_attr("file", files["Series/Nains/1.cbz"], CHECKED, "keep")
    with lib.conn:
        lib.conn.execute("INSERT INTO import_log(path, outcome, score, album_id) VALUES ('Series/Nains/1.cbz', 'tagged', 95.0, ?)", (a1,))
    lib.set_relation(shot, a1, "version")
    with lib.conn:
        lib.conn.execute("UPDATE files SET review = 'doubtful' WHERE id = ?", (files["Manga/Naruto/1.cbz"],))
    return settings, lib, files


def names(batch):
    return [r.path.split("comics/", 1)[1] for r in batch]


def test_a_folder_gives_everything_below_it_and_nothing_of_a_sibling(env):
    settings, lib, files = env
    assert names(browse.rows_for_many(lib, settings, [("folder", "Series")])) == ["Series/Nains/1.cbz", "Series/Nains/2 bis.cbz", "Series/Nains/2.cbz"]
    assert names(browse.rows_for_many(lib, settings, [("folder", "Series/Nains")])) == ["Series/Nains/1.cbz", "Series/Nains/2 bis.cbz", "Series/Nains/2.cbz"]
    assert len(browse.rows_for_many(lib, settings, [("folder", "")])) == 6
    assert browse.rows_for_many(lib, settings, [("folder", "Series/Nai")]) == []  # a folder is not a prefix of a name
    got = browse.rows_for_many(lib, settings, [("folder", "Series/Nains")], limit=2)
    assert len(got) == 2 and got.total == 3


def test_the_rows_say_what_each_file_is(env):
    settings, lib, files = env
    first, bis, second = browse.rows_for_many(lib, settings, [("folder", "Series/Nains")])
    assert first.album == "Nains - T01 - Redwin" and (first.album_kind, first.volume, first.category) == ("series", 1, "BD")
    assert first.previous == "keep" and first.kind == "ok" and bis.spare and bis.album_id == second.album_id
    loose = browse.rows_for_many(lib, settings, [("folder", "OneShot")])
    assert sorted((r.album or "", r.kind) for r in loose) == [("", "unmatched"), ("Maus", "ok")]  # no score: you chose it (manual), nothing against
    manga = browse.rows_for_many(lib, settings, [("folder", "Manga")])[0]
    assert manga.kind == "unconfirmed" and manga.link == "doubtful" and first.link == "auto matched" and second.link == "manual"


@pytest.mark.parametrize("group,value,expected", [
    ("Colour", "green", 1), ("Colour", "cyan", 3), ("Colour", "orange", 0), ("Colour", "red", 2),
    ("Link", "auto matched", 1), ("Link", "medium match", 0), ("Link", "doubtful", 1), ("Link", "no album", 1), ("Link", "manual", 3),
    ("Review", "confirmed", 1), ("Review", "not confirmed", 5), ("Review", "no album online", 0),
    ("Other", "duplicates", 2), ("Other", "versions", 1), ("Other", "damaged", 0),
    ("Kind", "series", 4), ("Kind", "oneshot", 1), ("Category", "BD", 3),
    ("Category", browse.NONE, 1), ("Collection", "Soleil", 1), ("Genre", "Fantasy", 3), ("Genre", "Humour", 2), ("Author", "Jarry", 1),
    ("Series", "Nains", 3), ("Publisher", "Soleil", 1), ("Format", "cbz", 6), ("Language", "fr", 3)])
def test_a_facet_finds_its_files(env, group, value, expected):
    settings, lib, files = env
    got = browse.rows_for_many(lib, settings, [("facet", (group, value))])
    assert got.total == expected == len(got)


def test_the_facets_list_their_values_with_the_number_of_files(env):
    settings, lib, files = env
    found = browse.facets(lib)
    assert dict(found["Review"]) == {"confirmed": 1, "not confirmed": 5, "no album online": 0} and dict(found["Genre"]) == {"Fantasy": 3, "Humour": 2}
    assert dict(found["Colour"]) == {"green": 1, "cyan": 3, "orange": 0, "red": 2} and dict(found["Link"])["auto matched"] == 1
    assert dict(found["Category"]) == {"BD": 3, "Manga": 1, browse.NONE: 1} and dict(found["Series"]) == {"Nains": 3, "Naruto": 1}
    assert set(found) == set(browse.GROUPS) - {"Read"}  # (Read is only there when Komga has said what was read)


def test_the_plan_says_where_a_move_would_put_each_file_and_its_files_can_be_listed(env):
    settings, lib, files = env
    planned = browse.plan(lib, settings)
    assert planned[files["Series/Nains/1.cbz"]] == "BD/Nains/Nains - T01 - Redwin.cbz"
    assert planned[files["Series/Nains/2 bis.cbz"]].startswith("BD/Nains/_versions/")  # a spare version
    assert files["OneShot/loose.cbz"] not in planned  # no album: nowhere to go
    got = browse.rows_for_many(lib, settings, [("planned", "BD")], planned)
    spare = planned[files["Series/Nains/2 bis.cbz"]]  # in the same folder's tree as its album
    assert sorted(r.dest for r in got) == sorted(["BD/Nains/Nains - T01 - Redwin.cbz", "BD/Nains/Nains - T02 - Forge.cbz", spare]) and got.total == 3
    assert browse.plan(lib, settings, only={lib.get_file(settings.require_collection() / "Manga/Naruto/1.cbz")["album_id"]}).keys() == {files["Manga/Naruto/1.cbz"]}


def test_several_selections_are_alternatives_inside_a_kind_and_go_together_across_kinds(env):
    settings, lib, files = env
    both = browse.rows_for_many(lib, settings, [("folder", "Series/Nains"), ("folder", "Manga")])
    assert both.total == 4 and len(both) == 4  # two folders: the files of either
    genres = browse.rows_for_many(lib, settings, [("facet", ("Genre", "Fantasy")), ("facet", ("Genre", "Humour"))])
    assert genres.total == 3  # one group: either value
    narrowed = browse.rows_for_many(lib, settings, [("folder", "Series"), ("facet", ("Review", "not confirmed"))])
    assert narrowed.total == 2  # the folder AND the state: Nains 2 and its bis (1.cbz is reviewed)
    planned = browse.plan(lib, settings)
    mixed = browse.rows_for_many(lib, settings, [("planned", "BD"), ("facet", ("Review", "not confirmed"))], planned)
    assert sorted(r.dest for r in mixed) == sorted(["BD/Nains/Nains - T02 - Forge.cbz", planned[files["Series/Nains/2 bis.cbz"]]]) and mixed.total == 2


def test_a_plan_stops_when_asked_so_that_quitting_the_screen_does_not_wait_for_all_of_it(env):
    settings, lib, files = env
    asked = []

    def stop():
        asked.append(1)
        return True

    with pytest.raises(browse.Stopped):
        browse.plan(lib, settings, stop=stop)
    assert asked  # asked, and it stopped at once


def test_a_listed_file_shows_its_size_with_its_format_and_pages(env):
    settings, lib, files = env
    lib.conn.execute("UPDATE files SET size = 3 * 1024 * 1024, page_count = 413 WHERE id = ?", (files["Series/Nains/1.cbz"],))
    lib.conn.commit()
    rows = browse.rows_for_many(lib, settings, [("folder", "Series/Nains")])
    row = next(r for r in rows if r.file_id == files["Series/Nains/1.cbz"])
    assert "413 pages" in row.facts and "3.0 MiB" in row.facts


def test_the_added_filter_lists_the_files_put_in_the_library_recently(env):
    settings, lib, files = env
    with lib.conn:  # two files that came in earlier: ten days ago, and two months ago
        lib.conn.execute("UPDATE files SET added = datetime('now', '-10 days') WHERE id = ?", (files["OneShot/Maus.cbz"],))
        lib.conn.execute("UPDATE files SET added = datetime('now', '-60 days') WHERE id = ?", (files["OneShot/loose.cbz"],))
    assert dict(browse.facets(lib)["Added"]) == {"last day": 4, "last 7 days": 4, "last 30 days": 5}
    got = browse.rows_for_many(lib, settings, [("facet", ("Added", "last 30 days"))])
    assert got.total == 5 and all(row.path != "OneShot/loose.cbz" for row in got)


def test_the_facets_of_a_window_count_only_the_files_an_import_took_from_a_folder(env):
    """The Imports page is about the inbox: a file that merely came into the library (all of them did, recently) or was tagged from outside a source is not in it."""
    settings, lib, files = env
    whole = browse.facets(lib)
    nains = lib.file_by_id(files["Series/Nains/1.cbz"])
    with lib.conn:
        lib.conn.execute("INSERT INTO import_log(path, outcome, score, album_id) VALUES ('@inbox/1.cbz', 'tagged', 95, ?)", (nains["album_id"],))  # from a source: counts
        lib.conn.execute("INSERT INTO import_log(path, outcome, score, album_id) VALUES ('some/where/else.cbz', 'tagged', 95, ?)",
                         (lib.file_by_id(next(i for k, i in files.items() if i != files["Series/Nains/1.cbz"]))["album_id"],))  # not from a source: does not
    fresh = browse.facets(lib, scope="last 7 days")
    assert "Added" not in fresh and "Added" in whole
    assert sum(n for _, n in fresh["Format"]) == 1 and sum(n for _, n in fresh["Colour"]) == 1  # one imported file, not the library's six
    assert dict(fresh["Series"]) == {"Nains": 1}
    with lib.conn:
        lib.conn.execute("UPDATE import_log SET at = datetime('now', '-40 days')")
    assert sum(n for _, n in browse.facets(lib, scope="last 30 days")["Format"]) == 0  # it was long ago


def test_the_window_counts_the_files_put_in_the_holding_folder_too(env):
    """Files nothing could be matched to are parked with no album: they came from the inbox as much as the matched ones."""
    settings, lib, files = env
    with lib.conn:
        lib.conn.execute("INSERT INTO files(path, md5, size, format, added) VALUES ('_unsorted/inbox/new.cbz', 'a', 1, 'cbz', datetime('now', '-1 hours'))")
        lib.conn.execute("INSERT INTO files(path, md5, size, format, added) VALUES ('_unsorted/inbox/old.cbz', 'b', 1, 'cbz', datetime('now', '-40 days'))")
        lib.conn.execute("INSERT INTO files(path, md5, size, format, added) VALUES ('other/new.cbz', 'c', 1, 'cbz', datetime('now', '-1 hours'))")
    assert sum(n for _, n in browse.facets(lib, scope="last 7 days|_unsorted")["Format"]) == 1  # the parked one, not the old one, not another folder's
    assert sum(n for _, n in browse.facets(lib, scope="last 7 days")["Format"]) == 0  # (without the folder's name: only imports the log knows)
    assert sum(n for _, n in browse.facets(lib, scope="last 30 days|_unsorted")["Format"]) == 1


def test_a_run_of_the_watch_lists_the_albums_its_import_linked(env):
    settings, lib, files = env
    first = lib.file_by_id(files["Series/Nains/1.cbz"])
    with lib.conn:
        lib.conn.execute("INSERT INTO import_log(path, outcome, score, album_id, at) VALUES ('@inbox/a.cbz', 'tagged', 95, ?, '2026-12-05 22:10:30')", (first["album_id"],))
    import calendar
    import time as _t

    mid = calendar.timegm(_t.strptime("2026-12-05 22:10:30", "%Y-%m-%d %H:%M:%S"))
    assert sum(n for _, n in browse.facets(lib, scope=f"run:{mid - 20}:{mid + 20}")["Format"]) == 1
    assert sum(n for _, n in browse.facets(lib, scope=f"run:{mid + 600}:{mid + 700}")["Format"]) == 0  # another run


def test_a_run_also_lists_what_it_put_in_the_holding_folder(env):
    settings, lib, files = env
    with lib.conn:
        lib.conn.execute("INSERT INTO files(path, md5, size, format, added) VALUES ('_unsorted/inbox/p.cbz', 'p', 1, 'cbz', '2026-12-05 18:35:30')")
    import calendar
    import time as _t

    mid = calendar.timegm(_t.strptime("2026-12-05 18:35:30", "%Y-%m-%d %H:%M:%S"))
    assert sum(n for _, n in browse.facets(lib, scope=f"run:{mid - 20}:{mid + 20}|_unsorted")["Format"]) == 1
    assert sum(n for _, n in browse.facets(lib, scope=f"run:{mid + 600}:{mid + 700}|_unsorted")["Format"]) == 0


def test_a_file_the_template_refuses_says_why_instead_of_an_empty_would_go_to(env):
    from bdnex.library import editions

    settings, lib, files = env
    first = lib.get_file(settings.require_collection() / "Series/Nains/1.cbz")
    other = lib.get_file(settings.require_collection() / "Series/Nains/2 bis.cbz")
    lib.conn.execute("UPDATE albums SET extra = ? WHERE id = ?", ('{"editions": [{"id": "1", "label": "Tome 1", "badge": "EO"}, {"id": "2", "label": "Tome 1 b", "badge": "X"}]}', first["album_id"]))
    lib.conn.execute("UPDATE files SET album_id = ?, spare = 0, edition = '2' WHERE id = ?", (first["album_id"], other["id"]))
    lib.conn.execute("UPDATE files SET edition = '1' WHERE id = ?", (first["id"],))
    lib.conn.commit()
    settings.paths.series = "BD/$series/$series - T$volume:02"  # (no $edition: two editions get one name)
    rows = browse.rows_for_many(lib, settings, [("folder", "Series/Nains")])
    browse.fill_destinations(lib, settings, list(rows))
    refused = [r for r in rows if r.dest_why]
    assert refused and all(not r.dest and "same name" in r.dest_why for r in refused)


def test_the_imports_window_keeps_names_and_times_out_of_its_sql():
    from bdnex.library import browse

    for scope in ("last 7 days|it's _unsorted", "to check|it's _unsorted", "run:1764972000:1764972100|it's _unsorted"):
        sql, params = browse.imported_where(scope)
        assert "it's" not in sql and "it's _unsorted/" in params and sql.count("?") == len(params)
    sql, params = browse.imported_where("run:1764972000:1764972100")
    assert params == [1764971998.0, 1764972102.0] and "1764972000" not in sql


@pytest.fixture
def sized(env):
    """The six files at sizes on and beside the limits: 24.999999, 25, 60, 99.999999, 100 and 700 MB."""
    settings, lib, files = env
    sizes = dict(zip(files, (24_999_999, 25_000_000, 60_000_000, 99_999_999, 100_000_000, 700_000_000)))
    with lib.conn:
        for name, size in sizes.items():
            lib.conn.execute("UPDATE files SET size = ? WHERE id = ?", (size, files[name]))
    return settings, lib, lambda *values: sorted(sizes[name] for name in names(browse.rows_for_many(lib, settings, [("facet", ("Size", v)) for v in values])))


@pytest.mark.parametrize("value,expected", [
    ("under 25 MB", [24_999_999]), ("25 to 50 MB", [25_000_000]), ("50 to 100 MB", [60_000_000, 99_999_999]), ("100 to 200 MB", [100_000_000]),
    ("500 MB and more", [700_000_000]), ("700 MB and more", [700_000_000]), ("under 60 MB", [24_999_999, 25_000_000]), ("60 to 60.5 MB", [60_000_000])])
def test_a_size_is_from_its_lower_limit_up_to_but_not_its_upper_one(sized, value, expected):
    assert sized[2](value) == expected


def test_the_size_ranges_hold_every_file_once_and_two_of_them_are_alternatives(sized):
    settings, lib, sizes_of = sized
    assert browse.facets(lib)["Size"] == [("under 25 MB", 1), ("25 to 50 MB", 1), ("50 to 100 MB", 2), ("100 to 200 MB", 1), ("200 to 500 MB", 0), ("500 MB and more", 1)]
    assert sizes_of("under 25 MB", "500 MB and more") == [24_999_999, 700_000_000]


@pytest.mark.parametrize("value", ["", "big", "50 to 25 MB", "25 to 25 MB", "under MB", "under -1 MB", "25 to 50", "under 25 MB or more", "1e3 MB and more", "25 MB"])
def test_a_size_that_is_not_a_range_is_refused(env, value):
    settings, lib, files = env
    with pytest.raises(ValueError, match="no size"):
        browse.rows_for_many(lib, settings, [("facet", ("Size", value))])


def imported(lib, album, stored="_unsorted/inbox/Maus.cbz", origin="/in/sub/Maus v1.cbz", log="@inbox/sub/Maus v1.cbz", score=71.0, logged_album=None, first="Maus v1.cbz"):
    """A file the watch imported: its score is in the log under the path it had in the import folder; it now waits in the holding folder (``origin``) or was accepted (``None``)."""
    with lib.conn:
        lib.conn.execute("INSERT OR IGNORE INTO roots(alias, path) VALUES ('inbox', '/in'), ('other', '/else')")
        number = lib.conn.execute("INSERT INTO files(path, album_id, md5, size, format, original_name) VALUES (?, ?, 'z', 1, 'cbz', ?)", (stored, album, first)).lastrowid
        lib.conn.execute("INSERT INTO import_log(path, outcome, score, album_id) VALUES (?, 'tagged', ?, ?)", (log, score, logged_album or album))
        if origin:
            lib.conn.execute("INSERT INTO staged_files(file_id, origin) VALUES (?, ?)", (number, origin))
    return number


@pytest.mark.parametrize("where, score, link", [
    ({}, 71.0, "medium match"),
    ({"score": 96.0}, 96.0, "auto matched"),
    ({"origin": "@inbox/sub/Maus v1.cbz"}, 71.0, "medium match"),                              # (an origin stored under its alias)
    ({"origin": None, "stored": "OneShot/Maus v1.cbz", "log": "@inbox/Maus v1.cbz"}, 71.0, "medium match"),  # accepted: nothing says where it was, but its first name
    ({"origin": None, "log": "@inbox/Another.cbz"}, None, "manual"),
    ({"origin": "/inside/sub/Maus v1.cbz"}, None, "manual"),                                   # another folder whose name starts the same
])
def test_a_file_keeps_its_import_score_when_it_leaves_the_import_folder(env, where, score, link):
    settings, lib, files = env
    album = lib.file_by_id(files["OneShot/Maus.cbz"])["album_id"]
    number = imported(lib, album, **where)
    row = browse.rows_of(lib, settings, [number])[0]
    assert (row.score, row.link, browse.import_score(lib, number)) == (score, link, score)
    assert (number in browse.settled_by_you(lib, [number], 90)) == (link == "manual")


def test_an_album_you_chose_stays_manual_whatever_the_import_folder_said(env):
    settings, lib, files = env
    album, other = lib.file_by_id(files["OneShot/Maus.cbz"])["album_id"], lib.file_by_id(files["Series/Nains/1.cbz"])["album_id"]
    changed = imported(lib, album, logged_album=other)  # the import linked another album: this one is your choice
    assert browse.rows_of(lib, settings, [changed])[0].link == "manual"
    again = imported(lib, album, stored="OneShot/again.cbz", origin=None, log="@inbox/Maus v1.cbz")
    with lib.conn:  # matched again where it is now, with the album you gave (`--album`: no score)
        lib.conn.execute("INSERT INTO import_log(path, outcome, score, album_id) VALUES ('OneShot/again.cbz', 'tagged', NULL, ?)", (album,))
    assert browse.rows_of(lib, settings, [again])[0].link == "manual"
    assert browse.rows_of(lib, settings, []) == [] and browse.import_score(lib, 999999) is None
