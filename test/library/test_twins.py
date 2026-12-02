"""Files of one album: compare them, trash a true duplicate, swap main and spare, keep one as a version of its own."""

import os
import shutil

import pytest

from bdnex.config import build_settings
from bdnex.library import AlbumInfo, Library, SeriesInfo
from bdnex.library import twins


@pytest.fixture
def env(tmp_path, make_cbz):
    root = tmp_path / "comics"
    root.mkdir()
    settings = build_settings({"config_version": 2, "collection_path": str(root), "library": str(tmp_path / "l.sqlite")})[0]
    library = Library.for_settings(settings)
    album = library.add_album(AlbumInfo("b", "1", "Kishinev-des-fous", series=SeriesInfo("b", "s", "Klezmer"), volume=5, year=2012))
    main, spare = str(root / "Klezmer" / "T05.cbz"), str(root / "Klezmer" / "T05 bis.cbz")
    (root / "Klezmer").mkdir()
    shutil.copy(make_cbz("a.cbz", pages=4), main)
    shutil.copy(make_cbz("b.cbz", pages=7), spare)
    library.add_file(main, album)
    library.add_file(spare, album)
    library.set_file_fields(spare, spare=1)
    return settings, library, album, main, spare


def test_the_twins_are_listed_main_first_with_what_tells_them_apart(env):
    settings, library, album, main, spare = env
    found = twins.twins_of(library, spare)
    assert [(t.path, t.main) for t in found] == [(main, True), (spare, False)]
    text = "\n".join(twins.describe(found, ["cbz"], str(settings.collection_path)))
    assert "MAIN  Klezmer/T05.cbz" in text and "spare Klezmer/T05 bis.cbz" in text and "4 pages" in text and "7 pages" in text
    assert "different page count" in text and "the other file" in text  # 7 pages beat 4
    assert twins.twins_of(library, "/nowhere.cbz") == []


def test_a_file_alone_has_no_twins(env):
    settings, library, album, main, spare = env
    twins.trash_file(library, settings, spare)
    assert twins.twins_of(library, main) == []


def test_trashing_the_main_file_promotes_the_spare_and_keeps_it_restorable(env):
    settings, library, album, main, spare = env
    twins.trash_file(library, settings, main)
    assert library.get_file(spare)["spare"] == 0 and library.get_file(main) is None
    (record,) = library.trash_entries()
    assert record["album_id"] == album and record["reason"].startswith("a true duplicate")


def test_making_the_spare_the_main_file_swaps_them(env):
    settings, library, album, main, spare = env
    assert twins.make_main(library, spare) == 2
    assert (library.get_file(spare)["spare"], library.get_file(main)["spare"]) == (0, 1)
    assert twins.make_main(library, spare) == 0


def test_a_different_version_gets_an_album_of_its_own_linked_to_the_first(env):
    settings, library, album, main, spare = env
    new = twins.keep_as_version(library, spare, "version", "N&B")
    got = library.get_album(new)
    assert got["source"] == "manual" and got["title"] == "Kishinev-des-fous (N&B)" and got["volume"] == 5 and got["series"] == "Klezmer"
    assert got["parent_id"] == album and got["relation"] == "version"
    assert library.get_file(spare)["album_id"] == new and library.get_file(spare)["spare"] == 0
    assert twins.twins_of(library, main) == []  # no longer two files of one album
    assert library.related_albums(album)["children"][0]["id"] == new
    lines = [line["text"] for line in twins.album_link_lines(library, new)]
    assert lines == [f"version of album {album}: Kishinev-des-fous"]


def test_the_first_album_can_be_the_child(env):
    settings, library, album, main, spare = env
    new = twins.keep_as_version(library, spare, "child", "", other_is_parent=False)
    assert library.get_album(album)["parent_id"] == new and library.get_album(album)["relation"] == "child"
    assert library.get_album(new)["title"] == "Kishinev-des-fous (version)"


# ----------------------------------------------------------------------------------------------- the main file leaves an album
def test_relinking_the_main_file_makes_the_spare_version_the_main_one(env):
    """What happened to `Barbe Rouge - 03 - Le Jeune Capitaine`: a wrong file held album T20, so the right one was linked as its spare version; the wrong one was then
    linked to its real album and the right one stayed spare, alone on its album: `move` sent the only copy to the spare versions folder."""
    settings, library, album, main, spare = env
    other = library.add_album(AlbumInfo("b", "2", "Autre", series=SeriesInfo("b", "s", "Klezmer"), volume=6))
    library.set_file_album(main, other)  # the main file goes to its real album
    assert library.get_file(spare)["spare"] == 0  # the one left is the main file of its album now
    assert library.get_file(main)["album_id"] == other


def test_unlinking_or_forgetting_the_main_file_does_the_same_and_a_spare_leaving_changes_nothing(env):
    settings, library, album, main, spare = env
    library.set_file_album(spare, None)  # a spare version goes: the main file stays main
    assert library.get_file(main)["spare"] == 0 and library.get_file(spare)["spare"] == 1  # (it keeps its flag: it has no album now)
    library.set_file_album(spare, album)
    library.set_file_fields(spare, spare=1)
    library.remove_file(main)  # the main file is gone (not on the disk any more)
    assert library.get_file(spare)["spare"] == 0


def test_when_several_spare_files_are_left_the_best_one_becomes_the_main_file(env, make_cbz):
    settings, library, album, main, spare = env
    third = os.path.join(str(settings.collection_path), "Klezmer", "T05 ter.cbz")
    shutil.copy(make_cbz("c.cbz", pages=12), third)
    library.add_file(third, album)
    library.set_file_fields(third, spare=1)
    library.set_file_fields(spare, spare=1)
    library.set_file_album(main, None)  # no main file left: 7 pages and 12 pages
    assert (library.get_file(third)["spare"], library.get_file(spare)["spare"]) == (0, 1)  # the file with the most pages


def test_an_older_library_with_spare_files_alone_on_their_album_is_found_and_repaired_by_check(env):
    from bdnex.library import health

    settings, library, album, main, spare = env
    library.conn.execute("DELETE FROM files WHERE path = ?", (library._store(main),))  # (what an older bdnex did: the main file went, nothing promoted the spare)
    library.conn.commit()
    assert [o["path"] for o in library.orphan_spares()] == [spare] and library.get_file(spare)["spare"] == 1
    found = [f for f in health.check(library, settings) if f.key == "spare-orphans"]
    assert len(found) == 1 and found[0].fixable and "no other file holds their album" in found[0].problem
    assert any("made 1 spare file(s) the main file" in line for line in health.fix(library, settings, found))
    assert library.get_file(spare)["spare"] == 0 and library.orphan_spares() == []
    assert not [f for f in health.check(library, settings) if f.key == "spare-orphans"]  # nothing left to say


def test_linking_through_the_review_screens_code_promotes_the_spare_too(env):
    from bdnex.library import review_batch as batch

    settings, library, album, main, spare = env
    other = library.add_album(AlbumInfo("b", "7", "Le vrai", series=SeriesInfo("b", "s", "Klezmer"), volume=7))
    info = AlbumInfo("b", "7", "Le vrai", series=SeriesInfo("b", "s", "Klezmer"), volume=7)
    row = batch.Row(main, "Klezmer", None, None, None, None, None, "ok", [], library.get_file(main)["id"])
    batch.link_info(library, row, info)  # the main file is linked to the album it really is
    assert library.get_file(main)["album_id"] == other and library.get_file(main)["spare"] == 0
    assert library.get_file(spare)["spare"] == 0  # and the file it left behind is not stranded in the spare versions folder


def test_merging_an_album_into_another_leaves_the_merged_album_with_a_main_file(env, make_cbz):
    settings, library, album, main, spare = env
    stub = library.add_album(AlbumInfo("b", "9", "Stub", series=SeriesInfo("b", "s", "Klezmer"), volume=5))
    lone = os.path.join(str(settings.collection_path), "Klezmer", "stub.cbz")
    shutil.copy(make_cbz("stub.cbz", pages=9), lone)
    library.add_file(lone, stub)
    library.set_file_fields(lone, spare=1)  # (a stub whose only file is flagged spare)
    library.conn.execute("DELETE FROM files WHERE path = ? OR path = ?", (library._store(main), library._store(spare)))  # the target album is empty
    library.conn.commit()
    library.merge_into(stub, album)
    assert library.get_file(lone)["album_id"] == album and library.get_file(lone)["spare"] == 0  # it holds the album: it is the main file


def test_a_move_never_sends_the_only_file_of_an_album_to_the_spare_versions_folder_even_when_the_flag_is_stale(env):
    """A library that an older bdnex left with a spare file alone on its album, before `bdnex check --fix` has settled it."""
    from bdnex.library import browse

    settings, library, album, main, spare = env
    library.conn.execute("DELETE FROM files WHERE path = ?", (library._store(main),))
    library.conn.commit()
    row = library.get_file(spare)
    assert row["spare"] == 1  # still marked
    planned = browse.plan(library, settings, files=[row["id"]])[row["id"]]
    assert not planned.startswith("_versions/") and planned.startswith("Series/Klezmer/")  # it goes with its album: it is the only copy
    again = os.path.join(str(settings.collection_path), "Klezmer", "again.cbz")
    shutil.copy(spare, again)
    library.add_file(again, album)
    library.set_file_fields(again, spare=1)  # now another file holds the album as its main one: this one really is an extra version
    library.set_file_fields(spare, spare=0)
    assert browse.plan(library, settings, files=[library.get_file(again)["id"]])[library.get_file(again)["id"]].startswith("_versions/")


def test_same_album_says_what_a_file_is_linked_to_from_both_sides(env):
    settings, library, album, main, spare = env
    here = twins.same_album(library, library.get_file(spare))
    assert here["album"]["id"] == album and here["album"]["label"]
    assert [(f["name"], f["spare"], f["current"]) for f in here["files"]] == [("T05.cbz", False, False), ("T05 bis.cbz", True, True)]  # the main file first, this one marked
    assert here["version_of"] is None and here["versions"] == []
    assert any(line.startswith("Same album") and "T05.cbz (main)" in line for line in twins.same_album_lines(here))
    new = twins.keep_as_version(library, spare, "version", "N&B")  # the spare file becomes a version of its own
    from_the_version = twins.same_album(library, library.get_file(spare))
    assert from_the_version["version_of"]["album_id"] == album and [f["name"] for f in from_the_version["version_of"]["files"]] == ["T05.cbz"]
    assert [f["name"] for f in from_the_version["files"]] == ["T05 bis.cbz"]  # alone on its own album now
    from_the_main = twins.same_album(library, library.get_file(main))
    assert [(v["album_id"], v["relation"], [f["name"] for f in v["files"]]) for v in from_the_main["versions"]] == [(new, "version", ["T05 bis.cbz"])]
    lines = twins.same_album_lines(from_the_main)
    assert any("A version of this album" in line and "T05 bis.cbz" in line for line in lines)  # and the way back: its file, to open it
    assert twins.same_album(library, {"id": 1, "album_id": None}) is None and twins.same_album_lines(None) == []


def test_trashing_the_main_file_makes_the_best_spare_file_the_main_one_not_the_first_by_name(env, make_cbz):
    settings, library, album, main, spare = env  # main 4 pages, spare 7 pages
    small = os.path.join(str(settings.collection_path), "Klezmer", "A first by name.cbz")
    shutil.copy(make_cbz("tiny.cbz", pages=2), small)
    library.add_file(small, album)
    library.set_file_fields(small, spare=1)
    twins.trash_file(library, settings, main)
    assert (library.get_file(spare)["spare"], library.get_file(small)["spare"]) == (0, 1)  # the 7 pages, not "A first by name"
