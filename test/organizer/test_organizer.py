import errno
import os
import shutil
import zipfile

import pytest

from bdnex.config import build_settings
from bdnex.library import AlbumInfo, Library, SeriesInfo
from bdnex.library.hashing import file_md5
from bdnex import fileops
from bdnex import trash as trash_module
from bdnex.organizer import archive, comicinfo
from bdnex.organizer.organizer import (COPIED, COPY, FAILED, MOVE, MOVED, PRETEND, REPAIRED, SKIPPED, UNCHANGED,
                                       WRITE, WRITTEN, Organizer)

BD_CBR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "bd.cbr")


class FakePrompter:
    def __init__(self, conflict="database", confirm=True, value="Anon", collision="skip"):
        self._conflict, self._confirm, self._value, self._collision = conflict, confirm, value, collision
        self.asked = []

    def conflict(self, path, diff_lines):
        self.asked.append(("conflict", diff_lines))
        return self._conflict

    def confirm(self, message):
        self.asked.append(("confirm", message))
        return self._confirm

    def ask_value(self, field, label):
        self.asked.append(("value", field))
        return self._value

    def collision(self, dest):
        self.asked.append(("collision", dest))
        return self._collision

    def corrupted_action(self, path, problems, can_move):
        self.asked.append(("corrupted", problems, can_move))
        return getattr(self, "corrupted_answer", "leave")

    def resolve_fields(self, path, changes, file_fields, db_fields):
        self.asked.append(("fields", [c.field for c in changes]))
        return getattr(self, "fields_answer", {})

    def size_action(self, path, before, after, tolerance, drawn=0):
        self.asked.append(("size", before, after))
        return getattr(self, "size_answer", "refuse")


def settings_for(tmp_path, **overrides):
    user = {"config_version": 2, "collection_path": str(tmp_path / "library"), **overrides}
    return build_settings(user)[0]


@pytest.fixture
def lib():
    with Library(":memory:") as library:
        yield library


def add_series_album(lib, source_id="1", volume=1, **kw):
    return lib.add_album(AlbumInfo(
        "bedetheque", source_id, kw.pop("title", "Redwin de la Forge"),
        series=SeriesInfo("bedetheque", "47467", "Nains"), volume=volume, year=2015, language="fr",
        credits=kw.pop("credits", {"Writer": ["Jarry, Nicolas"], "Penciller": ["Goux"]}), genres=["Fantasy"], **kw))


def add_oneshot(lib, **kw):
    return lib.add_album(AlbumInfo("bedetheque", "433432", "La bibliomule", language="fr",
                                   credits=kw.pop("credits", {"Writer": ["Lupano"]}), **kw))


def registered(lib, path, album_id):
    lib.add_file(path, album_id)
    return lib.get_file(path)


def zip_names(path):
    with zipfile.ZipFile(path) as zf:
        return zf.namelist()


def comicinfo_of(path):
    with zipfile.ZipFile(path) as zf:
        return comicinfo.parse_xml(zf.read("ComicInfo.xml"))


# ---------------------------------------------------------------- write in place
def test_write_in_place_cbz(lib, make_cbz, tmp_path):
    path = make_cbz("a.cbz", pages=3)
    row = registered(lib, path, add_series_album(lib))
    before = row["md5"]
    result = Organizer(lib, settings_for(tmp_path)).process(row, WRITE)
    assert result.outcome == WRITTEN and result.dest == path
    info = comicinfo_of(path)
    assert info["Series"] == "Nains" and info["Number"] == "1" and info["PageCount"] == "3"
    assert [n for n in zip_names(path) if n.endswith(".png")] == ["page000.png", "page001.png", "page002.png"]
    after = lib.get_file(path)
    assert after["md5"] == file_md5(path) != before and after["has_metadata"] == 1  # checksum written back
    assert not os.path.exists(path + ".bdnex-tmp")


def test_second_write_is_unchanged(lib, make_cbz, tmp_path):
    path = make_cbz()
    organizer = Organizer(lib, settings_for(tmp_path))
    row = registered(lib, path, add_series_album(lib))
    organizer.process(row, WRITE)
    md5 = file_md5(path)
    assert organizer.process(lib.get_file(path), WRITE).outcome == UNCHANGED
    assert file_md5(path) == md5


def test_works_with_both_row_shapes(lib, make_cbz, tmp_path):
    path = make_cbz()
    registered(lib, path, add_series_album(lib))
    ls_row = lib.query([], files=True)[0]  # ls --files shape: id = album, file_id = file
    assert Organizer(lib, settings_for(tmp_path)).process(ls_row, WRITE).outcome == WRITTEN


def test_unmatched_corrupted_missing_files(lib, make_cbz, tmp_path, tmp_path_factory):
    org = Organizer(lib, settings_for(tmp_path))
    loose = registered(lib, make_cbz("loose.cbz"), None)
    assert org.process(loose, WRITE).outcome == SKIPPED and "import" in org.process(loose, WRITE).note
    bad = tmp_path / "bad.cbz"
    bad.write_bytes(b"nope")
    lib.add_file(str(bad), add_oneshot(lib))
    assert "can not be repaired" in org.process(lib.get_file(str(bad)), WRITE).note
    row = {**lib.get_file(str(bad)), "corrupted": 0, "path": str(tmp_path / "gone.cbz")}
    assert org.process(row, WRITE).outcome == FAILED


# -------------------------------------------------------------------- conflicts
def existing_xml_cbz(make_cbz, tmp_path, xml=b"<ComicInfo><Title>Old title</Title><Manga>No</Manga></ComicInfo>"):
    path = make_cbz("c.cbz")
    with zipfile.ZipFile(path, "a") as zf:
        zf.writestr("ComicInfo.xml", xml)
    return path


@pytest.mark.parametrize("answer, expect_title", [("database", "Redwin de la Forge"), ("file", "Old title")])
def test_conflict_prompt_decides(lib, make_cbz, tmp_path, answer, expect_title):
    path = existing_xml_cbz(make_cbz, tmp_path)
    prompter = FakePrompter(conflict=answer)
    row = registered(lib, path, add_series_album(lib))
    Organizer(lib, settings_for(tmp_path), prompter).process(row, WRITE)
    assert comicinfo_of(path)["Title"] == expect_title
    kind, diff = prompter.asked[0]
    assert kind == "conflict" and any("Old title" in line for line in diff)


def test_database_wins_for_the_rest_is_asked_once(lib, make_cbz, tmp_path):
    """`database_all` answers this conflict and every later one of the run without asking again."""
    first = existing_xml_cbz(make_cbz, tmp_path)
    second = tmp_path / "other.cbz"
    shutil.copy(first, second)
    prompter = FakePrompter(conflict="database_all")
    organizer = Organizer(lib, settings_for(tmp_path), prompter)
    rows = [registered(lib, first, add_series_album(lib)), registered(lib, str(second), add_series_album(lib, "2", 2))]
    results = [organizer.process(row, WRITE) for row in rows]
    assert [r.outcome for r in results] == [WRITTEN, WRITTEN]
    assert len(prompter.asked) == 1
    assert comicinfo_of(first)["Title"] == comicinfo_of(str(second))["Title"] == "Redwin de la Forge"


def test_database_wins_for_the_rest_is_per_run(lib, make_cbz, tmp_path):
    prompter = FakePrompter(conflict="database_all")
    path = existing_xml_cbz(make_cbz, tmp_path)
    Organizer(lib, settings_for(tmp_path), prompter).process(registered(lib, path, add_series_album(lib)), WRITE)
    assert Organizer(lib, settings_for(tmp_path), FakePrompter(conflict="file"))._database_wins is False


def test_conflict_database_keeps_foreign_fields(lib, make_cbz, tmp_path):
    path = existing_xml_cbz(make_cbz, tmp_path)
    row = registered(lib, path, add_series_album(lib))
    Organizer(lib, settings_for(tmp_path, write={"conflict": "database"})).process(row, WRITE)
    info = comicinfo_of(path)
    assert info["Title"] == "Redwin de la Forge" and info["Manga"] == "No"


def test_conflict_skip_and_config_file_and_force(lib, make_cbz, tmp_path):
    path = existing_xml_cbz(make_cbz, tmp_path)
    row = registered(lib, path, add_series_album(lib))
    original = file_md5(path)
    assert Organizer(lib, settings_for(tmp_path), FakePrompter(conflict="skip")).process(row, WRITE).outcome == SKIPPED
    assert Organizer(lib, settings_for(tmp_path, write={"conflict": "file"})).process(row, WRITE).outcome == UNCHANGED
    assert file_md5(path) == original
    forced = FakePrompter()
    assert Organizer(lib, settings_for(tmp_path), forced, force=True).process(row, WRITE).outcome == WRITTEN
    assert forced.asked == [] and comicinfo_of(path)["Title"] == "Old title"  # the file's value was kept in the library


def test_unreadable_existing_xml_is_replaced(lib, make_cbz, tmp_path):
    path = existing_xml_cbz(make_cbz, tmp_path, xml=b"<<not xml")
    row = registered(lib, path, add_series_album(lib))
    assert Organizer(lib, settings_for(tmp_path)).process(row, WRITE).outcome == WRITTEN
    assert comicinfo_of(path)["Series"] == "Nains"


# ------------------------------------------------------------------ conversion
def test_cbr_converted_to_cbz_next_to_original(lib, tmp_path):
    src = str(tmp_path / "old.cbr")
    shutil.copy(BD_CBR, src)
    row = registered(lib, src, add_oneshot(lib))
    result = Organizer(lib, settings_for(tmp_path, write={"delete_original": "yes"})).process(row, WRITE)
    dest = str(tmp_path / "old.cbz")
    assert result.outcome == WRITTEN and result.dest == dest
    assert not os.path.exists(src) and comicinfo_of(dest)["Title"] == "La bibliomule"
    assert lib.get_file(src) is None and lib.get_file(dest)["format"] == "cbz"
    assert lib.get_file(dest)["id"] == row["id"]  # same row, new path


@pytest.mark.parametrize("policy, confirm, original_survives", [
    ("no", True, True), ("yes", False, False), ("ask", True, False), ("ask", False, True)])
def test_delete_original_policy(lib, tmp_path, policy, confirm, original_survives):
    src = str(tmp_path / "old.cbr")
    shutil.copy(BD_CBR, src)
    row = registered(lib, src, add_oneshot(lib))
    prompter = FakePrompter(confirm=confirm)
    Organizer(lib, settings_for(tmp_path, write={"delete_original": policy}), prompter).process(row, WRITE)
    assert os.path.exists(src) is original_survives
    assert os.path.exists(tmp_path / "old.cbz") and lib.get_file(str(tmp_path / "old.cbz")) is not None


def test_cbr_skipped_by_config(lib, tmp_path):
    src = str(tmp_path / "old.cbr")
    shutil.copy(BD_CBR, src)
    row = registered(lib, src, add_oneshot(lib))
    result = Organizer(lib, settings_for(tmp_path, write={"cbr": "skip"})).process(row, WRITE)
    assert result.outcome == SKIPPED and os.path.exists(src)


def test_pdf_converted_losslessly(lib, make_image_pdf, tmp_path):
    src, jpegs = make_image_pdf(pages=2)
    row = registered(lib, src, add_oneshot(lib))
    result = Organizer(lib, settings_for(tmp_path, write={"delete_original": "no"})).process(row, WRITE)
    dest = result.dest
    assert dest.endswith(".cbz") and os.path.exists(src)  # original kept
    with zipfile.ZipFile(dest) as zf:
        assert [zf.read(n) for n in zf.namelist() if n.endswith(".jpg")] == jpegs
    assert comicinfo_of(dest)["PageCount"] == "2"


def test_pdf_skipped_by_config(lib, make_pdf, tmp_path):
    row = registered(lib, make_pdf(), add_oneshot(lib))
    assert Organizer(lib, settings_for(tmp_path, write={"pdf": "skip"})).process(row, WRITE).outcome == SKIPPED


# ---------------------------------------------------------------------- move/copy
def test_move_renames_into_library_tree(lib, make_cbz, tmp_path):
    src = make_cbz("whatever.cbz")
    row = registered(lib, src, add_series_album(lib))
    settings = settings_for(tmp_path)
    result = Organizer(lib, settings).process(row, MOVE)
    expected = str(tmp_path / "library" / "Series" / "Nains" / "Nains - T01 - Redwin de la Forge.cbz")
    assert result.outcome == MOVED and result.dest == expected
    assert os.path.exists(expected) and not os.path.exists(src)
    assert comicinfo_of(expected)["Series"] == "Nains"
    assert lib.get_file(expected)["md5"] == file_md5(expected) and lib.get_file(src) is None


def test_oneshot_template_used_for_oneshots(lib, make_cbz, tmp_path):
    row = registered(lib, make_cbz(), add_oneshot(lib))
    result = Organizer(lib, settings_for(tmp_path)).process(row, MOVE)
    assert result.dest == str(tmp_path / "library" / "OneShot" / "fr" / "La bibliomule - Lupano" /
                              "La bibliomule - Lupano.cbz")


def test_copy_keeps_source_and_database_tracks_the_copy(lib, make_cbz, tmp_path):
    src = make_cbz("keep.cbz")
    original = file_md5(src)
    row = registered(lib, src, add_series_album(lib))
    result = Organizer(lib, settings_for(tmp_path)).process(row, COPY)
    assert result.outcome == COPIED and os.path.exists(src) and file_md5(src) == original  # untouched
    assert lib.get_file(src) is None and lib.get_file(result.dest)["id"] == row["id"]


def test_the_steps_name_the_place_the_file_really_went_when_the_name_was_taken(lib, make_cbz, tmp_path):
    org = Organizer(lib, settings_for(tmp_path), FakePrompter(collision="keep_both"))
    first = org.process(registered(lib, make_cbz("a.cbz", pages=3), add_series_album(lib)), MOVE)
    second = org.process(registered(lib, make_cbz("b.cbz", pages=5), add_series_album(lib, source_id="2")), MOVE)
    assert second.dest != first.dest and f"move to {second.dest}" in second.note and f"move to {first.dest}" not in second.note


@pytest.mark.parametrize("answer, expect", [("skip", SKIPPED), ("keep_both", MOVED), ("replace", MOVED)])
def test_destination_collision(lib, make_cbz, tmp_path, answer, expect):
    settings = settings_for(tmp_path)
    org = Organizer(lib, settings, FakePrompter(collision=answer))
    a = registered(lib, make_cbz("a.cbz", pages=3), add_series_album(lib))
    first = org.process(a, MOVE)
    b = registered(lib, make_cbz("b.cbz", pages=5), add_series_album(lib, source_id="2"))  # same name again
    second = org.process(b, MOVE)
    assert second.outcome == expect
    if answer == "skip":
        assert os.path.exists(b["path"]) and lib.get_file(first.dest) is not None
    if answer == "keep_both":  # the second file is a spare version, in the spare versions folder
        assert os.sep + "_versions" + os.sep in second.dest and os.path.exists(first.dest)
        assert lib.get_file(second.dest)["spare"] == 1 and lib.get_file(first.dest)["spare"] == 0
    if answer == "replace":  # the first file goes to the trash, with a record
        assert second.dest == first.dest and lib.get_file(first.dest)["id"] == b["id"]
        assert lib.stats()["files"] == 1  # the replaced file's row is gone, not duplicated
        (entry,) = lib.trash_entries()
        assert entry["path"] == first.dest and os.path.exists(entry["trash_path"]) and "replaced by" in entry["reason"]


def test_force_keeps_both_as_spare_versions_instead_of_asking(lib, make_cbz, tmp_path):
    org = Organizer(lib, settings_for(tmp_path), FakePrompter(), force=True)
    org.process(registered(lib, make_cbz("a.cbz", pages=3), add_series_album(lib)), MOVE)
    result = org.process(registered(lib, make_cbz("b.cbz", pages=5), add_series_album(lib, source_id="2")), MOVE)
    assert os.sep + "_versions" + os.sep in result.dest and org.prompter.asked == []


def test_spare_versions_from_the_top_folder_move_under_their_series(lib, make_cbz, tmp_path):
    """A library filled when the default was `versions_place: top`: the next move takes the spares to their series, and leaves no empty folders."""
    before = Organizer(lib, settings_for(tmp_path, duplicates={"versions_place": "top"}), FakePrompter(collision="keep_both"))
    main = before.process(registered(lib, make_cbz("a.cbz", pages=3), add_series_album(lib)), MOVE).dest
    old = before.process(registered(lib, make_cbz("b.cbz", pages=5), add_series_album(lib, source_id="2")), MOVE).dest
    top = tmp_path / "library" / "_versions"
    assert old.startswith(str(top) + os.sep)
    result = Organizer(lib, settings_for(tmp_path), FakePrompter()).process(lib.get_file(old), MOVE)
    assert result.outcome == MOVED
    assert result.dest == os.path.join(os.path.dirname(main), "_versions", os.path.basename(main))
    assert os.path.exists(result.dest) and os.path.exists(main) and not top.exists()
    assert lib.get_file(result.dest)["spare"] == 1


def test_more_spare_versions_get_a_number(lib, make_cbz, tmp_path):
    org = Organizer(lib, settings_for(tmp_path), FakePrompter(collision="keep_both"))
    dests = []
    for number in range(4):
        row = registered(lib, make_cbz(f"v{number}.cbz", pages=3 + number), add_series_album(lib, source_id=str(number)))
        dests.append(org.process(row, MOVE).dest)
    names = [os.path.basename(d) for d in dests]
    assert names[0] == "Nains - T01 - Redwin de la Forge.cbz" and os.sep + "_versions" + os.sep not in dests[0]
    assert names[1] == names[0] and names[2].endswith("(2).cbz") and names[3].endswith("(3).cbz")
    assert [lib.get_file(d)["spare"] for d in dests] == [0, 1, 1, 1]


def test_a_spare_version_keeps_going_to_the_spare_folder_when_moved_again(lib, make_cbz, tmp_path):
    org = Organizer(lib, settings_for(tmp_path), FakePrompter(collision="keep_both"))
    org.process(registered(lib, make_cbz("a.cbz", pages=3), add_series_album(lib)), MOVE)
    spare = org.process(registered(lib, make_cbz("b.cbz", pages=5), add_series_album(lib, source_id="2")), MOVE)
    again = org.process(lib.get_file(spare.dest), MOVE)  # moved again: same place, nothing asked a second time
    assert again.outcome in (UNCHANGED, MOVED) and lib.get_file(spare.dest)["spare"] == 1


def test_the_collision_dialog_gets_the_comparison_and_its_suggestion(lib, make_cbz, tmp_path):
    seen = []

    class Chooser(FakePrompter):
        def resolve_collision(self, comparison, root=None):
            seen.append((comparison, root))
            return "skip"

    org = Organizer(lib, settings_for(tmp_path), Chooser())
    org.process(registered(lib, make_cbz("a.cbz", pages=3), add_series_album(lib)), MOVE)
    result = org.process(registered(lib, make_cbz("b.cbz", pages=9), add_series_album(lib, source_id="2")), MOVE)
    (comparison, root), = seen
    assert result.outcome == SKIPPED and comparison.suggestion == "keep_new" and "9 pages against 3" in comparison.reason
    assert comparison.new.pages == 9 and comparison.existing[0].pages == 3 and root == lib.root


def test_in_place_writing_keeps_both_by_numbering_beside_the_original(lib, make_cbz, tmp_path):
    folder = tmp_path / "dl"
    folder.mkdir()
    a = make_cbz("x.cbz", pages=3)
    shutil.copy(a, folder / "same.cbz")
    shutil.copy(BD_CBR, folder / "same.cbr")
    one = registered(lib, str(folder / "same.cbz"), add_series_album(lib))
    two = registered(lib, str(folder / "same.cbr"), add_series_album(lib, source_id="2"))
    org = Organizer(lib, settings_for(tmp_path), FakePrompter(collision="keep_both", confirm=False))
    result = org.process(two, WRITE)  # same.cbr -> same.cbz, which exists
    assert result.dest == str(folder / "same (2).cbz") and lib.get_file(result.dest)["spare"] == 0


# ---------------------------------------------------------------- missing fields
def test_missing_field_asks_and_saves_to_database(lib, make_cbz, tmp_path):
    album_id = add_oneshot(lib, credits={})
    prompter = FakePrompter(value="Jane Doe")
    result = Organizer(lib, settings_for(tmp_path), prompter).process(registered(lib, make_cbz(), album_id), MOVE)
    assert "Jane Doe" in result.dest and prompter.asked == [("value", "authors")]  # asked once, used twice
    assert lib.get_album(album_id)["credits"] == {"Writer": ["Jane Doe"]}
    assert "Jane Doe" in comicinfo_of(result.dest).get("Writer", "")  # the file got it too


def test_missing_field_placeholder_and_skip_and_empty_answer(lib, make_cbz, tmp_path):
    album_id = add_oneshot(lib, credits={})
    row = registered(lib, make_cbz(), album_id)
    placeholder = Organizer(lib, settings_for(tmp_path, paths={"missing_field": "placeholder", "placeholder": "Inconnu"}))
    assert "Inconnu" in placeholder.process(row, MOVE).dest
    row = registered(lib, make_cbz("b.cbz", pages=9), album_id)
    skip = Organizer(lib, settings_for(tmp_path, paths={"missing_field": "skip"})).process(row, MOVE)
    assert skip.outcome == SKIPPED and "authors" in skip.note
    empty = Organizer(lib, settings_for(tmp_path), FakePrompter(value="")).process(row, MOVE)
    assert empty.outcome == SKIPPED


def test_missing_year_persisted_as_integer(lib, make_cbz, tmp_path):
    album_id = add_series_album(lib)
    org = Organizer(lib, settings_for(tmp_path, paths={"series": "$series/$year/$title"}), FakePrompter(value="1999"))
    lib.set_album_fields(album_id, year=None)
    org.process(registered(lib, make_cbz(), album_id), MOVE)
    assert lib.get_album(album_id)["year"] == 1999


# ---------------------------------------------------------------------- safety
def test_pretend_changes_nothing(lib, make_cbz, tmp_path):
    src = make_cbz()
    row = registered(lib, src, add_series_album(lib))
    md5 = file_md5(src)
    prompter = FakePrompter()
    result = Organizer(lib, settings_for(tmp_path), prompter, pretend=True).process(row, MOVE)
    assert result.outcome == PRETEND and "move to" in result.note
    assert file_md5(src) == md5 and not (tmp_path / "library").exists()
    assert lib.get_file(src)["md5"] == md5 and prompter.asked == []


def test_failed_verification_leaves_original_and_no_temp_file(lib, make_cbz, tmp_path, monkeypatch):
    src = make_cbz()
    md5 = file_md5(src)
    row = registered(lib, src, add_series_album(lib))

    def boom(*a, **k):
        raise archive.ArchiveError("mismatch")

    monkeypatch.setattr(archive, "verify_cbz", boom)
    result = Organizer(lib, settings_for(tmp_path)).run([row], MOVE)[0]
    assert result.outcome == FAILED and "mismatch" in result.note
    assert file_md5(src) == md5 and lib.get_file(src) is not None
    leftovers = [n for _, _, files in os.walk(tmp_path) for n in files if n.endswith(".bdnex-tmp")]
    assert leftovers == []


def test_batch_continues_after_a_failure(lib, make_cbz, tmp_path):
    good = registered(lib, make_cbz("good.cbz"), add_series_album(lib))
    broken = {**good, "path": str(tmp_path / "ghost.cbz")}
    results = Organizer(lib, settings_for(tmp_path)).run([broken, good], WRITE)
    assert [r.outcome for r in results] == [FAILED, WRITTEN]


def test_move_needs_a_real_library_directory(lib, make_cbz):
    settings = build_settings({"config_version": 2})[0]  # placeholder directory
    row = registered(lib, make_cbz(), add_series_album(lib))
    results = Organizer(lib, settings).run([row], MOVE)
    assert results[0].outcome == FAILED and "collection_path" in results[0].note


# ------------------------------------------------------------- damaged archives
def damaged_row(lib, path, album_id=None):
    return registered(lib, path, album_id if album_id is not None else add_series_album(lib))


def test_write_repairs_a_page_with_a_wrong_checksum_then_tags(lib, make_damaged_cbz, tmp_path):
    path, originals = make_damaged_cbz()
    row = damaged_row(lib, path)
    assert row["corrupted"] == 1
    result = Organizer(lib, settings_for(tmp_path)).process(row, WRITE)
    assert result.outcome == WRITTEN and "repair 1 page(s)" in result.note
    with zipfile.ZipFile(path) as zf:
        assert zf.testzip() is None  # clean now
        damaged = zf.read("p01.jpg")
        assert zf.read("p00.jpg") == originals["p00.jpg"] and zf.read("p02.jpg") == originals["p02.jpg"]
    assert len(damaged) == len(originals["p01.jpg"])  # same data the damaged file gave: nothing else lost
    assert comicinfo_of(path)["Series"] == "Nains"
    assert lib.get_file(path)["corrupted"] == 0 and lib.get_file(path)["md5"] == file_md5(path)


def test_repair_command_rebuilds_without_adding_tags(lib, make_damaged_cbz, tmp_path):
    path, originals = make_damaged_cbz(comicinfo=b"<ComicInfo><Title>Mine</Title></ComicInfo>")
    row = damaged_row(lib, path)
    result = Organizer(lib, settings_for(tmp_path)).repair(row)
    assert result.outcome == REPAIRED and "p01.jpg" in result.note
    assert "none left out" in result.note  # (it says so: a repair that dropped a page would not be one)
    with zipfile.ZipFile(path) as zf:
        assert zf.testzip() is None and zf.read("ComicInfo.xml") == b"<ComicInfo><Title>Mine</Title></ComicInfo>"
    assert lib.get_file(path)["corrupted"] == 0


def test_repair_pretend_and_healthy_files(lib, make_damaged_cbz, make_cbz, tmp_path):
    path, _ = make_damaged_cbz()
    before = file_md5(path)
    row = damaged_row(lib, path)
    pretend = Organizer(lib, settings_for(tmp_path), pretend=True).repair(row)
    assert pretend.outcome == PRETEND and file_md5(path) == before
    healthy = registered(lib, make_cbz(), add_oneshot(lib))
    assert Organizer(lib, settings_for(tmp_path)).repair(healthy).outcome == UNCHANGED


def test_move_repairs_before_moving(lib, make_damaged_cbz, tmp_path):
    path, _ = make_damaged_cbz()
    result = Organizer(lib, settings_for(tmp_path)).process(damaged_row(lib, path), MOVE)
    assert result.outcome == MOVED
    with zipfile.ZipFile(result.dest) as zf:
        assert zf.testzip() is None
    assert not os.path.exists(path)


@pytest.mark.parametrize("answer, mode, expect, source_stays, dest_exists", [
    ("leave", MOVE, SKIPPED, True, False),
    ("move", MOVE, MOVED, False, True),
    ("move", COPY, COPIED, True, True)])
def test_unrepairable_asks_then_leaves_or_moves_as_is(lib, make_damaged_cbz, tmp_path, answer, mode, expect,
                                                      source_stays, dest_exists):
    path, _ = make_damaged_cbz(damage="junk")
    original = file_md5(path)
    prompter = FakePrompter()
    prompter.corrupted_answer = answer
    result = Organizer(lib, settings_for(tmp_path), prompter).process(damaged_row(lib, path), mode)
    assert result.outcome == expect and "can not be repaired" in result.note and "p01.jpg" in result.note
    assert prompter.asked[0][0] == "corrupted" and prompter.asked[0][2] is True  # moving was offered
    assert os.path.exists(path) is source_stays
    expected_dest = tmp_path / "library" / "Series" / "Nains" / "Nains - T01 - Redwin de la Forge.cbz"
    assert expected_dest.exists() is dest_exists
    if dest_exists:
        assert file_md5(str(expected_dest)) == original  # moved as it is: no tags, no repair
        assert lib.get_file(str(expected_dest)) is not None and lib.get_file(str(expected_dest))["corrupted"] == 1


def test_unrepairable_in_write_mode_can_only_be_left(lib, make_damaged_cbz, tmp_path):
    path, _ = make_damaged_cbz(damage="junk")
    prompter = FakePrompter()
    prompter.corrupted_answer = "move"
    result = Organizer(lib, settings_for(tmp_path), prompter).process(damaged_row(lib, path), WRITE)
    assert result.outcome == SKIPPED and prompter.asked[0][2] is False  # `move` was not even offered
    assert os.path.exists(path)


@pytest.mark.parametrize("setting, kwargs, expect", [
    ("leave", {}, SKIPPED), ("move", {}, MOVED), ("ask", {"force": True}, SKIPPED), ("ask", {"pretend": True}, PRETEND)])
def test_corrupted_setting_decides_without_asking(lib, make_damaged_cbz, tmp_path, setting, kwargs, expect):
    path, _ = make_damaged_cbz(damage="junk")
    prompter = FakePrompter()
    result = Organizer(lib, settings_for(tmp_path, write={"corrupted": setting}), prompter, **kwargs).process(
        damaged_row(lib, path), MOVE)
    assert result.outcome == expect and prompter.asked == []
    if kwargs.get("pretend"):
        assert os.path.exists(path) and not (tmp_path / "library").exists()


def test_repair_command_reports_what_it_cannot_fix(lib, make_damaged_cbz, tmp_path):
    path, _ = make_damaged_cbz(damage="junk")
    before = file_md5(path)
    result = Organizer(lib, settings_for(tmp_path)).repair(damaged_row(lib, path))
    assert result.outcome == FAILED and "p01.jpg" in result.note and file_md5(path) == before


def test_preview_of_a_conversion_in_place_does_not_say_move(lib, tmp_path):
    src = str(tmp_path / "old.cbr")
    shutil.copy(BD_CBR, src)
    row = registered(lib, src, add_oneshot(lib))
    result = Organizer(lib, settings_for(tmp_path), pretend=True).process(row, WRITE)
    assert result.outcome == PRETEND and "save as old.cbz (same folder)" in result.note
    assert "move" not in result.note and os.path.exists(src)
    moved = Organizer(lib, settings_for(tmp_path), pretend=True).process(row, MOVE)
    assert "move to " in moved.note  # a real move still says so


# ---------------------------------------- the database never erases what it does not know
def file_with_extra_fields(make_cbz):
    return existing_xml_cbz(make_cbz, None, xml=(b"<ComicInfo><Title>Old title</Title><Format>One Shot</Format>"
                                                 b"<Writer>Someone Else</Writer><Manga>No</Manga></ComicInfo>"))


def test_choosing_the_database_keeps_fields_it_has_no_value_for(lib, make_cbz, tmp_path):
    path = file_with_extra_fields(make_cbz)
    album_id = lib.add_album(AlbumInfo("bedetheque", "7", "New title", credits={}))  # no writer, no format
    row = registered(lib, path, album_id)
    prompter = FakePrompter(conflict="database")
    Organizer(lib, settings_for(tmp_path), prompter).process(row, WRITE)
    info = comicinfo_of(path)
    assert info["Title"] == "New title"  # the database had a value: it wins
    assert info["Writer"] == "Someone Else" and info["Format"] == "One Shot" and info["Manga"] == "No"  # kept
    [(kind, diff)] = prompter.asked
    assert all("Writer" not in line and "Format" not in line for line in diff)  # nothing about them was asked


def test_nothing_to_decide_means_no_question_and_no_rewrite(lib, make_cbz, tmp_path):
    """The file already holds everything the database knows, plus a field only the file has."""
    path = make_cbz("c.cbz", pages=3)
    album_id = add_series_album(lib)
    fields = comicinfo.album_to_fields(lib.get_album(album_id), page_count=3)
    xml = comicinfo.build_xml({**fields, "Format": "One Shot"})
    with zipfile.ZipFile(path, "a") as zf:
        zf.writestr("ComicInfo.xml", xml)
    row = registered(lib, path, album_id)
    before = file_md5(path)
    prompter = FakePrompter()
    result = Organizer(lib, settings_for(tmp_path), prompter).process(row, WRITE)
    assert result.outcome == UNCHANGED and prompter.asked == []
    assert file_md5(path) == before and comicinfo_of(path)["Format"] == "One Shot"


# ----------------------------------------------------- what is chosen goes into the library
def conflicted(lib, make_cbz, tmp_path):
    path = make_cbz("a.cbz", pages=2, comicinfo=True)  # its ComicInfo.xml names another title
    album_id = add_series_album(lib)
    return path, registered(lib, path, album_id), album_id


def test_field_by_field_takes_the_typed_value_and_keeps_it_in_the_library(lib, make_cbz, tmp_path):
    path, row, album_id = conflicted(lib, make_cbz, tmp_path)
    prompter = FakePrompter(conflict="fields")
    prompter.fields_answer = {"Title": "My own title"}
    result = Organizer(lib, settings_for(tmp_path), prompter).process(row, WRITE)
    assert result.outcome == WRITTEN and comicinfo_of(path)["Title"] == "My own title"
    album = lib.get_album(album_id)
    assert album["title"] == "My own title" and album["extra"]["edits"]["title"] == "My own title"
    assert album["series"] == "Nains"  # the rest is the fetched data, untouched


def test_choosing_the_file_makes_the_library_take_its_values(lib, make_cbz, tmp_path):
    path, row, album_id = conflicted(lib, make_cbz, tmp_path)
    title_in_file = comicinfo_of(path)["Title"]
    Organizer(lib, settings_for(tmp_path), FakePrompter(conflict="file")).process(row, WRITE)
    assert comicinfo_of(path)["Title"] == title_in_file
    assert lib.get_album(album_id)["title"] == title_in_file


def test_choosing_the_database_changes_nothing_in_the_library(lib, make_cbz, tmp_path):
    path, row, album_id = conflicted(lib, make_cbz, tmp_path)
    Organizer(lib, settings_for(tmp_path), FakePrompter(conflict="database")).process(row, WRITE)
    assert "edits" not in lib.get_album(album_id)["extra"] and lib.get_album(album_id)["title"] == "Redwin de la Forge"


def test_a_preview_stores_nothing(lib, make_cbz, tmp_path):
    path, row, album_id = conflicted(lib, make_cbz, tmp_path)
    Organizer(lib, settings_for(tmp_path), FakePrompter(conflict="file"), pretend=True).process(row, WRITE)
    assert "edits" not in lib.get_album(album_id)["extra"]


def test_skipping_in_the_field_by_field_dialog_skips_the_file(lib, make_cbz, tmp_path):
    path, row, album_id = conflicted(lib, make_cbz, tmp_path)
    prompter = FakePrompter(conflict="fields")
    prompter.fields_answer = None
    assert Organizer(lib, settings_for(tmp_path), prompter).process(row, WRITE).outcome == SKIPPED


def test_fields_to_changes():
    changes = comicinfo.fields_to_changes({"Title": "T", "Year": "2020", "Number": "4", "Writer": "A, B",
                                           "Genre": "Fantasy, Humour", "Series": "X", "PageCount": "9"})
    assert changes == {"title": "T", "year": 2020, "volume": 4, "credits": {"Writer": ["A", "B"]},
                       "genres": ["Fantasy", "Humour"]}


# ------------------------------------------------------------------- the size check
@pytest.fixture
def strict_size(monkeypatch):
    """Any size difference counts (the files of the tests are tiny)."""
    monkeypatch.setattr("bdnex.organizer.organizer.MIN_SIZE_CHANGE", 0)


def test_small_differences_are_never_a_problem(lib, make_cbz, tmp_path):
    path = make_cbz(pages=3)  # tags add a few hundred bytes to a tiny file: far under the 1 MiB floor
    row = registered(lib, path, add_series_album(lib))
    assert Organizer(lib, settings_for(tmp_path)).process(row, WRITE).outcome == WRITTEN


def test_a_size_off_by_more_than_the_tolerance_refuses_and_leaves_the_original(lib, make_cbz, tmp_path, strict_size):
    path = make_cbz(pages=3)
    original = open(path, "rb").read()
    row = registered(lib, path, add_series_album(lib))
    result = Organizer(lib, settings_for(tmp_path, write={"size_tolerance": 0.001, "size_change": "refuse"})
                       ).process(row, WRITE)
    assert result.outcome == SKIPPED and "size" in result.note and "untouched" in result.note
    assert open(path, "rb").read() == original and not os.path.exists(path + ".bdnex-tmp")


def test_accept_goes_on_and_a_tolerance_of_zero_turns_the_check_off(lib, make_cbz, tmp_path, strict_size):
    path = make_cbz("a.cbz", pages=3)
    row = registered(lib, path, add_series_album(lib))
    accepted = Organizer(lib, settings_for(tmp_path, write={"size_tolerance": 0.001, "size_change": "accept"}))
    result = accepted.process(row, WRITE)
    assert result.outcome == WRITTEN and "accepted" in result.note
    other = make_cbz("b.cbz", pages=3)
    row = registered(lib, other, add_series_album(lib, source_id="2", volume=2))
    assert Organizer(lib, settings_for(tmp_path, write={"size_tolerance": 0})).process(row, WRITE).outcome == WRITTEN


def test_ask_puts_the_question_and_follows_the_answer(lib, make_cbz, tmp_path, strict_size):
    settings = settings_for(tmp_path, write={"size_tolerance": 0.001})
    path = make_cbz("a.cbz", pages=3)
    row = registered(lib, path, add_series_album(lib))
    refusing = FakePrompter()
    assert Organizer(lib, settings, refusing).process(row, WRITE).outcome == SKIPPED
    assert refusing.asked and refusing.asked[0][0] == "size"
    accepting = FakePrompter()
    accepting.size_answer = "accept"
    assert Organizer(lib, settings, accepting).process(row, WRITE).outcome == WRITTEN
    # nobody to ask, or --force: the safe answer without a prompter, the stated one with --force
    other = make_cbz("c.cbz", pages=3)
    row = registered(lib, other, add_series_album(lib, source_id="3", volume=3))
    assert Organizer(lib, settings).process(row, WRITE).outcome == SKIPPED
    assert Organizer(lib, settings, force=True).process(row, WRITE).outcome == WRITTEN


def test_the_original_is_never_deleted_if_the_new_archive_fails_the_final_check(lib, tmp_path, monkeypatch):
    src = str(tmp_path / "old.cbr")
    shutil.copy(BD_CBR, src)
    row = registered(lib, src, add_oneshot(lib))
    real, calls = archive.verify_cbz, []

    def verify(dest, entries, xml):
        calls.append(dest)
        if not dest.endswith(".bdnex-tmp"):  # the first check (the temporary file) passes, the final one does not
            raise archive.ArchiveError("a page differs")
        return real(dest, entries, xml)

    monkeypatch.setattr(archive, "verify_cbz", verify)
    result = Organizer(lib, settings_for(tmp_path, write={"delete_original": "yes"})).process(row, WRITE)
    assert result.outcome == FAILED and "original is kept" in result.note
    assert os.path.exists(src) and not os.path.exists(tmp_path / "old.cbz")
    assert lib.get_file(src) is not None
    assert len(calls) == 2


def test_a_good_conversion_is_checked_twice(lib, tmp_path, monkeypatch):
    src = str(tmp_path / "old.cbr")
    shutil.copy(BD_CBR, src)
    row = registered(lib, src, add_oneshot(lib))
    real, calls = archive.verify_cbz, []
    monkeypatch.setattr(archive, "verify_cbz", lambda *a: calls.append(a[0]) or real(*a))
    assert Organizer(lib, settings_for(tmp_path, write={"delete_original": "yes"})).process(row, WRITE).outcome == WRITTEN
    assert [c.endswith(".bdnex-tmp") for c in calls] == [True, False]


# --------------------------------------------------------- trash for originals, and free space
def test_a_deleted_original_goes_to_the_trash_and_is_recorded(lib, tmp_path):
    src = str(tmp_path / "old.cbr")
    shutil.copy(BD_CBR, src)
    album_id = add_oneshot(lib)
    row = registered(lib, src, album_id)
    old_md5 = row["md5"]
    result = Organizer(lib, settings_for(tmp_path, write={"delete_original": "yes"})).process(row, WRITE)
    assert result.outcome == WRITTEN and "moved to the trash" in result.note
    assert not os.path.exists(src)
    (entry,) = lib.trash_entries()
    assert os.path.exists(entry["trash_path"]) and entry["path"] == src
    assert entry["album_id"] == album_id and entry["md5"] == old_md5 and entry["format"] == "cbr"
    assert "converted to old.cbz" in entry["reason"]
    dest = str(tmp_path / "old.cbz")
    assert lib.get_file(dest)["album_id"] == album_id and lib.get_file(src) is None  # the library follows the new file


def test_without_the_trash_the_original_is_deleted_for_good(lib, tmp_path):
    src = str(tmp_path / "old.cbr")
    shutil.copy(BD_CBR, src)
    row = registered(lib, src, add_oneshot(lib))
    Organizer(lib, settings_for(tmp_path, write={"delete_original": "yes", "use_trash": False})).process(row, WRITE)
    assert not os.path.exists(src) and lib.trash_entries() == []


def test_a_kept_original_is_not_trashed(lib, tmp_path):
    src = str(tmp_path / "old.cbr")
    shutil.copy(BD_CBR, src)
    row = registered(lib, src, add_oneshot(lib))
    Organizer(lib, settings_for(tmp_path, write={"delete_original": "no"})).process(row, WRITE)
    assert os.path.exists(src) and lib.trash_entries() == []


def test_a_trashed_original_can_be_restored(lib, tmp_path):
    from bdnex import trash
    src = str(tmp_path / "old.cbr")
    shutil.copy(BD_CBR, src)
    row = registered(lib, src, add_oneshot(lib))
    settings = settings_for(tmp_path, write={"delete_original": "yes"})
    Organizer(lib, settings).process(row, WRITE)
    (entry,) = lib.trash_entries()
    assert trash.restore(lib, entry["id"]) == src and os.path.exists(src)


def test_not_enough_room_writes_nothing(lib, tmp_path, monkeypatch):
    src = str(tmp_path / "old.cbr")
    shutil.copy(BD_CBR, src)
    row = registered(lib, src, add_oneshot(lib))
    monkeypatch.setattr("bdnex.organizer.organizer.free_space", lambda path: 10 * 1024 * 1024)  # 10 MiB free
    result = Organizer(lib, settings_for(tmp_path, write={"delete_original": "yes"})).process(row, WRITE)
    assert result.outcome == FAILED and "not enough free space" in result.note and "min_free_space" in result.note
    assert os.path.exists(src) and not os.path.exists(tmp_path / "old.cbz") and not os.path.exists(str(tmp_path / "old.cbz.bdnex-tmp"))


def test_the_disk_of_the_database_counts_too(tmp_path, monkeypatch):
    with Library(tmp_path / "db" / "l.sqlite") as library:
        src = str(tmp_path / "old.cbr")
        shutil.copy(BD_CBR, src)
        row = registered(library, src, add_oneshot(library))
        monkeypatch.setattr("bdnex.organizer.organizer.free_space",
                            lambda path: 10**12 if str(path).endswith(".cbz") else 1024)
        result = Organizer(library, settings_for(tmp_path)).process(row, WRITE)
        assert result.outcome == FAILED and "database" in result.note


def test_min_free_space_zero_turns_the_check_off(lib, tmp_path, monkeypatch):
    src = str(tmp_path / "old.cbr")
    shutil.copy(BD_CBR, src)
    row = registered(lib, src, add_oneshot(lib))
    monkeypatch.setattr("bdnex.organizer.organizer.free_space", lambda path: 0)
    assert Organizer(lib, settings_for(tmp_path, write={"min_free_space": 0, "delete_original": "no"})
                     ).process(row, WRITE).outcome == WRITTEN


def test_a_disk_that_fills_up_midway_leaves_the_original_and_no_debris(lib, make_cbz, tmp_path, monkeypatch):
    import errno
    path = make_cbz("a.cbz", pages=3)
    original = open(path, "rb").read()
    row = registered(lib, path, add_series_album(lib))

    def full(dest, entries, xml):
        open(dest, "wb").write(b"partial")
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(archive, "write_cbz", full)
    result = Organizer(lib, settings_for(tmp_path)).process(row, WRITE)
    assert result.outcome == FAILED and "disk is full" in result.note
    assert open(path, "rb").read() == original and not os.path.exists(path + ".bdnex-tmp")


# ------------------------------------------------------------------ format_preferred
def test_format_none_converts_nothing(lib, tmp_path):
    src = str(tmp_path / "old.cbr")
    shutil.copy(BD_CBR, src)
    row = registered(lib, src, add_oneshot(lib))
    original = open(src, "rb").read()
    result = Organizer(lib, settings_for(tmp_path, write={"format_preferred": "none", "delete_original": "yes"})
                       ).process(row, WRITE)
    assert result.outcome == SKIPPED and "format_preferred" in result.note
    assert open(src, "rb").read() == original and not os.path.exists(tmp_path / "old.cbz")


def test_format_none_still_tags_a_cbz(lib, make_cbz, tmp_path):
    path = make_cbz("a.cbz", pages=2)
    row = registered(lib, path, add_series_album(lib))
    assert Organizer(lib, settings_for(tmp_path, write={"format_preferred": "none"})).process(row, WRITE
                                                                                          ).outcome == WRITTEN


def test_format_none_also_leaves_the_pdf(lib, make_pdf, tmp_path):
    pdf = make_pdf("p.pdf")
    row = registered(lib, pdf, add_oneshot(lib))
    organizer = Organizer(lib, settings_for(tmp_path, write={"format_preferred": "none"}))
    assert organizer.process(row, WRITE).outcome == SKIPPED and os.path.exists(pdf)


def test_format_none_does_not_repair_a_cbr_into_a_cbz(lib, tmp_path):
    src = str(tmp_path / "damaged.cbr")
    shutil.copy(BD_CBR, src)
    organizer = Organizer(lib, settings_for(tmp_path, write={"format_preferred": "none"}))
    result = organizer.repair({"path": src, "format": "cbr", "corrupted": 1})
    assert result.outcome == SKIPPED and not os.path.exists(tmp_path / "damaged.cbz")


def test_pdf_and_cbr_have_their_own_switches_under_cbz(lib, make_pdf, tmp_path):
    pdf = make_pdf("p.pdf")
    row = registered(lib, pdf, add_oneshot(lib))
    settings = settings_for(tmp_path, write={"pdf": "skip", "cbr": "convert"})
    assert Organizer(lib, settings).process(row, WRITE).outcome == SKIPPED




# ----------------------------------------------------------------------------- abort
def test_aborting_stops_the_run_and_leaves_the_other_files_alone(lib, make_cbz, tmp_path):
    from bdnex.organizer.organizer import WriteAborted

    class Aborting(FakePrompter):
        def conflict(self, path, diff_lines):
            raise WriteAborted()

    first = registered(lib, make_cbz("a.cbz", pages=2), add_series_album(lib))
    clash = existing_xml_cbz(make_cbz, tmp_path)
    second = registered(lib, clash, add_series_album(lib, source_id="2", volume=2))
    third_path = make_cbz("z.cbz", pages=2)
    third = registered(lib, third_path, add_series_album(lib, source_id="3", volume=3))
    original = open(third_path, "rb").read()
    organizer = Organizer(lib, settings_for(tmp_path), Aborting())
    results = organizer.run([first, second, third], WRITE)
    assert [r.outcome for r in results] == [WRITTEN]  # the first was done, the second aborted, the third untouched
    assert organizer.aborted_at == clash and open(third_path, "rb").read() == original


def test_the_abort_key_of_a_real_question_raises_it(monkeypatch):
    import InquirerPy.inquirer as inquirer
    from bdnex.organizer.organizer import WriteAborted
    from bdnex.ui.prompts import InquirerPrompter

    seen = {}

    class Answer:
        def __init__(self, **kw):
            seen.update(kw)

        def register_kb(self, *keys):
            return lambda handler: handler

        def execute(self):
            return InquirerPrompter.ABORT

    monkeypatch.setattr(inquirer, "select", lambda **kw: Answer(**kw))
    monkeypatch.setattr(InquirerPrompter, "_need_terminal", staticmethod(lambda: None))  # pytest has no terminal; the question is faked
    with pytest.raises(WriteAborted):
        InquirerPrompter().size_action("/x/a.cbr", 10, 99, 20)
    assert seen["choices"][-1]["name"].startswith("[A]bort the run")


def test_the_report_says_where_it_stopped_and_how_to_continue():
    from bdnex.ui.write_cmd import aborted_message
    assert "Aborted at /x/a.cbz" in aborted_message("/x/a.cbz") and "bdnex write" in aborted_message("/x/a.cbz")


def test_the_report_says_how_many_pdf_pages_had_to_be_drawn(lib, make_pdf, make_image_pdf, tmp_path):
    drawn = make_pdf("text.pdf", pages=2)
    row = registered(lib, drawn, add_oneshot(lib))
    result = Organizer(lib, settings_for(tmp_path)).process(row, WRITE)
    assert "2 of 2 page(s) had to be drawn" in result.note
    scan, _ = make_image_pdf("scan.pdf", pages=3)
    row = registered(lib, scan, add_series_album(lib))
    result = Organizer(lib, settings_for(tmp_path)).process(row, WRITE)
    assert "all 3 pages extracted untouched" in result.note




def test_the_report_counts_pictures_saved_as_png_without_loss(lib, make_image_pdf, tmp_path, monkeypatch):
    from bdnex.organizer import archive as arch
    monkeypatch.setattr(arch, "PDF_EXTRACTABLE", {"png"})  # the test PDF holds JPEGs: treat them as unopenable
    scan, _ = make_image_pdf("scan.pdf", pages=2)
    row = registered(lib, scan, add_oneshot(lib))
    result = Organizer(lib, settings_for(tmp_path)).process(row, WRITE)
    assert "extracted without loss (2 saved as PNG, same pixels)" in result.note


def test_a_preview_does_not_read_the_pictures(lib, make_image_pdf, tmp_path, monkeypatch):
    from bdnex.organizer import archive as arch
    def boom(*a, **k):
        raise AssertionError("a preview must not read the whole archive")
    monkeypatch.setattr(arch, "read_entries", boom)
    scan, _ = make_image_pdf("scan.pdf", pages=2)
    row = registered(lib, scan, add_oneshot(lib))
    result = Organizer(lib, settings_for(tmp_path), pretend=True).process(row, WRITE)
    assert result.outcome == "pretend" and "convert pdf -> cbz" in result.note


def test_path_rules_give_some_albums_another_template(lib, make_cbz, tmp_path):
    from bdnex.config import PathRule
    row = registered(lib, make_cbz("a.cbz"), add_series_album(lib))
    settings = settings_for(tmp_path)
    series = lib.get_album(row["album_id"])["series"]
    plain = Organizer(lib, settings, pretend=True).process(row, MOVE)
    settings.paths.rules = [PathRule(match=f"series:{series[:4]}", template="Collections/$series/$title"),
                            PathRule(match=["series:zzz"], template="Never")]
    ruled = Organizer(lib, settings, pretend=True).process(row, MOVE)
    assert "/Collections/" in ruled.dest and "/Collections/" not in plain.dest
    settings.paths.rules = [PathRule(match=["series:zzz"], template="Never")]
    assert Organizer(lib, settings, pretend=True).process(row, MOVE).dest == plain.dest


def test_a_move_removes_the_folder_it_empties_even_with_junk_left(lib, make_cbz, tmp_path):
    settings = settings_for(tmp_path)
    root = settings.require_collection()
    old = root / "Old" / "Deep"
    old.mkdir(parents=True)
    src = make_cbz("a.cbz")
    moved = old / "a.cbz"
    shutil.move(str(src), moved)
    (old / ".DS_Store").write_bytes(b"x")
    (old / "._a.cbz").write_bytes(b"x")
    row = registered(lib, str(moved), add_series_album(lib))
    result = Organizer(lib, settings).process(row, MOVE)
    assert result.outcome == "moved"
    assert not (root / "Old").exists() and root.exists()  # both folders gone, the library root stays


def test_a_move_keeps_a_folder_that_still_holds_something(lib, make_cbz, tmp_path):
    settings = settings_for(tmp_path)
    root = settings.require_collection()
    old = root / "Old"
    old.mkdir(parents=True)
    moved = old / "a.cbz"
    shutil.move(str(make_cbz("a.cbz")), moved)
    (old / "notes.txt").write_text("keep")
    row = registered(lib, str(moved), add_series_album(lib))
    Organizer(lib, settings).process(row, MOVE)
    assert (old / "notes.txt").exists()


def test_after_a_hand_edit_move_renames_the_file_and_removes_the_old_folder(lib, make_cbz, tmp_path):
    settings = settings_for(tmp_path)
    root = settings.require_collection()
    album_id = add_series_album(lib)
    row = registered(lib, make_cbz("a.cbz"), album_id)
    placed = Organizer(lib, settings).process(row, MOVE)
    old_dir = os.path.dirname(placed.dest)
    lib.edit_album(album_id, {"title": "Totally Other Title"})
    again = Organizer(lib, settings).process(lib.get_file(placed.dest), MOVE)
    assert again.outcome == "moved" and "Totally Other Title" in again.dest
    assert os.path.exists(again.dest) and not os.path.exists(placed.dest)
    assert lib.get_file(again.dest) is not None


def test_move_still_places_a_file_that_is_left_in_its_format(lib, make_cbz, tmp_path):
    settings = settings_for(tmp_path)
    settings.write.format_preferred = "none"
    root = settings.require_collection()
    src = tmp_path / "inbox" / "x.cbr"
    src.parent.mkdir()
    src.write_bytes(b"Rar!\x1a\x07\x00" + b"\0" * 64)  # looks like a RAR; it is never opened
    row = registered(lib, str(src), add_series_album(lib))
    assert row["format"] == "cbr"
    assert Organizer(lib, settings).process(row, WRITE).outcome == "skipped"  # `write` has nothing to do
    result = Organizer(lib, settings).process(row, MOVE)
    assert result.outcome == "moved" and result.dest.endswith(".cbr")  # its own extension: still a RAR
    assert os.path.exists(result.dest) and not src.exists()
    assert lib.get_file(result.dest)["format"] == "cbr"


def test_a_damaged_file_moved_as_it_is_into_a_taken_name_does_not_crash(lib, make_cbz, tmp_path):
    settings = settings_for(tmp_path)
    settings.write.corrupted = "move"
    album = add_series_album(lib)
    first = Organizer(lib, settings).process(registered(lib, make_cbz("a.cbz"), album), MOVE)
    bad = tmp_path / "bad.cbz"
    bad.write_bytes(b"not an archive")
    row = {**registered(lib, str(bad), album), "corrupted": 1}
    result = Organizer(lib, settings, force=True).process(row, MOVE)
    assert result.outcome in ("moved", "skipped") and os.path.exists(first.dest)


def test_a_preview_says_when_the_destination_is_taken(lib, make_cbz, tmp_path):
    settings = settings_for(tmp_path)
    album = add_series_album(lib)
    first = Organizer(lib, settings).process(registered(lib, make_cbz("a.cbz"), album), MOVE)
    other = registered(lib, make_cbz("b.cbz"), album)
    note = Organizer(lib, settings, pretend=True).process(other, MOVE).note
    assert "destination already exists" in note


# ----------------------------------------------------------------- several files at once
@pytest.fixture
def shared(tmp_path, make_cbz):
    """A library in a real file (workers open their own connection to it), its settings, and six files to move."""
    settings = settings_for(tmp_path, library=str(tmp_path / "shared.sqlite"))
    library = Library.for_settings(settings)
    rows = []
    for n in range(1, 7):
        info = AlbumInfo("bedetheque", f"7{n}", f"Titre {n}", series=SeriesInfo("bedetheque", "70", "Foo"), volume=n, language="fr")
        rows.append(registered(library, make_cbz(f"in{n}.cbz", pages=3 + n), library.add_album(info)))
    yield settings, library, rows
    library.close()


def test_several_files_are_worked_on_at_once_with_the_same_result_as_one_by_one(shared):
    settings, lib, rows = shared
    seen = []
    results = Organizer(lib, settings, force=True).run(rows, MOVE, workers=3, on_result=lambda n, t, r: seen.append((n, t, r.outcome)))
    assert [r.outcome for r in results] == ["moved"] * 6 and [n for n, _, _ in seen] == [1, 2, 3, 4, 5, 6]  # in order
    assert all(r.seconds > 0 for r in results)
    for row, result in zip(rows, results):
        assert os.path.exists(result.dest) and not os.path.exists(row["path"])
        assert lib.get_file(result.dest) is not None and lib.get_file(row["path"]) is None  # the library followed
        assert "ComicInfo.xml" in zip_names(result.dest)
    assert len(lib.batches()) == 1 and lib.batches()[0]["kinds"] == {"move": 6, "write": 6}  # one undoable run: each file moved and tagged


def test_files_with_the_same_destination_are_not_written_at_once(shared, make_cbz):
    settings, lib, rows = shared
    album = add_series_album(lib)
    same = [registered(lib, make_cbz(f"same{n}.cbz", pages=3 + n), album) for n in range(3)]  # one album, three files
    organizer = Organizer(lib, settings, force=True)
    assert organizer._independent(same, MOVE)[0] == set()  # all three would land on the same name
    results = organizer.run(same, MOVE, workers=3)
    dests = [r.dest for r in results if r.outcome == "moved"]
    assert len(dests) == len(set(dests)) == 3 and all(os.path.exists(d) for d in dests)  # none overwrote another


def test_a_file_that_needs_an_answer_is_done_in_the_main_process_in_order(shared):
    import zipfile as zf
    settings, lib, rows = shared
    settings.write.conflict = "ask"
    conflicting = rows[2]  # a ComicInfo.xml that disagrees with the library: a question
    with zf.ZipFile(conflicting["path"], "a") as archive:
        archive.writestr("ComicInfo.xml", "<ComicInfo><Title>Another title</Title><Series>Elsewhere</Series></ComicInfo>")
    lib.add_file(conflicting["path"])
    prompter = FakePrompter()
    prompter.conflict_answer = "database"
    results = Organizer(lib, settings, prompter=prompter).run(rows, MOVE, workers=3)
    assert [r.outcome for r in results] == ["moved"] * 6
    assert [asked[0] for asked in prompter.asked if asked[0] == "conflict"] == ["conflict"]  # asked once, for that file only
    assert comicinfo_of(results[2].dest)["Title"] == "Titre 3"  # and its answer was used


def test_the_busy_callback_names_the_files_being_worked_on(shared, monkeypatch):
    import time
    from bdnex.organizer import archive as arch
    settings, lib, rows = shared
    real = arch.write_cbz
    monkeypatch.setattr(arch, "write_cbz", lambda *a, **k: (time.sleep(0.7), real(*a, **k))[1])  # slow, in every worker
    names = []
    Organizer(lib, settings, force=True).run(rows, MOVE, workers=3, on_busy=lambda n: names.append(list(n)))
    assert names and max(len(n) for n in names) == 3 and all(x.endswith(".cbz") for n in names for x in n)


def test_the_count_callback_tells_how_many_the_workers_finished(shared):
    """The results come in file order, so a progress bar fed by them would sit still behind a slow first file: the real count is told as it goes."""
    settings, lib, rows = shared
    counts = []
    Organizer(lib, settings, force=True).run(rows, MOVE, workers=3, on_count=lambda done, total: counts.append((done, total)))
    assert counts and {total for _, total in counts} == {len(rows)}
    assert [d for d, _ in counts] == sorted(d for d, _ in counts) and counts[-1][0] == len(rows)  # it only goes up, and ends at all of them, however fast or slow the files were


def test_one_worker_or_a_preview_is_the_plain_serial_run(shared):
    settings, lib, rows = shared
    preview = Organizer(lib, settings, pretend=True).run(rows, MOVE, workers=4)
    assert [r.outcome for r in preview] == ["pretend"] * 6 and all(os.path.exists(r["path"]) for r in rows)
    stages = []
    organizer = Organizer(lib, settings, force=True)
    organizer.on_stage = lambda path, text: stages.append(text)
    organizer.run(rows[:1], MOVE, workers=1)
    assert stages[0].startswith("reading the archive") and "putting it in place" in stages and stages[-1] == "updating the library"


def test_damaged_archives_are_repaired_several_at_once(tmp_path, make_damaged_cbz):
    settings = settings_for(tmp_path, library=str(tmp_path / "rep.sqlite"))
    library = Library.for_settings(settings)
    try:
        rows = []
        for n in range(5):
            path, _ = make_damaged_cbz(f"bad{n}.cbz", pages=3, bad_page=1)
            lib_row = registered(library, path, add_series_album(library, source_id=str(n), volume=n + 1))
            assert lib_row["corrupted"] == 1
            rows.append(lib_row)
        seen = []
        results = Organizer(library, settings, force=True).run(rows, WRITE, workers=3, repair=True,
                                                               on_result=lambda n, t, r: seen.append(n))
        assert [r.outcome for r in results] == ["repaired"] * 5 and seen == [1, 2, 3, 4, 5]
        for row in rows:
            assert library.get_file(row["path"])["corrupted"] == 0  # the library knows it is clean now
            with zipfile.ZipFile(row["path"]) as archive:
                assert archive.testzip() is None
    finally:
        library.close()


def test_the_size_question_does_not_claim_drawn_pages_are_copies(capsys, monkeypatch):
    from bdnex.ui.prompts import InquirerPrompter

    prompter = InquirerPrompter()
    monkeypatch.setattr(prompter, "_select", lambda message, choices, fragments=None, shortcuts=None: "refuse")
    monkeypatch.setattr(prompter, "_need_terminal", lambda: None)
    prompter.size_action("/x/a.pdf", 10, 99, 20, drawn=371)
    assert "371 page(s) had to be drawn" in capsys.readouterr().out
    prompter.size_action("/x/a.cbr", 10, 99, 20)
    assert "byte for byte" in capsys.readouterr().out


# ---------------------------------------------------------------- write.pdf: tag (a PDF stays a PDF)
def make_pdf(path, pages=2):
    import pymupdf

    doc = pymupdf.open()
    for number in range(pages):
        doc.new_page(width=200, height=300).insert_text((20, 50), f"page {number + 1}")
    doc.save(str(path))
    doc.close()
    return str(path)


def embedded_comicinfo(path):
    import pymupdf

    with pymupdf.open(path) as doc:
        return comicinfo.parse_xml(doc.embfile_get("ComicInfo.xml")), doc.metadata, doc.get_xml_metadata()


def test_pdf_tag_writes_the_tags_into_the_pdf_and_keeps_its_bytes(lib, tmp_path):
    path = make_pdf(tmp_path / "a.pdf")
    original = open(path, "rb").read()
    row = registered(lib, path, add_series_album(lib))
    result = Organizer(lib, settings_for(tmp_path, write={"pdf": "tag"})).process(row, WRITE)
    assert result.outcome == WRITTEN and result.dest == path and not os.path.exists(str(tmp_path / "a.cbz"))
    fields, info, xmp = embedded_comicinfo(path)
    assert fields["Title"] == "Redwin de la Forge" and fields["Series"] == "Nains"
    assert info["title"] == "Nains - T1 - Redwin de la Forge" and "Jarry" in info["author"]
    assert "Redwin de la Forge" in xmp and "calibre:series" in xmp
    assert open(path, "rb").read().startswith(original)  # the pages are the original's own bytes
    again = Organizer(lib, settings_for(tmp_path, write={"pdf": "tag"})).process(lib.get_file(path), WRITE)
    assert again.outcome == UNCHANGED


def test_pdf_tag_move_puts_the_pdf_in_the_tree_with_its_extension(lib, tmp_path):
    path = make_pdf(tmp_path / "inbox" / "a.pdf") if (tmp_path / "inbox").mkdir() is None else None
    row = registered(lib, path, add_series_album(lib))
    result = Organizer(lib, settings_for(tmp_path, write={"pdf": "tag"})).process(row, MOVE)
    assert result.outcome == MOVED and result.dest.endswith(".pdf") and not os.path.exists(path)
    assert embedded_comicinfo(result.dest)[0]["Series"] == "Nains"
    assert lib.get_file(result.dest) is not None


def test_pdf_tag_preview_changes_nothing(lib, tmp_path):
    path = make_pdf(tmp_path / "a.pdf")
    before = open(path, "rb").read()
    row = registered(lib, path, add_series_album(lib))
    result = Organizer(lib, settings_for(tmp_path, write={"pdf": "tag"}), pretend=True).process(row, WRITE)
    assert result.outcome == PRETEND and "tag the PDF in place" in result.note and open(path, "rb").read() == before


def test_pdf_skip_still_leaves_the_pdf_alone_and_convert_still_converts(lib, tmp_path):
    path = make_pdf(tmp_path / "a.pdf")
    row = registered(lib, path, add_series_album(lib))
    assert Organizer(lib, settings_for(tmp_path, write={"pdf": "skip"})).process(row, WRITE).outcome == SKIPPED
    assert Organizer(lib, settings_for(tmp_path, write={"pdf": "convert", "delete_original": "no"})).process(row, WRITE).outcome == WRITTEN
    assert os.path.exists(str(tmp_path / "a.cbz"))


def test_pdf_tag_on_an_encrypted_pdf_is_moved_as_it_is_not_failed(lib, tmp_path):
    import pymupdf

    path = str(tmp_path / "secret.pdf")
    doc = pymupdf.open()
    doc.new_page()
    doc.save(path, encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="o", user_pw="u")
    doc.close()
    row = registered(lib, path, add_series_album(lib))
    result = Organizer(lib, settings_for(tmp_path, write={"pdf": "tag"})).process(row, WRITE)
    assert result.outcome == SKIPPED and "can not be tagged" in result.note


def test_verify_tagged_pdf_refuses_a_file_whose_start_changed(tmp_path):
    original, other = make_pdf(tmp_path / "o.pdf"), make_pdf(tmp_path / "t.pdf", pages=3)
    with pytest.raises(archive.ArchiveError):
        archive.verify_tagged_pdf(other, original, b"<ComicInfo/>")


def test_a_cbz_repaired_in_place_keeps_the_damaged_original_in_the_trash(lib, make_damaged_cbz, tmp_path):
    path, _ = make_damaged_cbz()
    before = file_md5(path)
    row = damaged_row(lib, path)
    result = Organizer(lib, settings_for(tmp_path)).repair(row)
    assert result.outcome == REPAIRED and file_md5(path) != before
    (entry,) = lib.trash_entries()
    assert entry["reason"] == "damaged original, repaired in place" and entry["path"] == path
    assert file_md5(entry["trash_path"]) == before  # the very bytes that were replaced
    restored = trash_module.restore(lib, entry["id"])  # beside the repaired file, never over it
    assert restored != path and file_md5(restored) == before and file_md5(path) != before


def test_tagging_a_damaged_cbz_keeps_its_original_too(lib, make_damaged_cbz, tmp_path):
    path, _ = make_damaged_cbz()
    before = file_md5(path)
    result = Organizer(lib, settings_for(tmp_path)).process(damaged_row(lib, path), WRITE)
    assert result.outcome == WRITTEN
    (entry,) = lib.trash_entries()
    assert file_md5(entry["trash_path"]) == before


def test_no_copy_without_use_trash_or_when_nothing_was_replaced(lib, make_damaged_cbz, tmp_path):
    path, _ = make_damaged_cbz()
    Organizer(lib, settings_for(tmp_path, write={"use_trash": False})).repair(damaged_row(lib, path))
    assert lib.trash_entries() == []
    other, _ = make_damaged_cbz()
    Organizer(lib, settings_for(tmp_path), pretend=True).repair(damaged_row(lib, other))
    assert lib.trash_entries() == []  # a preview copies nothing


def test_the_copy_is_dropped_when_the_new_archive_fails_its_check(lib, make_damaged_cbz, tmp_path, monkeypatch):
    path, _ = make_damaged_cbz()
    before = file_md5(path)

    def fails(*args, **kwargs):
        raise archive.ArchiveError("the new archive differs from the source (page count or bytes)")

    monkeypatch.setattr(archive, "verify_cbz", fails)
    result = Organizer(lib, settings_for(tmp_path)).run([damaged_row(lib, path)], WRITE, repair=True)[0]
    assert result.outcome == FAILED and file_md5(path) == before  # the original is untouched
    assert lib.trash_entries() == []  # and no stale copy is left in the trash


def test_a_damaged_file_chosen_by_a_query_is_repaired_in_place_and_its_copy_is_kept(lib, make_damaged_cbz, tmp_path):
    """`bdnex write QUERY` hands the organizer a row of `ls --files` (no `album_id` key): the copy kept in the trash must not need one."""
    path, _ = make_damaged_cbz()
    damaged_row(lib, path)  # registers the file
    row = next(r for r in lib.query([], files=True) if r["path"] == path)
    assert "album_id" not in row  # what a query row looks like
    result = Organizer(lib, settings_for(tmp_path)).process(row, WRITE)
    assert result.outcome == WRITTEN and "repair 1 page(s)" in result.note, result.note
    (entry,) = lib.trash_entries()
    assert entry["path"] == path and "repaired in place" in entry["reason"] and os.path.exists(entry["trash_path"])
    assert entry["md5"]  # the record says what the damaged original was


def _two_files_one_name(lib, make_cbz, tmp_path, answer="replace"):
    org = Organizer(lib, settings_for(tmp_path), FakePrompter(collision=answer))
    a = registered(lib, make_cbz("a.cbz", pages=3), add_series_album(lib))
    first = org.process(a, MOVE)
    b = registered(lib, make_cbz("b.cbz", pages=5), add_series_album(lib, source_id="2"))
    return org, first, b


def test_replacing_a_file_whose_replacement_cannot_be_built_leaves_the_existing_one_alone(lib, make_cbz, tmp_path, monkeypatch):
    """The `replace` answer used to move the existing album to the trash BEFORE the new archive was built: a failure left a hole."""
    org, first, b = _two_files_one_name(lib, make_cbz, tmp_path)
    before = file_md5(first.dest)

    def broken(self, *args, **kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(Organizer, "_build", broken)
    result = org.process(b, MOVE)
    assert result.outcome == FAILED
    assert os.path.exists(first.dest) and file_md5(first.dest) == before  # the album that was there is still there, untouched
    assert lib.get_file(first.dest) is not None and lib.trash_entries() == []  # still in the library, nothing left in the trash
    assert os.path.exists(b["path"])  # and the file that was to replace it is untouched too


def test_a_replacement_interrupted_by_ctrl_c_leaves_the_existing_file_and_no_trash_copy(lib, make_cbz, tmp_path, monkeypatch):
    org, first, b = _two_files_one_name(lib, make_cbz, tmp_path)
    before = file_md5(first.dest)
    monkeypatch.setattr(Organizer, "_build", lambda self, *a, **k: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        org.process(b, MOVE)
    assert file_md5(first.dest) == before and lib.get_file(first.dest) is not None and lib.trash_entries() == []


def test_a_successful_replacement_keeps_the_old_file_in_the_trash_and_says_so(lib, make_cbz, tmp_path):
    org, first, b = _two_files_one_name(lib, make_cbz, tmp_path)
    old = file_md5(first.dest)
    second = org.process(b, MOVE)
    assert second.outcome == MOVED and "replaced is in the trash" in second.note
    (entry,) = lib.trash_entries()
    assert file_md5(entry["trash_path"]) == old and file_md5(second.dest) != old  # the old content is in the trash, the new one in place
    assert lib.get_file(second.dest)["id"] == b["id"] and lib.stats()["files"] == 1


def test_a_file_moved_as_it_is_over_a_taken_name_goes_through_a_temporary_file_and_keeps_the_old_one_in_the_trash(
        lib, make_cbz, make_damaged_cbz, tmp_path):
    settings = settings_for(tmp_path)
    first = Organizer(lib, settings).process(registered(lib, make_cbz("a.cbz", pages=3), add_series_album(lib)), MOVE)
    old = file_md5(first.dest)
    path, _ = make_damaged_cbz(damage="junk")  # can not be repaired: it is moved as it is, into the name the first file has
    junk = file_md5(path)
    prompter = FakePrompter(collision="replace")
    prompter.corrupted_answer = "move"
    result = Organizer(lib, settings, prompter).process(damaged_row(lib, path), MOVE)
    assert result.outcome == MOVED and result.dest == first.dest and not os.path.exists(path)
    assert file_md5(result.dest) == junk  # the new bytes are in place, whole
    (entry,) = lib.trash_entries()
    assert file_md5(entry["trash_path"]) == old  # and the album that was there is in the trash
    assert not [p for p in os.listdir(os.path.dirname(result.dest)) if p.endswith(".bdnex-tmp")]


def test_a_copy_that_comes_out_short_is_never_left_under_the_final_name(tmp_path, monkeypatch):
    source = tmp_path / "a.cbz"
    source.write_bytes(b"x" * 5000)
    dest = tmp_path / "out" / "a.cbz"
    dest.parent.mkdir()
    dest.write_bytes(b"the album that was there")

    def short_copy(src, dst, **kw):
        open(dst, "wb").write(b"x" * 100)  # a full disk, or a dying one: only part of it was written
        return dst

    monkeypatch.setattr(shutil, "copy2", short_copy)
    with pytest.raises(OSError, match="not the size"):
        fileops.copy(source, dest, replace=True)
    assert dest.read_bytes() == b"the album that was there" and source.exists()  # nothing was replaced
    assert os.listdir(dest.parent) == ["a.cbz"]  # and no temporary file is left


def test_a_move_across_file_systems_removes_the_original_only_after_the_copy_is_in_place(tmp_path, monkeypatch):
    source = tmp_path / "a.cbz"
    source.write_bytes(b"y" * 3000)
    dest = tmp_path / "out" / "a.cbz"
    dest.parent.mkdir()
    monkeypatch.setattr(fileops, "_same_device", lambda a, b: False)  # as if the library were on another disk
    fileops.move(source, dest)
    assert dest.read_bytes() == b"y" * 3000 and not source.exists()


def test_writing_over_an_existing_comicinfo_keeps_its_page_types(lib, make_cbz, tmp_path):
    """ComicTagger and Komga write `<Pages>`; the file's other tags are merged, and rewriting used to drop that list."""
    path = make_cbz("a.cbz", pages=3)
    with zipfile.ZipFile(path) as zf:
        members = {n: zf.read(n) for n in zf.namelist()}
    members["ComicInfo.xml"] = (b"<ComicInfo><Title>Mine</Title><Pages><Page Image=\"0\" Type=\"FrontCover\"/>"
                                b"<Page Image=\"1\" Type=\"Story\"/></Pages></ComicInfo>")
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    row = registered(lib, path, add_series_album(lib))
    result = Organizer(lib, settings_for(tmp_path), force=True).process(row, WRITE)  # the database wins the Title
    assert result.outcome == WRITTEN
    with zipfile.ZipFile(path) as zf:
        from xml.etree import ElementTree as ET
        root = ET.fromstring(zf.read("ComicInfo.xml"))
    assert root.find("Title").text != "Mine" and [p.get("Type") for p in root.find("Pages")] == ["FrontCover", "Story"]


def test_a_new_file_keeps_the_permissions_of_the_one_it_replaces(lib, make_cbz, tmp_path):
    path = make_cbz("a.cbz", pages=2)
    os.chmod(path, 0o640)
    row = registered(lib, path, add_series_album(lib))
    assert Organizer(lib, settings_for(tmp_path), force=True).process(row, WRITE).outcome == WRITTEN
    assert os.stat(path).st_mode & 0o777 == 0o640


def test_a_ctrl_c_while_writing_leaves_no_temporary_file(lib, make_cbz, tmp_path, monkeypatch):
    path = make_cbz("a.cbz", pages=2)
    row = registered(lib, path, add_series_album(lib))

    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(archive, "verify_cbz", interrupted)
    with pytest.raises(KeyboardInterrupt):
        Organizer(lib, settings_for(tmp_path), force=True).process(row, WRITE)
    assert not [n for n in os.listdir(tmp_path) if n.endswith(".bdnex-tmp")]


def test_destinations_that_differ_only_by_case_are_not_worked_on_at_once(lib, make_cbz, tmp_path):
    a, b = make_cbz("x.cbz", pages=1), make_cbz("y.cbz", pages=1)
    rows = [{"path": a, "format": "cbz"}, {"path": b, "format": "cbz"}]
    organizer = Organizer(lib, settings_for(tmp_path))
    assert organizer._independent(rows, WRITE, repair=True)[0] == {0, 1}
    rows[1] = {"path": make_cbz("X.cbz", pages=1), "format": "cbr"}  # the repair of `x.cbz` and of `X.cbz.cbr` both end as one file name
    assert organizer._independent(rows, WRITE, repair=True)[0] == set()


def test_the_series_year_option_leaves_the_sites_year_out_of_the_path(lib, make_cbz, tmp_path):
    album = lib.add_album(AlbumInfo("b", "7", "War", series=SeriesInfo("b", "s7", "Batman: Dark Victory (1999)"), volume=1, language="fr"))
    path = make_cbz("a.cbz")
    row = registered(lib, path, album)
    kept = Organizer(lib, settings_for(tmp_path), force=True)._destination(path, "cbz", album, MOVE)
    assert kept.count("(1999)") == 2  # as before: the year is in $series, in the folder and in the name
    stripped = Organizer(lib, settings_for(tmp_path, paths={"series_year": "strip"}), force=True)._destination(path, "cbz", album, MOVE)
    assert "(1999)" not in stripped and stripped.count("Dark Victory") == 2 and stripped.endswith("- T01 - War.cbz")


def test_the_sites_collection_can_be_left_out_and_a_family_gets_one_folder(lib, make_cbz, tmp_path):
    def album(number, series, site):
        return lib.add_album(AlbumInfo("b", number, "T", series=SeriesInfo("b", "s" + number, series), volume=1, language="fr", extra={"edition_fields": {"Collection": site} if site else {}}))

    labelled, family = album("20", "Le lièvre", "Grand Angle"), album("21", "Bételgeuse", "Les mondes d'Ailleurs")
    paths = {lib_id: make_cbz(f"{lib_id}.cbz") for lib_id in (labelled, family)}
    for number, path in paths.items():
        registered(lib, path, number)
    template = {"series": "Series/%ifdef{collection,$collection}/$series/$series - T$volume:02"}

    def folder(number, **options):
        organizer = Organizer(lib, settings_for(tmp_path, paths={**template, **options}), force=True)
        return os.path.relpath(organizer._destination(paths[number], "cbz", number, MOVE), organizer.settings.collection_path).split(os.sep)[1:-1]

    assert folder(labelled) == ["Grand Angle", "Le lièvre"] and folder(family) == ["Les mondes d'Ailleurs", "Bételgeuse"]  # as before: nothing moves by itself
    assert folder(labelled, site_collection="ignore") == ["Le lièvre"] and folder(family, site_collection="ignore") == ["Bételgeuse"]
    assert folder(labelled, families=True) == ["Grand Angle", "Le lièvre"] and folder(family, families=True) == ["Les mondes d'Aldébaran", "Bételgeuse"]
    both = {"families": True, "site_collection": "ignore"}
    assert folder(labelled, **both) == ["Le lièvre"] and folder(family, **both) == ["Les mondes d'Aldébaran", "Bételgeuse"]
    assert folder(family, **both, collections={"series ^Bételgeuse": "Leo"}) == ["Leo", "Bételgeuse"]  # your own rule wins over the list
    assert folder(family, **both, series_year="strip", rewrite={"series .*": "X"}) == ["Les mondes d'Aldébaran", "X"]  # the family is that of the series' own name
    for mine, expected in (("À moi", ["À moi", "Bételgeuse"]), ("", ["Bételgeuse"])):  # ... and what was set by hand, even "none", over everything
        lib.edit_album(family, {"collection": mine})
        assert folder(family, **both, collections={"series ^Bételgeuse": "Leo"}) == expected


def test_collections_rewrite_and_replace_shape_the_destination(lib, make_cbz, tmp_path):
    album = lib.add_album(AlbumInfo("b", "8", "Astérix chez les Quebecois", series=SeriesInfo("b", "s8", "Astérix (Hors Série)"), volume=1,
                                    language="fr"))
    path = make_cbz("Astérix - HS - chez les Quebecois.cbz", directory=tmp_path / "Astérix" / "Astérix - HS")
    paths = {"series": "Series/%ifdef{collection,$collection}/$series/$series - T$volume:02 - $title",
             "collections": {"path .*/Astérix/.*": "Astérix & Obélix"},
             "rewrite": {"series .*Hors Série.*": "Hors Série"},
             "replace": {"é": "e"}}
    dest = Organizer(lib, settings_for(tmp_path, paths=paths), force=True)._destination(path, "cbz", album, MOVE)
    assert dest.endswith("Series/Asterix & Obelix/Hors Serie/Hors Serie - T01 - Asterix chez les Quebecois.cbz"), dest  # replace: every name
    plain = Organizer(lib, settings_for(tmp_path, paths={"series": paths["series"]}), force=True)._destination(path, "cbz", album, MOVE)
    assert "Series/Astérix (Hors Série)/" in plain  # no collection matched: the collection folder is simply not there


def test_the_site_s_own_collection_is_used_when_no_rule_matches_but_a_rule_still_wins(lib, make_cbz, tmp_path):
    album = lib.add_album(AlbumInfo("b", "9", "Episode 1", series=SeriesInfo("b", "s9", "Antarès"), volume=1, language="fr",
                                    extra={"edition_fields": {"Collection": "Les mondes d'Aldébaran", "Cycle": "3"}}))
    path = make_cbz("a.cbz")
    paths = {"series": "Series/%ifdef{collection,$collection}/Cycle $cycle/$series/$series - T$volume:02 - $title"}
    dest = Organizer(lib, settings_for(tmp_path, paths=paths), force=True)._destination(path, "cbz", album, MOVE)
    assert "Series/Les mondes d'Aldébaran/Cycle 3/Antarès/" in dest  # the site's own fields, no rule needed
    overridden = Organizer(lib, settings_for(tmp_path, paths={**paths, "collections": {"series .*Antarès.*": "Overridden"}}),
                           force=True)._destination(path, "cbz", album, MOVE)
    assert "Series/Overridden/Cycle 3/Antarès/" in overridden  # an explicit rule still wins over the site's value


def test_a_hand_set_collection_wins_over_a_rule_and_the_site(lib, make_cbz, tmp_path):
    album = lib.add_album(AlbumInfo("b", "10", "Episode 1", series=SeriesInfo("b", "s10", "Antarès"), volume=1, language="fr",
                                    collection="My Override", cycle="9",
                                    extra={"edition_fields": {"Collection": "Les mondes d'Aldébaran", "Cycle": "3"}}))
    path = make_cbz("b.cbz")
    paths = {"series": "Series/%ifdef{collection,$collection}/Cycle $cycle/$series/$series - T$volume:02 - $title",
            "collections": {"series .*Antarès.*": "Rule Collection"}}
    dest = Organizer(lib, settings_for(tmp_path, paths=paths), force=True)._destination(path, "cbz", album, MOVE)
    assert "Series/My Override/Cycle 9/Antarès/" in dest  # the hand-set values, over both the rule and the site


def test_a_bad_rule_is_refused_when_the_configuration_is_read():
    import pytest

    from bdnex.config import ConfigError

    for bad in ({"collections": {"nofield .*": "x"}}, {"rewrite": {"series (": "x"}}, {"replace": {"(": "x"}}, {"rewrite": {"collection .*": "x"}}):
        with pytest.raises(ConfigError):
            build_settings({"config_version": 2, "paths": bad})


def test_category_is_a_path_field_and_a_version_album_goes_to_the_versions_folder(lib, make_cbz, tmp_path):
    main = lib.add_album(AlbumInfo("b", "20", "Naruto 1", series=SeriesInfo("b", "s20", "Naruto"), volume=1, language="fr", category="Manga"))
    version = lib.add_album(AlbumInfo("manual", "v1", "Naruto 1 N&B", series=SeriesInfo("b", "s20", "Naruto"), volume=1, language="fr",
                                      category="Manga"))
    lib.set_relation(version, main, "version")
    path = make_cbz("n.cbz")
    paths = {"series": "$category/$series/$series - T$volume:02 - $title"}
    organizer = Organizer(lib, settings_for(tmp_path, paths=paths), force=True)
    assert organizer._destination(path, "cbz", main, MOVE).endswith("Manga/Naruto/Naruto - T01 - Naruto 1.cbz")
    spare = organizer._destination(path, "cbz", version, MOVE)
    assert spare.endswith("Manga/Naruto/_versions/Naruto - T01 - Naruto 1 N&B.cbz"), spare


# ------------------------------------------------------------------ found by mutation testing: when a lone spare is promoted
def test_a_lone_spare_is_promoted_only_when_nothing_else_is_or_would_be_the_main_file(lib, make_cbz, tmp_path):
    org = Organizer(lib, settings_for(tmp_path), FakePrompter())
    album = add_series_album(lib)
    only = registered(lib, make_cbz("only.cbz", pages=3), album)
    free = str(tmp_path / "nowhere" / "main.cbz")
    assert org._lone_spare(only["path"], album, free) is True  # the only file of its album and the place is free
    other = registered(lib, make_cbz("other.cbz", pages=4), album)  # a main file of the same album
    assert org._lone_spare(only["path"], album, free) is False
    lib.set_file_fields(other["path"], spare=1)  # ... which is a spare itself: no main file left
    assert org._lone_spare(only["path"], album, free) is True
    occupied = make_cbz("occupied.cbz", pages=5)  # a file already sits where the main file would go (unknown to the library)
    assert org._lone_spare(only["path"], album, occupied) is False
    assert org._lone_spare(only["path"], album, only["path"]) is True  # that place is its own


def test_the_pdf_xmp_carries_every_field_the_site_gives():
    xmp = archive.pdf_xmp({"Title": "Redwin", "Writer": "Jarry, Nicolas", "Summary": "Un nain", "Publisher": "Soleil", "Genre": "Fantasy",
                           "LanguageISO": "fr", "Year": 2015, "Series": "Nains", "Number": 1})
    for expected in ("<dc:creator><rdf:Seq><rdf:li>Jarry</rdf:li><rdf:li>Nicolas</rdf:li></rdf:Seq></dc:creator>",
                     "<dc:publisher><rdf:Bag><rdf:li>Soleil</rdf:li></rdf:Bag></dc:publisher>",
                     "<dc:subject><rdf:Bag><rdf:li>Fantasy</rdf:li></rdf:Bag></dc:subject>",
                     "<dc:language><rdf:Bag><rdf:li>fr</rdf:li></rdf:Bag></dc:language>",
                     "<rdf:li>2015</rdf:li>", "Un nain", "<rdf:value>Nains</rdf:value>", "<calibreSI:series_index>1</calibreSI:series_index>"):
        assert expected in xmp, expected
    bare = archive.pdf_xmp({"Title": "Redwin"})
    assert "dc:creator" not in bare and "dc:publisher" not in bare and "dc:language" not in bare and "calibre:series" not in bare


def test_delete_originals_flag_trashes_the_converted_original_without_asking(lib, tmp_path):
    from bdnex.ui import write_cmd
    src = str(tmp_path / "old.cbr")
    shutil.copy(BD_CBR, src)
    registered(lib, src, add_oneshot(lib))
    settings = settings_for(tmp_path, write={"delete_original": "ask"})
    parser = write_cmd.build_parser("write")
    assert parser.parse_args(["--force", "--delete-originals"]).delete_originals is True
    organizer = Organizer(lib, settings, prompter=None, force=True)
    assert organizer._delete_wanted(src, str(tmp_path / "old.cbz"), WRITE, True) is False  # --force alone keeps it
    settings.write.delete_original = "yes"  # what the flag sets
    assert organizer._delete_wanted(src, str(tmp_path / "old.cbz"), WRITE, True) is True


def test_a_run_nobody_watches_says_how_far_it_is(capsys):
    """The web page and a pipe have no bar: `… n of N file(s) done` lines (only when the number grows) are what a progress bar reads."""
    import io
    from bdnex.organizer.organizer import FileResult
    from bdnex.ui import write_cmd

    rows = [{"path": f"/x/{n}.cbz"} for n in "abc"]

    class Fake:
        pretend, prompter = False, None

        def run(self, rows, mode, progress=None, on_result=None, workers=1, on_busy=None, repair=False, on_count=None):
            progress("[1/3] a.cbz")
            on_count(0, 3); on_count(2, 3); on_count(2, 3)  # (the same number twice: said once)
            for number, row in enumerate(rows, start=1):
                progress(f"[{number}/3] {row['path']}")
                on_result(number, 3, FileResult(row["path"], "moved", dest=row["path"]))
            return []

    out = io.StringIO()
    write_cmd._run_files(Fake(), rows, MOVE, out, "/x", "move", workers=2)
    said = [line for line in out.getvalue().splitlines() if line.startswith("…")]
    assert said == ["… 0 of 3 file(s) done", "… 2 of 3 file(s) done", "… 3 of 3 file(s) done"]


def test_a_file_written_with_the_old_spelling_of_the_names_is_rewritten_without_a_question(lib, make_cbz, tmp_path):
    """Before, credits were `Last, First`: Komga read two people. That file is not in conflict with the database: same people, new spelling."""
    album_id = add_series_album(lib)
    album = lib.get_album(album_id)
    legacy = comicinfo.album_to_fields(album, 3, legacy=True)  # (3 pages: what make_cbz writes)
    assert any("," in value for role, value in legacy.items() if role in comicinfo.CREDIT_FIELDS)  # the fixture has a "Last, First" credit
    xml = comicinfo.build_xml(legacy)
    path = existing_xml_cbz(make_cbz, tmp_path, xml)
    prompter = FakePrompter(conflict="file")  # if it were asked, "file" would keep the old spelling
    row = registered(lib, path, album_id)
    result = Organizer(lib, settings_for(tmp_path), prompter).process(row, WRITE)
    assert result.outcome == WRITTEN and not prompter.asked, (result.outcome, result.note, prompter.asked)
    written = comicinfo_of(path)
    for role in comicinfo.CREDIT_FIELDS:
        if role in legacy:
            assert written[role] == comicinfo.album_to_fields(album, 3)[role]


def test_a_file_repair_would_lose_pages_of_is_marked_to_download_again(lib, make_damaged_cbz, tmp_path):
    """A repair never drops a page: a page whose data is gone means a new copy, and the file says so (`attr:download_again`)."""
    path, _ = make_damaged_cbz(damage="junk")
    row = damaged_row(lib, path)
    before = file_md5(path)
    assert Organizer(lib, settings_for(tmp_path), pretend=True).repair(row).outcome == FAILED
    assert "download_again" not in lib.attrs_of("file", lib.get_file(path)["id"])  # a preview marks nothing
    result = Organizer(lib, settings_for(tmp_path)).repair(row)
    assert result.outcome == FAILED and "can not be repaired" in result.note and file_md5(path) == before
    assert "p01.jpg" in lib.attrs_of("file", lib.get_file(path)["id"])["download_again"]
    assert [r["path"] for r in lib.query(["attr:download_again"], files=True)] == [path]


def test_a_zip_cut_short_has_no_list_of_pages_so_it_is_not_repaired(lib, make_cbz, tmp_path):
    """The directory of a zip is at its end: cut short, nothing says which pages it held, so nothing can be called complete."""
    whole = make_cbz("whole.cbz")
    cut = tmp_path / "cut.cbz"
    cut.write_bytes(open(whole, "rb").read()[:-60])
    row = damaged_row(lib, str(cut))
    assert row["corrupted"] == 1
    result = Organizer(lib, settings_for(tmp_path)).repair(row)
    assert result.outcome == FAILED and "download it again" in result.note
    assert "download_again" in lib.attrs_of("file", lib.get_file(str(cut))["id"])


def test_a_repaired_file_loses_its_download_again_mark(lib, make_damaged_cbz, tmp_path):
    path, _ = make_damaged_cbz()
    row = damaged_row(lib, path)
    lib.set_attr("file", lib.get_file(path)["id"], "download_again", "old")
    assert Organizer(lib, settings_for(tmp_path)).repair(row).outcome == REPAIRED
    assert "download_again" not in lib.attrs_of("file", lib.get_file(path)["id"])


# ------------------------------------------------- several files of one album
def _two_files(tmp_path, lib, make_cbz):
    """A main file in its place and a spare version in the spare versions folder, as `move` leaves them."""
    settings = settings_for(tmp_path)
    album = add_series_album(lib)
    paths = [make_cbz(f"{name}.cbz", pages=pages, directory=str(tmp_path / "in")) for name, pages in (("a", 3), ("b", 4))]
    for path, spare in zip(paths, (0, 1)):
        lib.add_file(path, album)
        lib.set_file_fields(path, spare=spare)
    organizer = Organizer(lib, settings, force=True)
    organizer.run(lib.query([], files=True), MOVE)
    return settings, organizer, album


def _by_pages(lib):
    """``{pages: (path, spare)}``: which file is which, wherever it went."""
    return {row["page_count"]: (row["path"], bool(lib.get_file(row["path"])["spare"])) for row in lib.query([], files=True)}


@pytest.mark.parametrize("only_the_new_main", [False, True])
def test_the_file_made_main_takes_the_place_of_the_old_one(tmp_path, lib, make_cbz, only_the_new_main):
    """It found the old one (now a spare) in its place, took that for a clash, and ended up a spare version too: no main file left."""
    _, organizer, _ = _two_files(tmp_path, lib, make_cbz)
    old_place = _by_pages(lib)[3][0]
    new_main = _by_pages(lib)[4][0]
    for row in lib.query([], files=True):  # what Duplicates → Keep does: that one is the main file, the others are spares
        lib.set_file_fields(row["path"], spare=int(row["path"] != new_main))
    rows = sorted(lib.query([], files=True), key=lambda row: row["page_count"], reverse=True)  # the new main first
    organizer.run(rows[:1] if only_the_new_main else rows, MOVE)
    files = _by_pages(lib)
    assert files[4] == (old_place, False)
    assert files[3][1] and "_versions" in files[3][0]
    assert all(os.path.exists(path) for path, _ in files.values())


def test_spare_versions_stay_where_they_are(tmp_path, lib, make_cbz):
    """The second spare, ``name (2)``, was renamed ``(3)`` by the next `move`, back to ``(2)`` by the one after, and so on."""
    _, organizer, album = _two_files(tmp_path, lib, make_cbz)
    third = make_cbz("c.cbz", pages=5, directory=str(tmp_path / "in"))
    lib.add_file(third, album)
    lib.set_file_fields(third, spare=1)
    organizer.run(lib.query([], files=True), MOVE)
    before = _by_pages(lib)
    assert before[5][0].endswith(" (2).cbz")
    assert [r.outcome for r in organizer.run(lib.query([], files=True), MOVE)] == [UNCHANGED] * 3
    assert _by_pages(lib) == before


def test_move_gives_an_album_with_only_spare_files_its_main_file_back(tmp_path, lib, make_cbz):
    settings = settings_for(tmp_path)
    album = add_series_album(lib)
    for name, pages in (("a", 3), ("b", 4)):
        path = make_cbz(f"{name}.cbz", pages=pages, directory=str(tmp_path / "in"))
        lib.add_file(path, album)
        lib.set_file_fields(path, spare=1)
    Organizer(lib, settings, force=True).run(lib.query([], files=True), MOVE)
    files = _by_pages(lib)
    assert not files[4][1] and "_versions" not in files[4][0]  # the one with the most pages
    assert files[3][1] and "_versions" in files[3][0]


def test_files_that_could_get_one_name_are_not_moved_side_by_side(tmp_path, lib, make_cbz):
    """A second main file finds its place taken and goes to the spare versions folder, where the spare version is going too: two workers
    picked the same free name at the same moment and one file was written over the other."""
    settings, organizer, album = _two_files(tmp_path, lib, make_cbz)
    other = make_cbz("c.cbz", pages=5, directory=str(tmp_path / "in"))
    lib.add_file(other, album)  # a second "main": its planned place is the album's, not the spare folder
    spare = make_cbz("d.cbz", pages=6, directory=str(tmp_path / "in"))
    lib.add_file(spare, album)
    lib.set_file_fields(spare, spare=1)
    new = [row for row in lib.query([], files=True) if row["path"] in (other, spare)]
    assert len(new) == 2 and organizer._independent(new, MOVE) == (set(), set())


def test_two_files_of_one_name_trashed_at_the_same_time_are_both_kept(tmp_path, lib, monkeypatch):
    """Two workers trashing a ``T01.cbr`` each: both saw the name free, and the second overwrote the first."""
    settings = settings_for(tmp_path)
    paths = []
    for name in ("one", "two"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "T01.cbr").write_text(name)
        paths.append(str(tmp_path / name / "T01.cbr"))
    real = trash_module.fileops.move

    def the_other_one_comes_in_between(source, destination, **how):
        monkeypatch.setattr(trash_module.fileops, "move", real)
        trash_module.move_to_trash(lib, settings, paths[1], "test")
        return real(source, destination, **how)

    monkeypatch.setattr(trash_module.fileops, "move", the_other_one_comes_in_between)
    trash_module.move_to_trash(lib, settings, paths[0], "test")
    kept = [open(entry["trash_path"]).read() for entry in lib.trash_entries()]
    assert sorted(kept) == ["one", "two"]


def test_a_file_that_can_not_be_trashed_leaves_nothing_behind(tmp_path, lib, monkeypatch):
    settings = settings_for(tmp_path)
    (tmp_path / "a.cbz").write_text("a")

    def fails(source, destination, **how):
        raise OSError("no")

    monkeypatch.setattr(trash_module.fileops, "move", fails)
    with pytest.raises(OSError):
        trash_module.move_to_trash(lib, settings, str(tmp_path / "a.cbz"), "test")
    assert (tmp_path / "a.cbz").read_text() == "a" and lib.trash_entries() == []
    assert not [p for p in settings.trash_path.rglob("*") if p.is_file()]


def test_a_lone_spare_whose_place_is_taken_by_another_album_stays_put(tmp_path, lib, make_cbz):
    """Two albums with one name: the second one's file is kept as a spare. It is alone on its album, so each `move` made it the main file again,
    found the place taken, and numbered it against its own path: ``name.cbz`` then ``name (2).cbz`` then ``name.cbz``, on every run."""
    org = Organizer(lib, settings_for(tmp_path), FakePrompter(), force=True)
    org.process(registered(lib, make_cbz("a.cbz", pages=3), add_series_album(lib)), MOVE)
    second = registered(lib, make_cbz("b.cbz", pages=5), add_series_album(lib, source_id="2"))
    placed = org.process(second, MOVE).dest
    assert os.sep + "_versions" + os.sep in placed
    for _ in range(4):
        results = Organizer(lib, settings_for(tmp_path), FakePrompter(), force=True).run(lib.query([], files=True), MOVE)
        assert [r.outcome for r in results] == [UNCHANGED, UNCHANGED]
        assert os.path.exists(placed) and lib.get_file(placed) is not None


def test_a_title_longer_than_the_disk_allows_is_cut_and_the_file_is_moved(tmp_path, lib, make_cbz):
    """The template keeps a name to 120 *characters*, but a file name is limited in *bytes*: 120 Japanese or Cyrillic-and-accent letters are over 255, and the move failed."""
    settings = settings_for(tmp_path)
    org = Organizer(lib, settings, FakePrompter(), force=True)
    row = registered(lib, make_cbz("a.cbz", pages=3), add_series_album(lib, title="日" * 120))
    result = org.process(row, MOVE)
    assert result.outcome == MOVED, result.note
    limit = os.pathconf(tmp_path, "PC_NAME_MAX")
    assert os.path.exists(result.dest) and len(os.path.basename(result.dest).encode()) <= limit - 5
    again = Organizer(lib, settings, FakePrompter(), force=True).run(lib.query([], files=True), MOVE)
    assert [r.outcome for r in again] == [UNCHANGED]  # (and it stays where it is: the cut name is the same every time)


# ------------------------------------------------------------------ how many files at once
def test_big_archives_get_fewer_workers_when_memory_is_short(monkeypatch):
    from bdnex.importer import pipeline
    from bdnex.organizer import organizer as org

    monkeypatch.setattr(org.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(pipeline, "memory_limit_mb", lambda: 3000)  # a small machine: 3 GB
    monkeypatch.setattr(pipeline, "memory_free_mb", lambda cgroup=None: None)
    assert org.auto_workers() == 4  # nothing known of the files: the usual
    small = [{"size": 10 * 2 ** 20}] * 6
    big = [{"size": 350 * 2 ** 20}] * 6
    assert org.auto_workers(small) == 4  # ten megabyte files fit four times over
    assert org.auto_workers(big) < 4 and org.auto_workers(big) >= 1  # 350 MB x 3 each: three do not fit in 3 GB less what the system keeps
    monkeypatch.setattr(pipeline, "memory_limit_mb", lambda: 400)
    assert org.auto_workers(big) == 1  # never fewer than one


def test_a_worker_runs_below_the_users_programs(monkeypatch, tmp_path):
    from bdnex.organizer import organizer as org

    niced = []
    monkeypatch.setattr(org, "_WORKER", None)  # (put back when the test ends)
    monkeypatch.setattr(org.os, "nice", lambda n: niced.append(n))
    settings = build_settings({"config_version": 2, "collection_path": str(tmp_path), "library": str(tmp_path / "l.sqlite")})[0]
    org._init_worker(settings, True, "batch")
    assert niced == [org.WORKER_NICE] and org.WORKER_NICE > 0


# ------------------------------------------------ `move` does only what a file needs, and `--as-is` only moves
def _tagged_in_place(lib, make_cbz, tmp_path, name="a.cbz"):
    """A CBZ whose tags are already right, in a folder that is not where the template puts it."""
    src = make_cbz(name, pages=3)
    row = registered(lib, src, add_series_album(lib))
    assert Organizer(lib, settings_for(tmp_path)).process(row, WRITE).outcome == WRITTEN
    return src, lib.get_file(src)


def _no_rebuild(monkeypatch):
    """Anything that reads the pictures or writes an archive fails the test."""
    def boom(*args, **kwargs):
        raise AssertionError("the archive was rebuilt")
    monkeypatch.setattr(archive, "read_entries", boom)
    monkeypatch.setattr(Organizer, "_build", boom)


def test_a_cbz_whose_tags_are_up_to_date_is_moved_not_rebuilt(lib, make_cbz, tmp_path, monkeypatch):
    src, row = _tagged_in_place(lib, make_cbz, tmp_path)
    before = file_md5(src)
    _no_rebuild(monkeypatch)
    result = Organizer(lib, settings_for(tmp_path)).process(row, MOVE)
    expected = str(tmp_path / "library" / "Series" / "Nains" / "Nains - T01 - Redwin de la Forge.cbz")
    assert result.outcome == MOVED and result.dest == expected and "not rebuilt" in result.note
    assert file_md5(expected) == before and not os.path.exists(src)  # the same bytes
    assert lib.get_file(expected)["md5"] == before and lib.get_file(src) is None  # the library follows
    assert comicinfo_of(expected)["Series"] == "Nains"


def test_a_cbz_whose_tags_changed_is_still_rebuilt_on_a_move(lib, make_cbz, tmp_path, monkeypatch):
    src = make_cbz("stale.cbz", pages=3)  # never written: no ComicInfo.xml
    row = registered(lib, src, add_series_album(lib))
    built = []
    real = Organizer._build
    monkeypatch.setattr(Organizer, "_build", lambda self, *a, **k: built.append(a[0]) or real(self, *a, **k))
    result = Organizer(lib, settings_for(tmp_path)).process(row, MOVE)
    assert result.outcome == MOVED and len(built) == 1 and "not rebuilt" not in result.note
    assert comicinfo_of(result.dest)["Series"] == "Nains"  # tags written on the way


def test_the_preview_says_whether_the_archive_would_be_rebuilt(lib, make_cbz, tmp_path):
    src, row = _tagged_in_place(lib, make_cbz, tmp_path)
    assert "the archive is not rebuilt" in Organizer(lib, settings_for(tmp_path), pretend=True).process(row, MOVE).note
    stale = registered(lib, make_cbz("stale.cbz", pages=2), add_series_album(lib, source_id="2", volume=2))
    note = Organizer(lib, settings_for(tmp_path), pretend=True).process(stale, MOVE).note
    assert "write ComicInfo.xml" in note and "not rebuilt" not in note


def test_as_is_moves_a_cbz_byte_for_byte_and_writes_no_tags(lib, make_cbz, tmp_path, monkeypatch):
    src = make_cbz("plain.cbz", pages=3)  # no ComicInfo.xml
    before = file_md5(src)
    row = registered(lib, src, add_series_album(lib))
    _no_rebuild(monkeypatch)
    result = Organizer(lib, settings_for(tmp_path), as_is=True).process(row, MOVE)
    assert result.outcome == MOVED and "--as-is" in result.note and file_md5(result.dest) == before
    assert "ComicInfo.xml" not in zip_names(result.dest) and not os.path.exists(src)
    assert result.dest.endswith("Nains - T01 - Redwin de la Forge.cbz")  # in the place the template says


def test_as_is_keeps_a_cbr_a_cbr_even_when_the_config_converts_them(lib, tmp_path, monkeypatch):
    settings = settings_for(tmp_path)
    assert settings.write.cbr == "convert" and settings.write.format_preferred == "cbz"
    src = tmp_path / "inbox" / "x.cbr"
    src.parent.mkdir()
    src.write_bytes(b"Rar!\x1a\x07\x00" + b"\0" * 64)  # looks like a RAR; it is never opened
    row = registered(lib, str(src), add_series_album(lib))
    _no_rebuild(monkeypatch)
    result = Organizer(lib, settings, as_is=True).process(row, MOVE)
    assert result.outcome == MOVED and result.dest.endswith(".cbr") and os.path.exists(result.dest) and not src.exists()


def test_as_is_preview_says_so_and_changes_nothing(lib, make_cbz, tmp_path):
    src = make_cbz("plain.cbz", pages=3)
    row = registered(lib, src, add_series_album(lib))
    result = Organizer(lib, settings_for(tmp_path), pretend=True, as_is=True).process(row, MOVE)
    assert result.outcome == PRETEND and "move as it is" in result.note and os.path.exists(src)


def test_as_is_leaves_a_write_alone(lib, make_cbz, tmp_path):
    row = registered(lib, make_cbz("plain.cbz", pages=3), add_series_album(lib))
    assert Organizer(lib, settings_for(tmp_path), as_is=True).process(row, WRITE).outcome == SKIPPED





def test_a_damaged_cbz_is_never_moved_as_it_is_because_its_tags_look_right(lib, make_damaged_cbz, tmp_path, monkeypatch):
    """The quick way of a CBZ with up-to-date tags looks at its headers only: a file marked damaged must be repaired first, never just moved."""
    path, _ = make_damaged_cbz()
    monkeypatch.setattr(archive, "peek", lambda *a, **k: (_ for _ in ()).throw(AssertionError("a damaged file took the quick way")))
    result = Organizer(lib, settings_for(tmp_path)).process(damaged_row(lib, path), MOVE)
    assert result.outcome == MOVED
    with zipfile.ZipFile(result.dest) as zf:
        assert zf.testzip() is None  # repaired on the way


def test_a_write_that_fails_on_a_damaged_archive_marks_the_file_damaged_in_the_library(lib, make_damaged_cbz, tmp_path):
    """A file read before the check that reads every page back was never marked: the failure at write time said so, and the library kept saying nothing."""
    path, _ = make_damaged_cbz()
    row = damaged_row(lib, path)
    with lib.conn:
        lib.conn.execute("UPDATE files SET corrupted = 0 WHERE path = ?", (lib._store(path),))  # (as the library recorded it)
    row = lib.get_file(path)
    assert row["corrupted"] == 0
    result = Organizer(lib, settings_for(tmp_path)).run([row], WRITE)[0]
    assert result.outcome == FAILED and "bdnex repair" in result.note
    assert lib.get_file(path)["corrupted"] == 1


def test_a_failure_that_is_not_damage_does_not_mark_the_file(lib, make_cbz, tmp_path):
    path = make_cbz()
    row = damaged_row(lib, path)
    gone = {**row, "path": str(tmp_path / "gone.cbz")}  # (a file that is not there: not a damaged archive)
    result = Organizer(lib, settings_for(tmp_path)).run([gone], WRITE)[0]
    assert result.damaged is False and lib.get_file(path)["corrupted"] == 0


def test_write_workers_follow_what_the_whole_machine_has_free(monkeypatch, tmp_path):
    """The container may have 5 GB and the host 0.5 GB left (40 minutes of a frozen machine): one file at a time then, however small the files."""
    from bdnex.importer import pipeline
    from bdnex.organizer import organizer as org

    monkeypatch.setattr(org.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(pipeline, "memory_limit_mb", lambda: 5000)
    monkeypatch.setattr(pipeline, "memory_free_mb", lambda cgroup=None: 4500)
    rows = [{"size": 100 * 2 ** 20}] * 6
    assert org.auto_workers(rows) == 4
    meminfo = tmp_path / "meminfo"
    meminfo.write_text("MemAvailable:   530000 kB\n")
    monkeypatch.setattr(pipeline, "_MEMINFO", str(meminfo))
    assert org.auto_workers(rows) == 1
