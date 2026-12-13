"""``people.bedetheque_id``: the author's id on the site, read from the credits of an album page (the number in ``auteur-416-BD-...html``)."""
import os
import sqlite3

from bdnex.importer.bedetheque import parser
from bdnex.library import AlbumInfo, Library, SeriesInfo
from bdnex.library.schema import MIGRATIONS

PAGE = os.path.join(os.path.dirname(os.path.dirname(__file__)), "bedetheque_oneshot_bibliomule.html")


def page() -> str:
    return open(PAGE, encoding="utf-8", errors="replace").read()


def ids(library, *names):
    return {name: library.conn.execute("SELECT bedetheque_id FROM people WHERE name = ?", (name,)).fetchone()[0] for name in names}


def album(n, credits, auteur_ids):
    return AlbumInfo("bedetheque", str(n), f"Album {n}", series=SeriesInfo("bedetheque", "s", "Serie"), volume=n, credits=credits,
                     extra={"auteur_ids": auteur_ids})


# ------------------------------------------------------------------------------------------------ the page
def test_the_credits_of_a_real_page_give_each_author_their_id():
    found = parser.author_ids(page())
    assert found["Lupano, Wilfrid"] == 9437 and found["Chemineau, Léonard"] == 28282
    fields, _ = parser.parse_album_page(page(), "https://www.bedetheque.com/BD-Bibliomule-1.html")
    assert fields["auteur_ids"] == found  # the same names the credits carry: that is how the library finds the people


def test_only_the_credit_rows_count_and_a_name_is_read_as_the_site_wrote_it():
    html = ('<a href="https://www.bedetheque.com/auteur-12-BD-D-Orazio.html">D&#039;Orazio, Luc</a> <small>(Scénario)</small>'
            '<a href="https://www.bedetheque.com/auteur-99-BD-Other.html"><span>by-line, no role beside it</span></a>')
    assert parser.author_ids(html) == {"D'Orazio, Luc": 12}
    assert parser.author_ids("<p>no author</p>") == {}


# ------------------------------------------------------------------------------------------------ the library
def test_an_album_read_gives_its_people_their_ids_and_the_first_id_stays():
    with Library(":memory:") as lib:
        lib.add_album(album(1, {"Writer": ["Lepage, Emmanuel"], "Penciller": ["Lepage, Emmanuel (2)"]},
                            {"Lepage, Emmanuel": 416, "Lepage, Emmanuel (2)": 14769}))
        assert ids(lib, "Lepage, Emmanuel", "Lepage, Emmanuel (2)") == {"Lepage, Emmanuel": 416, "Lepage, Emmanuel (2)": 14769}  # two namesakes, two ids
        lib.add_album(album(2, {"Writer": ["Lepage, Emmanuel"]}, {"Lepage, Emmanuel": 7}))
        assert ids(lib, "Lepage, Emmanuel")["Lepage, Emmanuel"] == 416  # (an id is never replaced by a later page)


def test_an_album_without_ids_leaves_people_without_one():
    with Library(":memory:") as lib:
        lib.add_album(AlbumInfo("bedetheque", "1", "Un", credits={"Writer": ["Doe, Jane"]}))
        assert ids(lib, "Doe, Jane") == {"Doe, Jane": None}
        assert lib.people_summary()["items"][0]["bedetheque_id"] is None


def test_merging_two_people_keeps_the_id_of_whoever_has_one():
    with Library(":memory:") as lib:
        lib.add_album(album(1, {"Writer": ["Drouot, Jean-Baptiste"]}, {"Drouot, Jean-Baptiste": 55}))
        lib.add_album(AlbumInfo("bedetheque", "2", "Deux", credits={"Writer": ["Drouot"]}))  # the same person, written by a file's tags: no id
        keep = lib.conn.execute("SELECT id FROM people WHERE name = 'Drouot'").fetchone()[0]
        other = lib.conn.execute("SELECT id FROM people WHERE name = 'Drouot, Jean-Baptiste'").fetchone()[0]
        lib.merge_people(keep, [other])
        assert ids(lib, "Drouot") == {"Drouot": 55}
        assert lib.people_summary()["items"][0]["bedetheque_id"] == 55


def test_a_page_naming_a_spelling_merged_into_someone_gives_that_person_the_id():
    with Library(":memory:") as lib:
        lib.add_album(AlbumInfo("bedetheque", "1", "Un", credits={"Writer": ["Vincent"]}))
        lib.add_album(AlbumInfo("bedetheque", "2", "Deux", credits={"Writer": ["Vincent (1)"]}))
        keep = lib.conn.execute("SELECT id FROM people WHERE name = 'Vincent'").fetchone()[0]
        lib.merge_people(keep, [lib.conn.execute("SELECT id FROM people WHERE name = 'Vincent (1)'").fetchone()[0]])
        assert lib.note_author_ids({"Vincent (1)": 11701}) == 1 and ids(lib, "Vincent") == {"Vincent": 11701}


# ------------------------------------------------------------------------------------------------ the upgrade
def test_the_upgrade_reads_the_ids_from_the_pages_already_stored_and_makes_nobody(tmp_path):
    db = str(tmp_path / "library.sqlite")
    conn = sqlite3.connect(db)
    for version, script in enumerate(MIGRATIONS[:28], 1):  # a library as v28 made it: no `bedetheque_id`
        conn.executescript(script)
        conn.execute(f"PRAGMA user_version = {version}")
    for name in ("Lupano, Wilfrid", "Someone Else"):
        conn.execute("INSERT INTO people(name) VALUES (?)", (name,))
    conn.execute("INSERT INTO source_cache(source, kind, url, content) VALUES ('bedetheque', 'album', 'https://x/BD-1.html', ?)", (page().encode("utf-8"),))
    conn.commit()
    conn.close()
    with Library(db) as lib:
        found = dict(lib.conn.execute("SELECT name, bedetheque_id FROM people"))
    assert found == {"Lupano, Wilfrid": 9437, "Someone Else": None}  # (Chemineau is on the page but nobody here: no person is made for an old page)
