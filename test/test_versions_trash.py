"""Comparing versions of an album, and the trash."""

import io
import os
import shutil

import pytest
import yaml

from bdnex import trash
from bdnex.config import build_settings
from bdnex.library import AlbumInfo, Library, SeriesInfo
from bdnex.ui import trash_cmd
from bdnex.versions import (DIFFERENT, IDENTICAL, KEEP_EXISTING, KEEP_NEW, PROBABLY_SAME, SAME_BOOK, FileFacts,
                            best_of, compare, facts_of, lacks_pages, relation, scores, table)

PREFER = ["cbz", "cbr", "pdf"]


PAGE = 0x5A5A5A5A5A5A5A5A  # a hash of a real page: 32 bits set (a flat one would prove nothing)


def facts(**kw):
    base = dict(path="/c/a.cbz", format="cbz", size=100 * 1048576, pages=20, corrupted=False, md5="aa", cover=PAGE)
    return FileFacts(**{**base, **kw})


# ----------------------------------------------------------------------- comparing
def test_identical_bytes_are_recognised_whatever_the_name():
    assert relation(facts(), facts(path="/d/b.cbz")) == IDENTICAL


def test_same_pages_and_same_cover_is_the_same_book_in_another_container():
    assert relation(facts(), facts(format="cbr", md5="bb", cover=PAGE ^ 0b11)) == SAME_BOOK


def test_same_pages_without_a_cover_to_compare_is_only_probably_the_same():
    assert relation(facts(), facts(md5="bb", cover=None)) == PROBABLY_SAME


def test_a_blank_or_uniform_first_page_proves_nothing_either_way():
    """Two different books with a black cover hash alike (distance 0), and two scans of one book may differ: neither says anything."""
    assert relation(facts(cover=0), facts(md5="bb", cover=0)) == PROBABLY_SAME
    assert relation(facts(), facts(md5="bb", cover=(1 << 64) - 1)) == PROBABLY_SAME
    assert relation(facts(cover=0), facts(md5="bb", cover=0, pages=21)) == DIFFERENT  # the page count still tells


def test_another_cover_or_page_count_is_a_different_version():
    far = PAGE ^ ((1 << 40) - 1)
    assert relation(facts(), facts(md5="bb", cover=far)) == DIFFERENT
    assert relation(facts(), facts(md5="bb", pages=21)) == DIFFERENT


@pytest.mark.parametrize("existing, new, expected, reason", [
    (facts(), facts(md5="b", path="/n.cbz"), KEEP_EXISTING, "nothing tells them apart"),            # a tie keeps what is there
    (facts(format="cbr"), facts(md5="b"), KEEP_NEW, "cbz is preferred to cbr"),
    (facts(), facts(format="cbr", md5="b"), KEEP_EXISTING, "cbz is preferred to cbr"),
    (facts(pages=20), facts(pages=24, md5="b"), KEEP_NEW, "24 pages against 20"),
    (facts(pages=24), facts(pages=20, md5="b"), KEEP_EXISTING, "24 pages against 20"),
    (facts(corrupted=True, pages=30), facts(pages=20, md5="b"), KEEP_NEW, "the existing file is damaged"),
    (facts(), facts(corrupted=True, pages=30, md5="b"), KEEP_EXISTING, "the new file is damaged"),
])
def test_the_suggestion(existing, new, expected, reason):
    result = compare([existing], new, PREFER)
    assert result.suggestion == expected and reason in result.reason


def test_with_several_existing_versions_the_best_one_is_the_reference():
    versions = [facts(format="pdf", path="/c/a.pdf"), facts(format="cbz", path="/c/b.cbz", pages=30)]
    assert compare(versions, facts(pages=25, md5="n"), PREFER).suggestion == KEEP_EXISTING


def test_the_table_lays_the_files_side_by_side():
    text = table(compare([facts(path="/lib/Series/a.cbz")], facts(path="/dl/a.cbr", format="cbr", md5="b"), PREFER), root="/lib")
    assert "existing  " in text and "Series/a.cbz" in text and "/lib/Series" not in text  # relative to the library
    assert "new       /dl/a.cbr" in text and "cbr · 20 pages · 100.0 MiB · ok" in text
    assert "same book" in text and "suggested: keep the existing file" in text


def test_the_table_stays_readable_with_long_paths_and_several_versions():
    long = "/very/long/" + "folder/" * 12 + "a.cbz"
    text = table(compare([facts(path="/lib/a.cbz"), facts(path="/lib/_versions/a.cbz", spare=True, pages=10)],
                         facts(path=long, md5="n"), PREFER), root="/lib")
    assert "existing 1" in text and "existing 2" in text and "spare version" in text and long in text
    assert max(len(line) for line in text.splitlines() if "·" in line) < 60  # details never get stretched by a path


def test_facts_of_a_registered_and_a_new_file(make_cbz):
    library = Library(":memory:")
    registered, fresh = make_cbz("a.cbz", pages=4), make_cbz("b.cbz", pages=6)
    library.add_file(registered)
    one, two = facts_of(library, registered), facts_of(library, fresh)
    assert (one.pages, one.format, two.pages) == (4, "cbz", 6) and one.md5 != two.md5 and library.get_file(fresh) is None


# --------------------------------------------------------------------------- trash
@pytest.fixture
def lib_env(tmp_path, make_cbz):
    root = tmp_path / "comics"
    root.mkdir()
    settings = build_settings({"config_version": 2, "collection_path": str(root), "library": str(tmp_path / "l.sqlite")})[0]
    library = Library.for_settings(settings)
    album = library.add_album(AlbumInfo("b", "1", "T", series=SeriesInfo("b", "s", "S"), volume=1))
    path = root / "S" / "T.cbr"
    path.parent.mkdir()
    shutil.copy(make_cbz("x.cbz"), path)
    library.add_file(str(path), album)
    return settings, library, str(path), album, root


def test_moving_to_the_trash_keeps_the_file_and_a_record(lib_env):
    settings, library, path, album, root = lib_env
    entry = trash.move_to_trash(library, settings, path, "replaced by x")
    assert not os.path.exists(path) and library.get_file(path) is None
    (record,) = library.trash_entries()
    assert record["id"] == entry and record["album_id"] == album and record["reason"] == "replaced by x"
    assert record["path"] == path and record["trash_path"].startswith(str(root / ".bdnex-trash")) and os.path.exists(record["trash_path"])
    assert record["format"] == "cbz" and record["size"] > 0 and record["md5"]  # detected from the content


def test_two_files_with_the_same_name_do_not_overwrite_each_other_in_the_trash(lib_env, make_cbz):
    settings, library, path, album, root = lib_env
    trash.move_to_trash(library, settings, path, "one")
    again = root / "S" / "T.cbr"
    shutil.copy(make_cbz("y.cbz", pages=5), again)
    library.add_file(str(again), album)
    trash.move_to_trash(library, settings, str(again), "two")
    paths = [e["trash_path"] for e in library.trash_entries()]
    assert len(set(paths)) == 2 and all(os.path.exists(p) for p in paths)


def test_a_file_the_library_does_not_know_can_be_trashed_too(lib_env, make_cbz):
    settings, library, _, _, root = lib_env
    stray = root / "stray.cbz"
    shutil.copy(make_cbz("s.cbz"), stray)
    trash.move_to_trash(library, settings, str(stray), "in the way")
    assert library.trash_entries()[0]["album_id"] is None and not stray.exists()


def test_restore_puts_it_back_and_registers_it(lib_env):
    settings, library, path, album, root = lib_env
    entry = trash.move_to_trash(library, settings, path, "r")
    assert trash.restore(library, entry) == path
    assert os.path.exists(path) and library.get_file(path)["album_id"] == album and library.trash_entries() == []


def test_restore_never_overwrites(lib_env, make_cbz):
    settings, library, path, album, root = lib_env
    entry = trash.move_to_trash(library, settings, path, "r")
    shutil.copy(make_cbz("n.cbz"), path)  # something else took the place
    restored = trash.restore(library, entry)
    assert restored != path and restored.endswith("T (2).cbr") and os.path.exists(path) and os.path.exists(restored)


def test_restoring_something_that_vanished_drops_its_record(lib_env):
    settings, library, path, _, _ = lib_env
    entry = trash.move_to_trash(library, settings, path, "r")
    os.remove(library.get_trash(entry)["trash_path"])
    assert trash.restore(library, entry) is None and library.trash_entries() == []
    with pytest.raises(KeyError):
        trash.restore(library, entry)


def test_emptying_deletes_files_records_and_the_dated_folders(lib_env):
    settings, library, path, _, root = lib_env
    trash.move_to_trash(library, settings, path, "r")
    count, freed = trash.empty(library, library.trash_entries())
    assert count == 1 and freed > 0 and library.trash_entries() == []
    assert list((root / ".bdnex-trash").iterdir()) == []


def test_old_entries_can_be_selected_by_age(lib_env):
    settings, library, path, _, _ = lib_env
    trash.move_to_trash(library, settings, path, "r")
    assert library.trash_entries(older_than_days=30) == []
    library.conn.execute("UPDATE trash SET trashed = datetime('now', '-40 days')")
    assert len(library.trash_entries(older_than_days=30)) == 1


def test_scans_do_not_see_the_trash(lib_env):
    settings, library, path, _, root = lib_env
    trash.move_to_trash(library, settings, path, "r")
    from bdnex.library.scan import iter_comic_files
    assert list(iter_comic_files(str(root))) == []


def test_without_a_library_folder_the_trash_sits_beside_the_database(tmp_path):
    settings = build_settings({"config_version": 2, "library": str(tmp_path / "db" / "l.sqlite")})[0]
    assert settings.trash_path == tmp_path / "db" / "trash"


# ------------------------------------------------------------------------- command
@pytest.fixture
def cmd(tmp_path, monkeypatch, make_cbz):
    root = tmp_path / "comics"
    root.mkdir()
    conf = tmp_path / "bdnex.yaml"
    conf.write_text(yaml.safe_dump({"config_version": 2, "collection_path": str(root), "library": str(tmp_path / "l.sqlite")}))
    monkeypatch.setenv("BDNEX_CONFIG", str(conf))
    settings = build_settings(yaml.safe_load(conf.read_text()))[0]
    with Library.for_settings(settings) as library:
        path = root / "a.cbz"
        shutil.copy(make_cbz("a.cbz"), path)
        library.add_file(str(path))
        trash.move_to_trash(library, settings, str(path), "replaced by Downloads/a.cbr")
    return root, path


class Answer:
    def __init__(self, value):
        self.value = value

    def confirm(self, message):
        return self.value


def run(argv, answer=True):
    out = io.StringIO()
    return trash_cmd.run(argv, out=out, prompter=Answer(answer)), out.getvalue()


def test_listing_shows_the_reason_and_where_it_is(cmd):
    code, text = run([])
    assert code == 0 and "replaced by Downloads/a.cbr" in text and "1 file(s)" in text and ".bdnex-trash" in text
    assert "--restore" in text


def test_restore_command(cmd):
    root, path = cmd
    code, text = run(["--restore", "1", "-n"])
    assert "Would restore" in text and not path.exists()
    code, text = run(["--restore", "1"])
    assert code == 0 and path.exists() and "Restored" in text
    assert run(["--restore", "1"])[0] == 1


def test_empty_command_asks_and_deletes(cmd):
    root, path = cmd
    assert run(["--empty"], answer=False)[0] == 1 and len(list((root / ".bdnex-trash").rglob("*.cbz"))) == 1
    code, text = run(["--empty", "-y"])
    assert code == 0 and "Deleted 1 file(s)" in text and not list((root / ".bdnex-trash").rglob("*.cbz"))
    assert "empty" in run([])[1].lower()


def test_empty_older_than_keeps_recent_files(cmd):
    root, _ = cmd
    code, text = run(["--empty", "--older-than", "30", "-y"])
    assert "Nothing to empty" in text and len(list((root / ".bdnex-trash").rglob("*.cbz"))) == 1


def test_trash_place_and_reimport_need_restore():
    import pytest
    from bdnex.ui import trash_cmd
    for flag in ("--place", "--reimport"):
        with pytest.raises(SystemExit):
            trash_cmd.run([flag])


def test_the_table_says_how_sharp_each_file_is_and_a_sharper_scan_wins_a_tie():
    from bdnex.versions import KEEP_NEW

    old = facts(path="/lib/a.cbz", pages=20, dpi=100)
    new = facts(path="/dl/a.cbz", pages=20, dpi=210)
    comparison = compare([old], new, ["cbz", "cbr", "pdf"])
    text = table(comparison)
    assert "~100 dpi (low)" in text and "~210 dpi (good)" in text
    assert comparison.suggestion == KEEP_NEW and "sharper" in comparison.reason and "~210 dpi" in comparison.reason


def test_a_file_nobody_measured_never_loses_to_one_that_was():
    from bdnex.versions import KEEP_EXISTING

    comparison = compare([facts(path="/lib/a.cbz", pages=20)], facts(path="/dl/a.cbz", pages=20, dpi=300), ["cbz", "cbr", "pdf"])
    assert comparison.suggestion == KEEP_EXISTING and "sharper" not in comparison.reason  # (an old library has no numbers yet)


def pick(*files, prefer=PREFER):
    """The name of the file `best_of` keeps, why, and the totals (``None``: out)."""
    files = [facts(**{"path": f"/c/{i}", "md5": str(i), **f}) for i, f in enumerate(files)]
    at, why, found = best_of(files, prefer)
    return at, why, [s.total for s in found]


MB = 1048576


@pytest.mark.parametrize("files, best, reason", [
    # sharpness first: a clearly sharper file wins whatever holds it, a PDF too
    ([dict(dpi=150), dict(dpi=240)], 1, "sharper"),
    ([dict(dpi=110, size=60 * MB), dict(dpi=250, format="pdf")], 1, "sharper"),
    ([dict(dpi=110), dict(dpi=250, format="pdf")], 0, "a PDF that is not 20% bigger than the CBZ"),  # ... but a PDF has to be clearly the bigger file
    ([dict(size=100 * MB), dict(size=119 * MB, format="pdf")], 0, "not 20% bigger"),
    ([dict(size=100 * MB), dict(size=120 * MB, format="pdf")], 1, "larger: 120.0 MiB against 100.0 MiB"),
    ([dict(size=50 * MB, format="cbr"), dict(size=100 * MB), dict(size=110 * MB, format="pdf")], 1, "larger"),  # (against the biggest of the others)
    ([dict(dpi=250, size=100 * MB), dict(dpi=150, size=130 * MB, format="pdf")], 0, "sharper"),  # bigger only lets it compete
    ([dict(size=100 * MB, corrupted=True), dict(size=90 * MB, format="pdf")], 1, "damaged"),  # a good PDF replaces a damaged CBZ
    ([dict(size=100 * MB, pages=10), dict(size=90 * MB, format="pdf")], 0, "not 20% bigger"),  # (fewer pages: a person looks)
    ([dict(dpi=320, size=90 * MB), dict(dpi=600, size=80 * MB)], 0, "larger"),  # over 300 dpi, more is not a better read
    # then the size, which used to count for nothing
    ([dict(dpi=190, size=30 * MB), dict(dpi=185, size=200 * MB)], 1, "larger: 200.0 MiB against 30.0 MiB"),
    ([dict(size=30 * MB), dict(size=200 * MB, format="cbr")], 1, "larger"),  # CBZ or CBR: the same pictures, the size decides
    # a few pages are a cover, blank pages or a scanner's own: they only settle what nothing else does; the best score wins, and with many more pages too it says so
    ([dict(pages=46, dpi=240), dict(pages=47, dpi=120)], 0, "sharper"),
    ([dict(pages=46), dict(pages=47)], 1, "47 pages against 46"),
    ([dict(pages=54, dpi=165, size=43 * MB, format="cbr"), dict(pages=49, dpi=447, size=116 * MB, format="cbr")], 1, "sharper"),
    ([dict(pages=56, dpi=96, size=8 * MB, format="pdf"), dict(pages=53, dpi=449, size=98 * MB, format="cbr")], 1, "a PDF"),
    ([dict(pages=180, dpi=300), dict(pages=200, dpi=120)], 0, "sharper"),
    ([dict(pages=179, dpi=300), dict(pages=200, dpi=120)], 0, "sharper"),  # (a poor scan does not win for its pages: a person looks)
    ([dict(pages=60, dpi=300), dict(pages=53, dpi=200)], 0, "sharper: ~300 dpi (high) against ~200 dpi (good); 60 pages against 53"),
    ([dict(pages=54, dpi=300, format="cbr"), dict(pages=46, format="pdf")], 0, "a PDF that is not 20% bigger than the CBR; 54 pages against 46"),
    # an enlarged scan has more pixels and shows no more; alone or beside another one, it is weighed as any file
    ([dict(dpi=490, size=190 * MB, enlarged=True), dict(dpi=245, size=222 * MB, format="cbr")], 1, "an enlarged scan"),
    ([dict(dpi=330, enlarged=True), dict(dpi=330, format="cbr")], 1, "an enlarged scan"),  # (a point for the CBZ is not enough)
    ([dict(dpi=240, enlarged=True), dict(dpi=120, enlarged=True)], 0, "sharper"),
    ([dict(dpi=250, size=200 * MB, enlarged=True), dict(dpi=100, size=50 * MB)], 0, "larger"),
    # never a file that is damaged or gone
    ([dict(corrupted=True, dpi=300, pages=48), dict(dpi=100, pages=20)], 1, "damaged"),
    ([dict(missing=True, dpi=300), dict(dpi=100)], 1, "not on the disk"),
])
def test_the_file_with_the_best_score_is_the_one_to_keep(files, best, reason):
    for order in (files, files[::-1]):  # which file comes first changes nothing
        at, why, _ = pick(*order)
        assert order[at] == files[best] and reason in why
        assert "pdf is preferred" not in why


@pytest.mark.parametrize("pages, others, lacks", [(49, 54, False), (45, 50, False), (48, 54, True), (225, 450, True), (450, 225, False), (None, 40, False), (0, 40, False), (40, None, False)])
def test_a_file_lacks_pages_when_it_has_over_ten_percent_fewer(pages, others, lacks):
    assert lacks_pages(pages, others) == lacks


def test_an_import_never_offers_to_replace_a_file_by_one_with_many_fewer_pages():
    short, full = facts(path="/n/a.cbz", pages=48, dpi=300, md5="b"), facts(pages=60, dpi=120)
    for existing, new, which in ((full, short, "new"), (short, full, "existing")):
        found = compare([existing], new, PREFER)
        assert found.suggestion == KEEP_EXISTING and found.reason == f"the {which} file has the better score and fewer pages (48 against 60): look at both"
    assert compare([short], facts(pages=60, dpi=400), PREFER).suggestion == KEEP_NEW  # (the better score and more pages)
    assert compare([facts(pages=60, corrupted=True)], short, PREFER).suggestion == KEEP_NEW  # (the good copy of a damaged file)


def test_an_enlarged_scan_is_known_by_the_name_it_has_or_had(make_cbz):
    library = Library(":memory:")
    path = make_cbz("Homicide (UpScale 3840px).cbz")
    library.add_file(path)
    tidy = os.path.join(os.path.dirname(path), "Homicide - T01.cbz")
    os.rename(path, tidy)
    library.move_file(path, tidy)
    assert facts_of(library, tidy).enlarged and facts_of(library, make_cbz("b up-scaled.cbz")).enlarged
    assert not facts_of(library, make_cbz("Upside down, scale 1.cbz")).enlarged


def test_an_enlarged_scan_never_wins_by_a_point_or_two():
    enlarged, original = facts(path="/n/a.cbz", dpi=330, enlarged=True), facts(path="/n/b.cbr", dpi=330, format="cbr")
    assert [score.total for score in scores([enlarged, original], PREFER)] == [98, 99]
    assert compare([original], enlarged, PREFER).suggestion == KEEP_EXISTING and compare([enlarged], original, PREFER).suggestion == KEEP_NEW  # (at an import)
    # 5 points or more is another matter: size 25 against 20
    for size, totals in ((80, [100, 95]), (84, [95, 96])):
        assert [score.total for score in scores([facts(dpi=300, enlarged=True), facts(dpi=300, size=size * MB)], PREFER)] == totals


def test_the_points_of_a_score():
    at, why, totals = pick(dict(dpi=200, size=100 * MB), dict(dpi=100, size=50 * MB, format="pdf", pages=19))
    assert (at, totals) == (0, [100, None])
    at, why, totals = pick(dict(dpi=200, size=100 * MB), dict(dpi=100, size=50 * MB, format="cbr", pages=19))
    # sharpness 25 of 50, format 19 of 20, size 12.5 of 25, pages 2.5 of 5
    assert (at, totals) == (0, [100, 59]) and why.startswith("100 points against 59: sharper: ~200 dpi (good) against ~100 dpi (low), larger: 100.0 MiB against 50.0 MiB")
    assert pick(dict(), dict(format="cbr"))[2] == [100, 98]


def test_your_own_order_of_formats_is_followed():
    assert pick(dict(), dict(format="pdf"), prefer=["pdf", "cbz", "cbr"])[0] == 1
    assert pick(dict(format="cbz"), dict(format="cbr"), prefer=["pdf", "cbr", "cbz"])[0] == 1
    assert pick(dict(format="pdf"), dict(format="cbr"), prefer=["cbz", "pdf", "cbr"])[0] == 0
    assert pick(dict(format="pdf", dpi=300), dict(format="cbr", dpi=290), prefer=["cbz", "cbr"])[0] == 1  # (a PDF you did not list comes last)
    assert pick(dict(format="cbr"), dict(format="cbz"), prefer=["cbz"])[0] == 1


def test_what_is_not_known_for_every_file_is_not_counted():
    at, why, totals = pick(dict(size=100 * MB), dict(dpi=300, size=90 * MB))
    assert at == 0 and totals == [100, 95] and "sharpness not compared" in why
    assert pick(dict(pages=None), dict(pages=30))[2] == [100, 100]
    # ... but one that is out anyway does not hide what the others are worth
    assert pick(dict(corrupted=True), dict(dpi=100), dict(dpi=250))[2] == [None, 70, 100]


def test_a_fault_they_all_have_does_not_tell_them_apart():
    assert pick(dict(corrupted=True, pages=10), dict(corrupted=True, pages=20))[0] == 1
    assert pick(dict(missing=True, dpi=100), dict(missing=True, dpi=200))[0] == 1


def test_a_tie_keeps_the_main_file_then_the_first():
    assert pick(dict(spare=True), dict(), dict())[0] == 1
    assert pick(dict(), dict())[:2] == (0, "nothing tells them apart; sharpness not compared (not measured for every file)")
    assert "the same bytes" in pick(dict(md5="x"), dict(md5="x"))[1]
    even = pick(dict(dpi=300, size=80 * MB), dict(dpi=270, size=100 * MB))
    assert even[2][0] == even[2][1] and "as good as each other" in even[1]
    assert "as good as each other" in pick(dict(size=100 * MB, format="cbr", dpi=200), dict(size=96 * MB, dpi=200))[1]  # (each better at one small thing)
    assert pick(dict())[:2] == (0, "the only file")


def test_a_new_file_must_be_better_than_a_spare_one_not_as_good():
    assert compare([facts(spare=True)], facts(path="/n", md5="n"), PREFER).suggestion == KEEP_EXISTING
