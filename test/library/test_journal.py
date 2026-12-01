"""The journal of library edits: what a step changed is noted, taken back and done again, and refused when something else changed those rows since."""

import pytest

from bdnex.library import AlbumInfo, Library, SeriesInfo, bulk, journal
from bdnex.library.bulk import Target


@pytest.fixture
def lib(tmp_path):
    return Library(":memory:", root=tmp_path)


def make(lib, make_cbz, n, series="Tintin"):
    album = lib.add_album(AlbumInfo("b", str(n), f"Album {n}", series=SeriesInfo("b", f"s-{series}", series) if series else None,
                                    volume=n if series else None, publisher="Casterman", genres=["Aventure"], credits={"Writer": ["Hergé"]}))
    path = make_cbz(f"{n}.cbz")
    lib.add_file(path, album)
    return Target(path, album)


def category(lib, target):
    return lib.get_album(target.album_id).get("category")


def test_a_step_is_taken_back_and_done_again(lib, make_cbz):
    a, b = make(lib, make_cbz, 1), make(lib, make_cbz, 2)
    with journal.record(lib, "Category on 2 albums"):
        bulk.apply(lib, [a, b], {"category": "Manga"})
    assert category(lib, a) == category(lib, b) == "Manga"
    assert journal.status(lib)["undo"]["label"] == "Category on 2 albums" and journal.status(lib)["redo"] is None
    assert journal.undo(lib)["label"] == "Category on 2 albums"
    assert category(lib, a) is None and category(lib, b) is None
    assert journal.status(lib)["undo"] is None and journal.status(lib)["redo"]["label"] == "Category on 2 albums"
    journal.redo(lib)
    assert category(lib, a) == category(lib, b) == "Manga" and journal.status(lib)["redo"] is None


def test_nothing_changed_keeps_no_step_and_a_nested_block_is_one_step(lib, make_cbz):
    a = make(lib, make_cbz, 1)
    with journal.record(lib, "nothing"):
        pass
    assert journal.status(lib)["undo"] is None
    with journal.record(lib, "outer"):
        lib.edit_album(a.album_id, {"category": "BD"})
        with journal.record(lib, "inner"):
            lib.edit_album(a.album_id, {"collection": "Aventures"})
    assert journal.status(lib)["undo"]["label"] == "outer"
    journal.undo(lib)
    album = lib.get_album(a.album_id)
    assert album.get("category") is None and album.get("collection") is None and journal.status(lib)["undo"] is None  # one step took back both


def test_an_album_made_by_the_step_goes_on_undo_and_comes_back_on_redo(lib, make_cbz):
    loose = Target(make_cbz("Loose - 01.cbz"), None)
    lib.add_file(loose.path)
    with journal.record(lib, "Write a series by hand"):
        out = bulk.apply(lib, [loose], {"title": "Loose", "series": "Mine"}, "series", volumes={loose.path: 1})
        assert out.ok and out.created == 1
    made = lib.get_file(loose.path)["album_id"]
    assert made is not None
    journal.undo(lib)
    assert lib.get_file(loose.path)["album_id"] is None and lib.get_album(made) is None
    journal.redo(lib)
    assert lib.get_file(loose.path)["album_id"] == made and lib.get_album(made)["title"] == "Loose"  # the same album, the same number


def test_leaving_a_series_and_the_series_that_went_with_it_come_back(lib, make_cbz):
    a = make(lib, make_cbz, 1, series="Solo")  # the only album of its series: it goes with the album's departure
    series_id = lib.series_id_of(a.album_id)
    with journal.record(lib, "One-shot"):
        lib.make_oneshot(a.album_id)
    assert lib.get_album(a.album_id)["kind"] == "oneshot"
    assert lib.conn.execute("SELECT COUNT(*) FROM series WHERE id = ?", (series_id,)).fetchone()[0] == 0
    journal.undo(lib)
    album = lib.get_album(a.album_id)
    assert album["kind"] == "series" and lib.series_id_of(a.album_id) == series_id and album["series"] == "Solo"
    journal.redo(lib)
    assert lib.get_album(a.album_id)["kind"] == "oneshot"


def test_credits_genres_marks_and_a_deleted_album_are_put_back(lib, make_cbz):
    a = make(lib, make_cbz, 1)
    file_id = lib.get_file(a.path)["id"]
    before = lib.get_album(a.album_id)
    with journal.record(lib, "Remove it"):
        lib.set_attr("file", file_id, "checked", "keep")
        lib.conn.execute("UPDATE files SET album_id = NULL WHERE album_id = ?", (a.album_id,))
        with lib.conn:
            lib.conn.execute("DELETE FROM albums WHERE id = ?", (a.album_id,))  # cascades to the credits and the genres
    assert lib.get_album(a.album_id) is None
    journal.undo(lib)
    after = lib.get_album(a.album_id)
    assert after["title"] == before["title"] and after["credits"] == before["credits"] and after["genres"] == before["genres"]
    assert lib.get_file(a.path)["album_id"] == a.album_id and lib.attrs_of("file", file_id).get("checked") is None


def test_a_step_is_refused_when_something_else_changed_its_rows_since(lib, make_cbz):
    a = make(lib, make_cbz, 1)
    with journal.record(lib, "Category"):
        lib.edit_album(a.album_id, {"category": "Manga"})
    lib.edit_album(a.album_id, {"category": "Comics"})  # not journaled: an import, a task, the terminal
    with pytest.raises(journal.Conflict) as refused:
        journal.undo(lib)
    assert "Category" in str(refused.value) and "changed these rows since" in str(refused.value)
    assert category(lib, a) == "Comics"  # nothing was touched
    assert journal.status(lib)["undo"] is not None  # and the step is still there


def test_a_new_step_ends_the_redo_line_and_only_the_last_fifty_are_kept(lib, make_cbz):
    a = make(lib, make_cbz, 1)
    with journal.record(lib, "one"):
        lib.edit_album(a.album_id, {"category": "A"})
    journal.undo(lib)
    assert journal.status(lib)["redo"]["label"] == "one"
    with journal.record(lib, "two"):
        lib.edit_album(a.album_id, {"category": "B"})
    assert journal.status(lib)["redo"] is None
    for n in range(60):
        with journal.record(lib, f"step {n}"):
            lib.edit_album(a.album_id, {"category": f"C{n}"})
    assert lib.conn.execute("SELECT COUNT(*) FROM undo_log").fetchone()[0] == journal.KEEP
    assert journal.status(lib)["undo"]["label"] == "step 59"


def test_nothing_to_undo_or_redo_is_said(lib):
    with pytest.raises(LookupError, match="nothing to undo"):
        journal.undo(lib)
    with pytest.raises(LookupError, match="nothing to redo"):
        journal.redo(lib)


def test_an_older_library_without_the_journal_is_left_alone(tmp_path, make_cbz):
    lib = Library(":memory:", root=tmp_path)
    lib.conn.execute("DROP TABLE undo_log")
    a = make(lib, make_cbz, 1)
    with journal.record(lib, "x"):  # no table: the block just runs
        lib.edit_album(a.album_id, {"category": "BD"})
    assert category(lib, a) == "BD" and journal.status(lib) == {"undo": None, "redo": None}
