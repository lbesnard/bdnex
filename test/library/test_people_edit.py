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
