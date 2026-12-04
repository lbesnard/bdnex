"""Which files need their tags written, or their book in Komga updated: `albums.changed_at` follows what the tags and Komga say (triggers), `files.written_at`
and `files.komga_at` say when they were last made so; the Library's two filters are the files changed since."""

import time

import pytest

from bdnex.library import AlbumInfo, Library, SeriesInfo, browse, journal


@pytest.fixture
def lib(tmp_path):
    with Library(tmp_path / "lib.sqlite") as library:
        yield library


def make(lib, make_file, n=1, **kw):
    album = lib.add_album(AlbumInfo("b", str(n), f"Titre {n}", series=SeriesInfo("b", "s", "Nains"), volume=n, **kw))
    file_id = lib.add_file(make_file(f"T{n}.cbz"), album)
    return album, file_id


def pending(lib):
    """(the files the Library lists under *tags to write*, under *Komga to update*)."""
    def ids(name):
        return sorted(r[0] for r in lib.conn.execute(f"SELECT f.id {browse.JOINS} WHERE {browse.OTHER_SQL[name]}"))
    return ids("tags to write"), ids("Komga to update")


def settle(lib, *file_ids):
    """The files are as the library says (what `write` and `komga push` do)."""
    lib.mark_written(list(file_ids))
    lib.mark_komga(list(file_ids))
    time.sleep(0.005)  # (dates are to the millisecond: a change made at once after would otherwise carry the same date)


def test_a_library_moved_to_this_version_owes_nothing_and_a_new_album_is_owed(lib, make_cbz):
    album, fid = make(lib, make_cbz)
    assert pending(lib) == ([fid], [fid])  # a new album: its file was never written, nor sent
    settle(lib, fid)
    assert pending(lib) == ([], [])
    lib.conn.execute("UPDATE albums SET changed_at = NULL, title = title")  # (an album as an older library has it)
    lib.conn.execute("UPDATE files SET written_at = NULL, komga_at = NULL")
    lib.conn.commit()
    assert pending(lib) == ([], [])  # NULL: nothing changed since this version


@pytest.mark.parametrize("change", [
    lambda lib, album: lib.edit_album(album, {"title": "Nouveau titre"}),
    lambda lib, album: lib.edit_album(album, {"publisher": "Dargaud"}),
    lambda lib, album: lib.edit_album(album, {"credits": {"Writer": ["Moebius"]}}),
    lambda lib, album: lib.edit_album(album, {"genres": ["Fantasy"]}),
    lambda lib, album: lib.conn.execute("UPDATE series SET name = 'Les Nains' WHERE name = 'Nains'"),
    lambda lib, album: lib.conn.execute("UPDATE series SET summary = 'Une série' WHERE name = 'Nains'"),
], ids=["title", "publisher", "credits", "genres", "series name", "series summary"])
def test_a_change_to_what_the_tags_and_komga_say_makes_the_file_owed_again(lib, make_cbz, change):
    album, fid = make(lib, make_cbz)
    settle(lib, fid)
    change(lib, album)
    lib.conn.commit()
    assert pending(lib) == ([fid], [fid])
    settle(lib, fid)
    assert pending(lib) == ([], [])  # made so again


def test_writing_the_tags_and_sending_to_komga_are_two_separate_debts(lib, make_cbz):
    album, fid = make(lib, make_cbz)
    settle(lib, fid)
    lib.edit_album(album, {"title": "Autre"})
    lib.mark_written([fid])
    assert pending(lib) == ([], [fid])  # the tags are right, Komga still has the old title
    time.sleep(0.005)
    lib.edit_album(album, {"title": "Encore"})
    lib.mark_komga([fid])
    assert pending(lib) == ([fid], [])


def test_a_page_read_again_that_says_the_same_changes_nothing(lib, make_cbz):
    info = AlbumInfo("b", "1", "Titre 1", series=SeriesInfo("b", "s", "Nains"), volume=1, publisher="Soleil", credits={"Writer": ["Jarry", "Bono"]},
                     genres=["Fantasy", "Humour"], extra={"seen": 1})
    album = lib.add_album(info)
    fid = lib.add_file(make_cbz("T1.cbz"), album)
    settle(lib, fid)
    info.extra = {"seen": 2}  # the page was fetched again: the same album
    lib.add_album(info)
    lib.add_album(info)
    assert pending(lib) == ([], [])
    info.credits = {"Writer": ["Jarry"]}  # a credit gone from the page
    lib.add_album(info)
    assert pending(lib) == ([fid], [fid])


def test_renaming_a_person_or_merging_two_makes_their_albums_owed(lib, make_cbz):
    one, f1 = make(lib, make_cbz, 1, credits={"Writer": ["Serpieri, Paolo Eleuteri"]})
    two, f2 = make(lib, make_cbz, 2, credits={"Writer": ["Serpieri"]})
    three, f3 = make(lib, make_cbz, 3, credits={"Writer": ["Jarry"]})
    settle(lib, f1, f2, f3)
    lib.merge_people(lib.conn.execute("SELECT id FROM people WHERE name = 'Serpieri, Paolo Eleuteri'").fetchone()[0],
                     [lib.conn.execute("SELECT id FROM people WHERE name = 'Serpieri'").fetchone()[0]])
    assert pending(lib) == ([f2], [f2])  # only the album whose credit moved
    settle(lib, f2)
    lib.rename_person(lib.conn.execute("SELECT id FROM people WHERE name = 'Jarry'").fetchone()[0], "Nicolas Jarry")
    assert pending(lib) == ([f3], [f3])


def test_a_file_linked_to_another_album_or_given_an_edition_is_owed(lib, make_cbz):
    album, fid = make(lib, make_cbz, 1)
    other, other_file = make(lib, make_cbz, 2)
    settle(lib, fid, other_file)
    lib.conn.execute("UPDATE files SET edition = '290587' WHERE id = ?", (fid,))
    lib.conn.commit()
    assert pending(lib) == ([fid], [fid])
    settle(lib, fid)
    lib.conn.execute("UPDATE files SET album_id = ? WHERE id = ?", (other, fid))
    lib.conn.commit()
    assert pending(lib) == ([fid], [fid])


def test_a_fetch_that_only_brings_a_cover_or_the_same_values_is_not_a_change(lib, make_cbz):
    album, fid = make(lib, make_cbz)
    settle(lib, fid)
    lib.conn.execute("UPDATE albums SET cover_file = 'x.jpg', cover_url = 'http://x/y.jpg' WHERE id = ?", (album,))
    lib.conn.execute("UPDATE files SET cover_score = 80, review = 'maybe' WHERE id = ?", (fid,))
    lib.conn.commit()
    assert pending(lib) == ([], [])


def test_an_unlinked_file_is_never_owed(lib, make_cbz):
    fid = lib.add_file(make_cbz("alone.cbz"))
    assert pending(lib) == ([], [])
    lib.mark_written([fid])
    assert pending(lib) == ([], [])


def test_undo_and_redo_of_an_edit_still_work_and_leave_the_file_owed(lib, make_cbz):
    album, fid = make(lib, make_cbz)
    settle(lib, fid)
    with journal.record(lib, "Rename"):
        lib.edit_album(album, {"title": "Autre"})
    assert pending(lib) == ([fid], [fid])
    settle(lib, fid)
    journal.undo(lib)
    assert lib.get_album(album)["title"] == "Titre 1"
    assert pending(lib) == ([fid], [fid])  # the tags say "Autre" now: they are to be written again
    journal.redo(lib)  # (the derived dates are not part of the step, so redo is not refused)
    assert lib.get_album(album)["title"] == "Autre"


def test_the_two_filters_are_listed_with_their_counts(lib, make_cbz):
    album, fid = make(lib, make_cbz)
    found = dict(browse.facets(lib)["Other"])
    assert found["tags to write"] == 1 and found["Komga to update"] == 1
    settle(lib, fid)
    found = dict(browse.facets(lib)["Other"])
    assert found["tags to write"] == 0 and found["Komga to update"] == 0
