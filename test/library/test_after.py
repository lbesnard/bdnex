"""One folder at a time of the collection as it will be after a move."""

from bdnex.library.after import level

PLANNED = {1: "Series/Nains/T01.cbz", 2: "Series/Nains/T02.cbz", 3: "Series/charlotte/T03.cbz", 4: "OneShot/Billy/Billy.cbz", 5: "loose.cbz"}
PATHS = {1: "Series/Nains/T01.cbz", 2: "inbox/nains 2.cbr", 3: "inbox/c3.cbr", 4: "inbox/billy.cbz", 5: "loose.cbz", 6: "inbox/zzz.cbz", 7: "inbox/aaa.cbz"}


def test_the_top_has_the_folders_with_their_counts_and_the_files_that_are_there():
    top = level(PLANNED, PATHS, [1, 2, 3, 4, 5])
    assert top["folders"] == [{"name": "OneShot", "path": "OneShot", "files": 1, "moving": 1}, {"name": "Series", "path": "Series", "files": 3, "moving": 2}]
    assert top["files"] == [5] and top["total"] == 5 and top["moving"] == 3


def test_a_folder_is_opened_by_its_path_and_names_are_in_order_whatever_the_case():
    series = level(PLANNED, PATHS, PLANNED, "Series")
    assert [f["path"] for f in series["folders"]] == ["Series/charlotte", "Series/Nains"] and series["files"] == []
    nains = level(PLANNED, PATHS, PLANNED, "Series/Nains/")
    assert nains["files"] == [1, 2] and (nains["total"], nains["moving"]) == (2, 1)


def test_a_folder_whose_name_starts_like_another_is_not_inside_it():
    planned = {1: "Series/Nains/a.cbz", 2: "Series/Nains d'ici/b.cbz"}
    assert level(planned, {1: "x", 2: "y"}, [1, 2], "Series/Nains")["files"] == [1]


def test_only_the_files_of_the_selection_are_counted():
    top = level(PLANNED, PATHS, [2])
    assert top["folders"] == [{"name": "Series", "path": "Series", "files": 1, "moving": 1}] and top["total"] == 1


def test_a_file_with_no_destination_is_unplaced_and_one_the_library_lost_is_nothing():
    found = level(PLANNED, PATHS, [1, 6, 7, 999])
    assert found["unplaced"] == [7, 6] and found["total"] == 1
