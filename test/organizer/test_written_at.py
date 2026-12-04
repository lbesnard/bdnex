"""`write` / `move` / an import remember when a file's tags were made what the library says (`files.written_at`): the Library lists the files whose album changed since."""

import time

from bdnex.library import browse
from bdnex.organizer.organizer import MOVE, WRITE, Organizer
from organizer.test_organizer import add_series_album, lib, registered, settings_for  # noqa: F401


def written(lib, path):
    return lib.get_file(path)["written_at"]


def owed(lib):
    return [r[0] for r in lib.conn.execute(f"SELECT f.id {browse.JOINS} WHERE {browse.OTHER_SQL['tags to write']}")]


def test_a_written_file_is_remembered_and_stops_being_owed(lib, make_cbz, tmp_path):
    path = make_cbz("a.cbz", pages=3)
    row = registered(lib, path, add_series_album(lib))
    assert written(lib, path) is None and owed(lib) == [row["id"]]
    Organizer(lib, settings_for(tmp_path)).run([row], WRITE)
    assert written(lib, path) and owed(lib) == []


def test_a_file_found_already_up_to_date_counts_as_written(lib, make_cbz, tmp_path):
    path = make_cbz("a.cbz")
    row = registered(lib, path, add_series_album(lib))
    organizer = Organizer(lib, settings_for(tmp_path))
    organizer.run([row], WRITE)
    lib.conn.execute("UPDATE files SET written_at = NULL")  # (as if it were not known)
    lib.conn.commit()
    organizer.run([lib.get_file(path)], WRITE)  # nothing to write: the tags are already right
    assert written(lib, path) and owed(lib) == []


def test_a_preview_remembers_nothing(lib, make_cbz, tmp_path):
    path = make_cbz("a.cbz")
    row = registered(lib, path, add_series_album(lib))
    Organizer(lib, settings_for(tmp_path), pretend=True).run([row], WRITE)
    assert written(lib, path) is None and owed(lib) == [row["id"]]


def test_a_file_without_an_album_is_not_marked(lib, make_cbz, tmp_path):
    path = make_cbz("loose.cbz")
    row = registered(lib, path, None)
    Organizer(lib, settings_for(tmp_path)).run([row], WRITE)
    assert written(lib, path) is None


def test_an_album_changed_after_the_write_makes_the_file_owed_again(lib, make_cbz, tmp_path):
    path = make_cbz("a.cbz")
    album = add_series_album(lib)
    row = registered(lib, path, album)
    Organizer(lib, settings_for(tmp_path)).run([row], WRITE)
    assert owed(lib) == []
    time.sleep(0.005)  # (dates are to the millisecond)
    lib.edit_album(album, {"title": "Un autre titre"})
    assert owed(lib) == [row["id"]]
    Organizer(lib, settings_for(tmp_path)).run([lib.get_file(path)], WRITE)
    assert owed(lib) == []


def test_a_file_moved_as_it_is_has_no_tags_written_so_it_is_not_marked(lib, tmp_path):
    import shutil

    from organizer.test_organizer import BD_CBR, add_oneshot

    src = str(tmp_path / "old.cbr")
    shutil.copy(BD_CBR, src)
    row = registered(lib, src, add_oneshot(lib))
    result = Organizer(lib, settings_for(tmp_path, write={"cbr": "skip"})).run([row], MOVE)[0]
    assert result.outcome == "moved" and "no tags written" in result.note  # (cbr: skip: only a CBZ can be tagged without converting it)
    assert lib.get_file(result.dest)["written_at"] is None
