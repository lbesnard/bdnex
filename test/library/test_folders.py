"""The folder tree of the review screen: counts, colours, inconsistent folders, marking a folder reviewed."""

import pytest

from bdnex.library import AlbumInfo, Library, SeriesInfo
from bdnex.library import folders as fo
from bdnex.library.review_batch import CHECKED


def album(lib, n, series=None, title=None):
    return lib.add_album(AlbumInfo("b", str(n), title or f"T{n}", series=SeriesInfo("b", f"s-{series}", series) if series else None,
                                   volume=n if series else None))


def put(lib, path, album_id=None, checked=False):
    with lib.conn:
        file_id = lib.conn.execute("INSERT INTO files(path, album_id, md5, size, format) VALUES (?, ?, 'm', 1, 'cbz')",
                                   (path, album_id)).lastrowid
    if checked:
        lib.set_attr("file", file_id, CHECKED, "keep")
    return file_id


@pytest.fixture
def lib(tmp_path):
    return Library(":memory:", root=tmp_path)


def test_a_folder_is_green_when_confirmed_and_otherwise_takes_the_colour_of_its_worst_file(lib):
    a, b = album(lib, 1, "Tintin"), album(lib, 2, "Tintin")
    put(lib, "Series/Tintin/1.cbz", a, checked=True)
    put(lib, "Series/Tintin/2.cbz", b, checked=True)
    put(lib, "Series/Klezmer/1.cbz", a, checked=True)
    put(lib, "Series/Klezmer/2.cbz", b)
    with lib.conn:
        lib.conn.execute("INSERT INTO import_log(path, outcome, score, album_id) VALUES ('Series/Klezmer/2.cbz', 'tagged', 80.0, ?)", (b,))  # a medium match
    put(lib, "Series/Bayou/1.cbz", a)
    with lib.conn:
        lib.conn.execute("INSERT INTO import_log(path, outcome, score, album_id) VALUES ('Series/Bayou/1.cbz', 'tagged', 96.0, ?)", (a,))
    root = fo.build(fo.progress(lib))
    series = fo.find(root, "Series")
    assert (series.total, series.below_checked, series.status) == (5, 3, fo.MEDIUM)  # the worst file not confirmed is orange
    assert fo.find(root, "Series/Tintin").status == fo.DONE
    assert fo.find(root, "Series/Klezmer").status == fo.MEDIUM
    assert fo.find(root, "Series/Bayou").status == fo.AUTO  # a strong match, not confirmed yet
    assert fo.find(root, "Series/Nothing") is None
    assert [n.name for n in series.sorted_children()] == ["Bayou", "Klezmer", "Tintin"]
    assert fo.find(root, "Series/Tintin").label() == "Tintin  2/2"


def test_a_folder_with_many_children_is_shown_in_letter_groups(lib):
    for n in range(fo.MANY + 5):
        put(lib, f"OneShot/{'A' if n % 2 else 'b'}{n}/x.cbz")
    one = fo.find(fo.build(fo.progress(lib)), "OneShot")
    groups = one.shown_children()
    assert [g.name for g in groups] == ["A", "B"] and all(g.group for g in groups)
    assert sum(len(g.shown_children()) for g in groups) == fo.MANY + 5  # a group shows its folders as they are
    assert sum(g.total for g in groups) == one.total


def test_inconsistent_folders_name_the_reason(lib):
    one, two = album(lib, 1, "Tintin"), album(lib, 2, "Tintin - Divers")
    shot = album(lib, 3)
    put(lib, "Series/Tintin/1.cbz", one)
    put(lib, "Series/Tintin/2.cbz", two)
    put(lib, "Series/Mixed/1.cbz", one)
    put(lib, "Series/Mixed/2.cbz", shot)
    put(lib, "Series/Fine/1.cbz", one)
    assert fo.inconsistent(lib) == {"Series/Tintin": "2 series names", "Series/Mixed": "series and one-shots mixed"}


def test_marking_a_folder_reviewed_keeps_flagged_matches_and_touches_nothing_else(lib):
    a = album(lib, 1, "Tintin")
    flagged, free, done = put(lib, "Series/Tintin/1.cbz", a), put(lib, "Series/Tintin/2.cbz"), put(lib, "Series/Tintin/3.cbz", a, True)
    other = put(lib, "Series/Other/1.cbz", a)
    lib.flag_review(lib._resolve("Series/Tintin/1.cbz"), "doubtful")
    assert fo.mark_reviewed(lib, "Series/Tintin") == 2
    assert lib.attrs_of("file", flagged)[CHECKED] == "keep" and lib.attrs_of("file", free)[CHECKED] == "leave"
    assert lib.get_file(lib._resolve("Series/Tintin/1.cbz"))["review"] is None  # kept: the flag goes
    assert lib.get_file(lib._resolve("Series/Tintin/2.cbz"))["album_id"] is None
    assert CHECKED not in lib.attrs_of("file", other) and lib.attrs_of("file", done)[CHECKED] == "keep"
    assert fo.mark_reviewed(lib, "Series/Tintin") == 0  # again: nothing left to mark


def test_marking_a_folder_again_clears_a_flag_that_came_back_on_a_file_you_confirmed(lib):
    a = album(lib, 1, "Tintin")
    done = put(lib, "Series/Tintin/1.cbz", a, True)
    lib.flag_review(lib._resolve("Series/Tintin/1.cbz"), "the cover differs")  # flagged after the confirmation
    assert fo.mark_reviewed(lib, "Series/Tintin") == 0 and lib.get_file(lib._resolve("Series/Tintin/1.cbz"))["review"] is None
    assert lib.attrs_of("file", done)[CHECKED] == "keep"


def test_not_recursive_leaves_the_subfolders_alone(lib):
    put(lib, "Series/Tintin/1.cbz")
    put(lib, "Series/Tintin/Bonus/1.cbz")
    assert fo.mark_reviewed(lib, "Series/Tintin", recursive=False) == 1


def test_red_is_a_file_to_look_at_and_confirming_it_turns_it_green_even_without_an_album(lib):
    a = album(lib, 1, "Aama")
    for n in (1, 2):
        put(lib, f"Series/Aama/{n}.cbz", a)
        with lib.conn:
            lib.conn.execute("INSERT INTO import_log(path, outcome, score, album_id) VALUES (?, 'tagged', 95.0, ?)", (f"Series/Aama/{n}.cbz", a))
    put(lib, "Series/Loose/1.cbz")  # no album
    flagged = put(lib, "Series/Doubt/1.cbz", a)
    with lib.conn:
        lib.conn.execute("UPDATE files SET review = 'cover differs' WHERE id = ?", (flagged,))
    seen = put(lib, "Series/Seen/1.cbz")  # no album, but you said there is none online: confirmed
    lib.set_attr("file", seen, CHECKED, "leave")
    unlinked = put(lib, "Series/Unlinked/1.cbz")  # you unlinked it: that is not a confirmation
    lib.set_attr("file", unlinked, CHECKED, "unlink")
    root = fo.build(fo.progress(lib))
    assert fo.find(root, "Series/Aama").status == fo.AUTO and fo.find(root, "Series/Aama").label() == "Aama  0/2"
    assert fo.find(root, "Series/Loose").status == fo.PROBLEM and fo.find(root, "Series/Doubt").status == fo.PROBLEM
    assert fo.find(root, "Series/Seen").status == fo.DONE
    assert fo.find(root, "Series/Unlinked").status == fo.PROBLEM
    assert fo.find(root, "Series").status == fo.PROBLEM and fo.find(root, "Series").below_issues == 3
    assert fo.find(root, "Series/Loose").label() == "Loose  0/1  !1"


def plan_of(lib, **dests):
    """A made-up `move` plan: file name -> where it would go."""
    return {row["id"]: dests[row["path"].rsplit("/", 1)[-1]] for row in lib.conn.execute("SELECT id, path FROM files") if row["path"].rsplit("/", 1)[-1] in dests}


def test_a_folder_of_one_series_that_would_land_in_two_folders_is_to_check(lib):
    a, b = album(lib, 1, "Fell"), album(lib, 2, "Fell")
    put(lib, "Comics/fell/1.cbz", a)
    put(lib, "Comics/fell/2.cbz", b)
    plan = plan_of(lib, **{"1.cbz": "Series/Fell/Fell - T01.cbz", "2.cbz": "Series/Fell (2005)/Fell - T02.cbz"})
    found = fo.to_check(lib, plan)
    assert found == {"Comics/fell": {"reason": "2 destination folders", "series": ["Fell"], "dests": ["Series/Fell", "Series/Fell (2005)"], "fine": False}}
    same = plan_of(lib, **{"1.cbz": "Series/Fell/Fell - T01.cbz", "2.cbz": "Series/Fell/Fell - T02.cbz"})
    assert fo.to_check(lib, same) == {}  # one series, one destination: nothing to say


def test_several_series_names_and_series_mixed_with_one_shots_are_said_too(lib):
    put(lib, "Batman/1.cbz", album(lib, 1, "Batman A"))
    put(lib, "Batman/2.cbz", album(lib, 2, "Batman B"))
    put(lib, "Mixed/1.cbz", album(lib, 3, "Tintin"))
    put(lib, "Mixed/2.cbz", album(lib, 4, None, title="Un seul tome"))
    put(lib, "Mixed/3.cbz", album(lib, 5, "Tintin"))
    plan = plan_of(lib, **{"1.cbz": "S/x/1.cbz", "2.cbz": "S/x/2.cbz", "3.cbz": "S/x/3.cbz"})
    found = fo.to_check(lib, plan)
    assert found["Batman"]["reason"] == "2 series names" and found["Batman"]["series"] == ["Batman A", "Batman B"]
    assert found["Mixed"]["reason"] == "series and one-shots mixed"


def test_spare_versions_and_versions_of_another_album_are_left_out_and_so_are_one_shots_alone(lib):
    main, child = album(lib, 1, "Bleach"), album(lib, 2, "Bleach")
    put(lib, "Manga/Bleach/1.cbz", main)
    put(lib, "Manga/Bleach/1 N&B.cbz", child)
    lib.set_relation(main, child, "version")  # goes to the spare versions folder by design
    spare = put(lib, "Manga/Bleach/1 bis.cbz", main)
    lib.conn.execute("UPDATE files SET spare = 1 WHERE id = ?", (spare,))
    lib.conn.commit()
    put(lib, "OneShot/a.cbz", album(lib, 3, None, title="A"))
    put(lib, "OneShot/b.cbz", album(lib, 4, None, title="B"))
    plan = plan_of(lib, **{"1.cbz": "Series/Bleach/1.cbz", "1 N&B.cbz": "_versions/Series/Bleach/1.cbz", "1 bis.cbz": "_versions/Series/Bleach/1 bis.cbz",
                           "a.cbz": "OneShot/A.cbz", "b.cbz": "OneShot/B.cbz"})
    assert fo.to_check(lib, plan) == {}  # the spare and the version go where they should; two one-shots in a folder are each their own folder


def test_a_folder_marked_fine_stays_listed_but_does_not_count_and_the_tree_carries_the_counts(lib):
    put(lib, "A/1.cbz", album(lib, 1, "X"))
    put(lib, "A/2.cbz", album(lib, 2, "Y"))
    put(lib, "B/1.cbz", album(lib, 3, "Z"))
    put(lib, "B/2.cbz", album(lib, 4, "W"))
    plan = plan_of(lib, **{"1.cbz": "S/1.cbz", "2.cbz": "S/2.cbz"})
    fo.set_fine(lib, "A", True)
    assert fo.fine_folders(lib) == {"A"}
    found = fo.to_check(lib, plan, fo.fine_folders(lib))
    assert found["A"]["fine"] is True and found["B"]["fine"] is False
    root = fo.build(fo.progress(lib))
    assert fo.annotate(root, found) == 1  # only B needs a look
    assert root.children["A"].check == "2 series names" and root.children["A"].fine and root.children["A"].below_check == 0
    assert root.children["B"].below_check == 1 and root.below_check == 1
    fo.set_fine(lib, "A", False)
    assert fo.fine_folders(lib) == set()
