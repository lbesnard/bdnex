"""The Trash page and `bdnex trash` show the size of the file made from a trashed original, so a conversion that blew up is seen at a glance."""

import io
import os
import re
import shutil

import pytest

from bdnex import trash
from bdnex.organizer.organizer import MOVE, WRITE, Organizer
from bdnex.ui import trash_cmd

from organizer.test_organizer import BD_CBR, add_oneshot, damaged_row, registered, settings_for  # noqa: F401
from organizer.test_organizer import lib  # noqa: F401


@pytest.mark.parametrize("before, after, percent, tone", [
    (1000, 3000, 200, "bad"), (1000, 1250, 25, "bad"), (1000, 1240, 24, "warn"), (1000, 1060, 6, "warn"), (1000, 1050, 5, "note"),
    (1000, 1000, 0, "note"), (1000, 960, -4, "note"), (1000, 900, -10, "good"), (1000, 100, -90, "good")])
def test_a_conversion_that_grew_is_worse_than_one_that_shrank(before, after, percent, tone):
    assert trash.size_change(before, after) == {"size": after, "percent": percent, "tone": tone}


@pytest.mark.parametrize("before, after", [(None, 10), (0, 10), (10, None), (10, 0)])
def test_nothing_is_compared_when_a_size_is_not_known(before, after):
    assert trash.size_change(before, after) is None


def convert(lib, tmp_path, name="old.cbr", **write):
    src = str(tmp_path / name)
    shutil.copy(BD_CBR, src)
    row = registered(lib, src, add_oneshot(lib))
    settings = settings_for(tmp_path, write={"delete_original": "yes", **write})
    Organizer(lib, settings).process(row, WRITE)
    return settings, src, str(tmp_path / (os.path.splitext(name)[0] + ".cbz"))


def test_a_converted_original_is_compared_with_the_cbz_made_from_it(lib, tmp_path):
    settings, src, made = convert(lib, tmp_path)
    (entry,) = lib.trash_entries()
    found = trash.changes_of(lib, [entry])
    new = os.path.getsize(made)
    assert found == {entry["id"]: trash.size_change(entry["size"], new)} and found[entry["id"]]["size"] == new


def test_it_is_still_found_after_the_new_file_was_moved_elsewhere(lib, tmp_path):
    settings, src, made = convert(lib, tmp_path)
    moved = Organizer(lib, settings).process(lib.get_file(made), MOVE)
    assert moved.dest != made and not os.path.exists(made)  # the journal's path of the conversion is stale now
    (entry,) = lib.trash_entries()
    assert trash.changes_of(lib, [entry])[entry["id"]]["size"] == os.path.getsize(moved.dest)


def test_a_file_repaired_in_place_is_compared_with_the_damaged_copy(lib, make_damaged_cbz, tmp_path):
    path, _ = make_damaged_cbz()
    Organizer(lib, settings_for(tmp_path)).repair(damaged_row(lib, path))
    (entry,) = lib.trash_entries()
    assert entry["reason"].startswith("damaged original, repaired in place")
    assert trash.changes_of(lib, [entry])[entry["id"]]["size"] == os.path.getsize(path)


def test_a_plain_trashing_has_nothing_to_compare(lib, make_cbz, tmp_path):
    path = make_cbz("a.cbz")
    registered(lib, path, add_oneshot(lib))
    trash.move_to_trash(lib, settings_for(tmp_path), path, "removed by hand")
    assert trash.changes_of(lib, lib.trash_entries()) == {}


def test_two_cbz_of_an_album_do_not_make_a_guess(lib, make_cbz, tmp_path):
    settings, src, made = convert(lib, tmp_path)
    other = make_cbz("other.cbz", directory=str(tmp_path))
    lib.add_file(other, lib.get_file(made)["album_id"])
    Organizer(lib, settings).process(lib.get_file(made), MOVE)  # moved away from the name in the record, and the album has two CBZ files
    (entry,) = lib.trash_entries()
    with lib.conn:
        lib.conn.execute("DELETE FROM operations")  # (no journal either)
    assert trash.changes_of(lib, [entry]) == {}


def test_the_command_shows_the_new_size_with_an_arrow(lib, tmp_path, monkeypatch):
    settings, src, made = convert(lib, tmp_path)
    (entry,) = lib.trash_entries()
    with lib.conn:
        lib.conn.execute("UPDATE trash SET size = 100 WHERE id = ?", (entry["id"],))  # the original was small: the CBZ grew a lot
    printed = io.StringIO()
    print_list = trash_cmd.change_text(trash.changes_of(lib, lib.trash_entries())[entry["id"]], False)
    assert re.fullmatch(r"now \d+ B, ▲ \+\d+%", print_list)
    assert trash_cmd.change_text({"size": 500, "percent": -50, "tone": "good"}, False) == "now 500 B, ▼ -50%"
    assert trash_cmd.change_text({"size": 1000, "percent": 2, "tone": "note"}, False) == "now 1000 B, ≈ +2%"
