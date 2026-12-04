"""Merging people and renaming one: the credits move, the old spelling is remembered (so the next import does not make it again), and undo takes it back."""

import pytest

from bdnex.library import AlbumInfo, Library, SeriesInfo, journal


@pytest.fixture
def lib(tmp_path):
    with Library(tmp_path / "lib.sqlite") as library:
        yield library


def album(lib, n, credits):
    return lib.add_album(AlbumInfo("bedetheque", str(n), f"Album {n}", series=SeriesInfo("bedetheque", "1", "Druuna"), volume=n, credits=credits))


def person(lib, name):
    row = lib.conn.execute("SELECT id FROM people WHERE name = ?", (name,)).fetchone()
    return row["id"] if row else None


def credits_of(lib, album_id):
    return sorted((r["role"], r["name"]) for r in lib.conn.execute(
        "SELECT c.role, p.name FROM album_credits c JOIN people p ON p.id = c.person_id WHERE c.album_id = ?", (album_id,)))


def test_merging_two_spellings_moves_every_credit_and_removes_the_other(lib):
    one = album(lib, 1, {"Writer": ["Serpieri, Paolo Eleuteri"], "Penciller": ["Serpieri, Paolo Eleuteri"]})
    two = album(lib, 2, {"Writer": ["Serpieri"], "Colorist": ["Serpieri"]})
    three = album(lib, 3, {"Writer": ["Serpieri, Paolo Eleuteri", "Serpieri"]})  # both spellings on one album and role
    done = lib.merge_people(person(lib, "Serpieri, Paolo Eleuteri"), [person(lib, "Serpieri")])
    assert done["merged"] == 1 and person(lib, "Serpieri") is None
    assert credits_of(lib, two) == [("Colorist", "Serpieri, Paolo Eleuteri"), ("Writer", "Serpieri, Paolo Eleuteri")]
    assert credits_of(lib, three) == [("Writer", "Serpieri, Paolo Eleuteri")]  # one credit, not two
    assert credits_of(lib, one) == [("Penciller", "Serpieri, Paolo Eleuteri"), ("Writer", "Serpieri, Paolo Eleuteri")]
    assert lib.conn.execute("SELECT COUNT(*) FROM people").fetchone()[0] == 1


def test_the_merged_spelling_is_remembered_so_the_next_import_credits_the_person_chosen(lib):
    album(lib, 1, {"Writer": ["Serpieri, Paolo Eleuteri"]})
    album(lib, 2, {"Writer": ["Serpieri"]})
    lib.merge_people(person(lib, "Serpieri, Paolo Eleuteri"), [person(lib, "Serpieri")])
    again = album(lib, 4, {"Writer": ["serpieri"]})  # an album page read later, the old spelling (any case)
    assert credits_of(lib, again) == [("Writer", "Serpieri, Paolo Eleuteri")] and person(lib, "serpieri") is None
    album(lib, 2, {"Writer": ["Serpieri"]})  # the page of an album already known, read again
    assert person(lib, "Serpieri") is None


def test_renaming_keeps_the_old_name_as_another_spelling_and_asking_for_the_old_one_finds_him(lib):
    album(lib, 1, {"Writer": ["Serpieri"]})
    pid = person(lib, "Serpieri")
    assert lib.rename_person(pid, "  Paolo   Serpieri ") == {"id": pid, "name": "Paolo Serpieri", "merged": False}
    assert person(lib, "Serpieri") is None
    later = album(lib, 2, {"Writer": ["Serpieri"]})
    assert credits_of(lib, later) == [("Writer", "Paolo Serpieri")]
    # renamed back: the name is his again, and no alias stands in its way
    lib.rename_person(pid, "Serpieri")
    assert lib.conn.execute("SELECT COUNT(*) FROM person_aliases WHERE alias = 'Serpieri'").fetchone()[0] == 0
    assert credits_of(lib, later) == [("Writer", "Serpieri")]


def test_renaming_to_a_name_that_is_taken_makes_the_two_one_person(lib):
    one = album(lib, 1, {"Writer": ["Moebius"]})
    two = album(lib, 2, {"Writer": ["Jean Giraud"]})
    got = lib.rename_person(person(lib, "Jean Giraud"), "Moebius")
    assert got["merged"] is True and got["name"] == "Moebius" and got["id"] == person(lib, "Moebius")
    assert credits_of(lib, two) == [("Writer", "Moebius")] and credits_of(lib, one) == [("Writer", "Moebius")]
    later = album(lib, 3, {"Writer": ["Jean Giraud"]})  # the old name found in a page read later
    assert credits_of(lib, later) == [("Writer", "Moebius")] and person(lib, "Jean Giraud") is None


def test_refused_requests_change_nothing(lib):
    album(lib, 1, {"Writer": ["A"]})
    with pytest.raises(ValueError):
        lib.rename_person(person(lib, "A"), "   ")
    with pytest.raises(LookupError):
        lib.merge_people(person(lib, "A"), [9999])
    with pytest.raises(LookupError):
        lib.merge_people(9999, [person(lib, "A")])
    assert lib.merge_people(person(lib, "A"), [person(lib, "A")]) == {"merged": 0, "credits": 0}  # himself: nothing to do
    assert person(lib, "A") is not None


def test_a_merge_is_one_step_that_undo_takes_back_and_redo_does_again(lib):
    album(lib, 1, {"Writer": ["Serpieri, Paolo Eleuteri"]})
    two = album(lib, 2, {"Writer": ["Serpieri"]})
    with journal.record(lib, "Merge 1 person"):
        lib.merge_people(person(lib, "Serpieri, Paolo Eleuteri"), [person(lib, "Serpieri")])
    assert person(lib, "Serpieri") is None
    journal.undo(lib)
    assert person(lib, "Serpieri") is not None and credits_of(lib, two) == [("Writer", "Serpieri")]
    assert lib.conn.execute("SELECT COUNT(*) FROM person_aliases").fetchone()[0] == 0
    journal.redo(lib)
    assert person(lib, "Serpieri") is None and credits_of(lib, two) == [("Writer", "Serpieri, Paolo Eleuteri")]


def test_the_list_of_people_says_the_other_spellings_of_each(lib):
    album(lib, 1, {"Writer": ["Serpieri, Paolo Eleuteri"]})
    album(lib, 2, {"Writer": ["Serpieri"]})
    lib.merge_people(person(lib, "Serpieri, Paolo Eleuteri"), [person(lib, "Serpieri")])
    (item,) = lib.people_summary()["items"]
    assert item["name"] == "Serpieri, Paolo Eleuteri" and item["also"] == ["Serpieri"] and item["albums"] == 2


def test_a_name_is_found_by_its_words_in_any_order_as_the_pickers_of_the_forms_ask(lib):
    album(lib, 1, {"Writer": ["Serpieri, Paolo Eleuteri"]})
    album(lib, 2, {"Writer": ["Moebius"], "Colorist": ["Serpieri, Paolo Eleuteri"]})
    found = lambda text: [p["name"] for p in lib.people_summary(text)["items"]]  # noqa: E731
    assert found("paolo serp") == ["Serpieri, Paolo Eleuteri"]
    assert found("Serpieri, Paolo") == ["Serpieri, Paolo Eleuteri"] and found("eleuteri paolo serpieri") == ["Serpieri, Paolo Eleuteri"]
    assert found("serp moeb") == [] and found("") == ["Serpieri, Paolo Eleuteri", "Moebius"] and found("  ,  ") == found("")
    assert lib.people_summary("paolo serp")["count"] == 1 and lib.people_summary("100%")["count"] == 0  # (a % is a letter, not a wildcard)


def names_of(lib, album_id, role):
    return sorted(n for r, n in credits_of(lib, album_id) if r == role)


def test_splitting_one_person_into_two_gives_both_every_credit_and_removes_him(lib):
    one = album(lib, 1, {"Writer": ["Moebius, Giraud"], "Penciller": ["Moebius, Giraud"]})
    two = album(lib, 2, {"Writer": ["Moebius, Giraud", "Jodorowsky"]})
    done = lib.split_person(person(lib, "Moebius, Giraud"), ["Moebius", "Giraud, Jean"])
    assert [p["name"] for p in done["people"]] == ["Moebius", "Giraud, Jean"] and done["credits"] == 3
    assert person(lib, "Moebius, Giraud") is None
    assert names_of(lib, one, "Writer") == ["Giraud, Jean", "Moebius"] and names_of(lib, one, "Penciller") == ["Giraud, Jean", "Moebius"]
    assert names_of(lib, two, "Writer") == ["Giraud, Jean", "Jodorowsky", "Moebius"]


def test_a_name_that_is_already_someones_is_reused_and_a_new_one_made(lib):
    one = album(lib, 1, {"Writer": ["A B"]})
    album(lib, 2, {"Writer": ["Moebius"]})
    moebius = person(lib, "Moebius")
    done = lib.split_person(person(lib, "A B"), ["Moebius", "Nouveau"])
    assert done["people"][0]["id"] == moebius and person(lib, "Nouveau") is not None
    assert names_of(lib, one, "Writer") == ["Moebius", "Nouveau"]
    assert lib.conn.execute("SELECT COUNT(*) FROM people WHERE name = 'Moebius'").fetchone()[0] == 1


def test_a_split_is_remembered_so_the_old_name_credits_both_again(lib):
    album(lib, 1, {"Writer": ["Moebius, Giraud"]})
    lib.split_person(person(lib, "Moebius, Giraud"), ["Moebius", "Giraud, Jean"])
    again = album(lib, 2, {"Writer": ["moebius, giraud"]})  # (an import, a reparse or an edit that brings the old spelling, in any case)
    assert names_of(lib, again, "Writer") == ["Giraud, Jean", "Moebius"] and person(lib, "Moebius, Giraud") is None
    lib.add_credit(again, "Colorist", "Moebius, Giraud")
    assert names_of(lib, again, "Colorist") == ["Giraud, Jean", "Moebius"]
    lib.edit_album(again, {"credits": {"Inker": ["Moebius, Giraud"]}})
    assert names_of(lib, again, "Inker") == ["Giraud, Jean", "Moebius"]


def test_a_split_is_refused_when_it_is_not_a_split(lib):
    album(lib, 1, {"Writer": ["Moebius, Giraud"]})
    who = person(lib, "Moebius, Giraud")
    for names in (["Moebius"], ["Moebius", "moebius"], [], ["  ", "Moebius"], ["Moebius, Giraud", "Giraud"]):
        with pytest.raises(ValueError):
            lib.split_person(who, names)
    with pytest.raises(LookupError):
        lib.split_person(9999, ["A", "B"])
    assert person(lib, "Moebius, Giraud") == who and person(lib, "Moebius") is None  # (nothing was made by a refusal)


def test_a_split_is_one_step_that_undo_and_redo_take_back_and_bring_again(lib):
    one = album(lib, 1, {"Writer": ["Moebius, Giraud"]})
    with journal.record(lib, "Split"):
        lib.split_person(person(lib, "Moebius, Giraud"), ["Moebius", "Giraud, Jean"])
    journal.undo(lib)
    assert names_of(lib, one, "Writer") == ["Moebius, Giraud"] and person(lib, "Moebius") is None
    assert lib.conn.execute("SELECT COUNT(*) FROM person_splits").fetchone()[0] == 0
    journal.redo(lib)
    assert names_of(lib, one, "Writer") == ["Giraud, Jean", "Moebius"] and lib.conn.execute("SELECT COUNT(*) FROM person_splits").fetchone()[0] == 2


def test_merging_a_person_who_is_part_of_a_split_keeps_the_split_pointing_at_him(lib):
    album(lib, 1, {"Writer": ["Moebius, Giraud"]})
    album(lib, 2, {"Writer": ["Gir"]})
    lib.split_person(person(lib, "Moebius, Giraud"), ["Moebius", "Giraud, Jean"])
    lib.merge_people(person(lib, "Giraud, Jean"), [person(lib, "Moebius")])  # Moebius is Giraud: the two are one
    again = album(lib, 3, {"Writer": ["Moebius, Giraud"]})
    assert names_of(lib, again, "Writer") == ["Giraud, Jean"]


def test_splitting_someone_who_was_a_split_or_a_merge_target_moves_what_stood_for_him(lib):
    album(lib, 1, {"Writer": ["Serpieri, Paolo Eleuteri"]})
    album(lib, 2, {"Writer": ["Serpieri"]})
    lib.merge_people(person(lib, "Serpieri, Paolo Eleuteri"), [person(lib, "Serpieri")])
    lib.split_person(person(lib, "Serpieri, Paolo Eleuteri"), ["Paolo Serpieri", "Autre"])
    again = album(lib, 3, {"Writer": ["Serpieri"]})  # (the old spelling that stood for him stands for both now)
    assert names_of(lib, again, "Writer") == ["Autre", "Paolo Serpieri"]


def test_a_comma_name_is_taken_for_two_people_only_when_it_is_not_anyones_and_every_part_is(lib):
    album(lib, 1, {"Writer": ["Moebius", "Giraud", "Roca, Paco", "Victor, Sylvain", "Victor", "Sylvain"]})
    assert lib.looks_joined("Moebius, Giraud") == ["Moebius", "Giraud"]
    assert lib.looks_joined("Victor, Sylvain") == []  # (it is someone's, though both parts are people too)
    assert lib.looks_joined("Roca, Paco") == [] and lib.looks_joined("Dupuy, Berberian") == [] and lib.looks_joined("Moebius") == []
    assert lib.looks_joined("Moebius, Giraud, Nobody") == [] and lib.looks_joined("Moebius,") == []
    lib.split_person(person(lib, "Victor, Sylvain"), ["Victor", "Sylvain"])
    assert lib.looks_joined("Victor, Sylvain") == []  # (a split name is settled: asking again would be nagging)


def test_merging_one_part_of_a_split_into_a_third_person_makes_the_old_name_credit_that_third_one(lib):
    album(lib, 1, {"Writer": ["A, B"]})
    album(lib, 2, {"Writer": ["C"]})
    lib.split_person(person(lib, "A, B"), ["A", "B"])
    lib.merge_people(person(lib, "C"), [person(lib, "B")])  # B is C
    again = album(lib, 3, {"Writer": ["A, B"]})
    assert names_of(lib, again, "Writer") == ["A", "C"]


def test_splitting_a_person_who_was_part_of_a_split_passes_the_old_name_on_to_the_new_people(lib):
    album(lib, 1, {"Writer": ["X, Y, Z"]})
    lib.split_person(person(lib, "X, Y, Z"), ["X", "Y Z"])
    lib.split_person(person(lib, "Y Z"), ["Y", "Z"])  # the second part was two as well
    again = album(lib, 2, {"Writer": ["X, Y, Z"]})
    assert names_of(lib, again, "Writer") == ["X", "Y", "Z"]


def test_the_name_of_the_person_who_was_split_is_remembered_even_with_other_spellings_of_him(lib):
    album(lib, 1, {"Writer": ["Serpieri, Paolo Eleuteri"]})
    album(lib, 2, {"Writer": ["Serpieri"]})
    lib.merge_people(person(lib, "Serpieri, Paolo Eleuteri"), [person(lib, "Serpieri")])
    lib.split_person(person(lib, "Serpieri, Paolo Eleuteri"), ["Paolo Serpieri", "Autre"])
    again = album(lib, 3, {"Writer": ["Serpieri, Paolo Eleuteri"]})
    assert names_of(lib, again, "Writer") == ["Autre", "Paolo Serpieri"]  # (his own name, not only the spelling that was merged into him)
