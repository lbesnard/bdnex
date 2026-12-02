"""The duplicates page's logic: the groups with facts and a suggestion, the decision checked first and applied, the resolved mark."""

import shutil

import pytest

from bdnex.config import build_settings
from bdnex.library import AlbumInfo, Library, SeriesInfo, dupes


@pytest.fixture
def env(tmp_path, make_cbz):
    root = tmp_path / "comics"
    (root / "Klezmer").mkdir(parents=True)
    settings = build_settings({"config_version": 2, "collection_path": str(root), "library": str(tmp_path / "l.sqlite")})[0]
    library = Library.for_settings(settings)
    album = library.add_album(AlbumInfo("b", "1", "Kishinev-des-fous", series=SeriesInfo("b", "s", "Klezmer"), volume=5, year=2012))
    paths = []
    for name, pages in (("T05.cbz", 4), ("T05 bis.cbz", 7), ("T05 ter.cbz", 7)):
        path = str(root / "Klezmer" / name)
        shutil.copy(make_cbz(name, pages=pages), path)
        library.add_file(path, album)
        paths.append(path)
    ids = [library.get_file(p)["id"] for p in paths]
    return settings, library, album, paths, ids


def group(library):
    (found,) = dupes.raw_groups(library)
    return found


def test_a_group_has_the_common_metadata_the_facts_of_each_file_and_the_best_to_keep(env):
    settings, library, album, paths, ids = env
    page = dupes.listing(library, settings)
    (item,) = page["items"]
    assert page["counts"] == {"open": 1, "resolved": 0} and item["why"] == "identical content" and item["reasons"] == ["identical content", "same album"] and len(item["files"]) == 3  # one group, not two
    assert item["common"]["series"] == "Klezmer" and item["common"]["title"] == "Kishinev-des-fous" and item["common"]["volume"] == 5
    assert {f["name"] for f in item["files"]} == {"T05.cbz", "T05 bis.cbz", "T05 ter.cbz"}
    assert all(f["size"] and f["format"] == "cbz" for f in item["files"])
    # the best of the first two, then that one against the third: 7 pages beat 4, and a tie keeps the one already ahead
    assert item["suggest"]["file_id"] == ids[1]  # 7 pages beat 4; the third is a tie with it, and a tie keeps the one already ahead


def test_the_answers_are_checked_before_anything_is_changed(env):
    settings, library, album, paths, ids = env
    rows = [library.file_by_id(i) for i in ids]
    keep, spare, trash = ({"action": a} for a in ("keep", "spare", "trash"))
    with pytest.raises(dupes.Refused, match="every file"):
        dupes.check(library, rows, {ids[0]: keep})
    with pytest.raises(dupes.Refused, match="at least one"):
        dupes.check(library, rows, {i: trash for i in ids})
    with pytest.raises(dupes.Refused, match="exactly one main"):
        dupes.check(library, rows, {ids[0]: keep, ids[1]: keep, ids[2]: trash})
    with pytest.raises(dupes.Refused, match="exactly one main"):
        dupes.check(library, rows, {ids[0]: spare, ids[1]: spare, ids[2]: trash})
    with pytest.raises(dupes.Refused, match="unknown answer"):
        dupes.check(library, rows, {ids[0]: keep, ids[1]: {"action": "delete"}, ids[2]: trash})
    dupes.check(library, rows, {ids[0]: keep, ids[1]: spare, ids[2]: trash})  # fine
    assert all(library.get_file(p) for p in paths)  # nothing happened


def test_deciding_trashes_one_keeps_one_main_and_one_spare_and_the_pair_is_resolved(env):
    settings, library, album, paths, ids = env
    key = dupes.key_of([library.file_by_id(i) for i in ids])
    rows = [library.file_by_id(i) for i in ids]
    done = dupes.apply(library, settings, rows, {ids[0]: {"action": "trash"}, ids[1]: {"action": "keep"}, ids[2]: {"action": "spare"}}, key)
    assert done == {"trashed": 1, "versions": 0, "spare": 1, "main": 1}
    assert library.get_file(paths[0]) is None  # in the trash, restorable
    assert library.get_file(paths[1])["spare"] == 0 and library.get_file(paths[2])["spare"] == 1
    assert len(library.trash_entries()) == 1
    assert dupes.listing(library, settings)["items"] == []  # not listed again
    shown = dupes.listing(library, settings, state="all")  # what stays (the two files, still the same bytes) was decided too
    assert [i["resolved"] for i in shown["items"]] == [{"how": "decided"}]


def test_one_file_can_become_a_version_of_its_own_with_a_note(env):
    settings, library, album, paths, ids = env
    key = dupes.key_of([library.file_by_id(i) for i in ids])
    rows = [library.file_by_id(i) for i in ids]
    dupes.apply(library, settings, rows, {ids[0]: {"action": "keep"}, ids[1]: {"action": "version", "note": "N&B"}, ids[2]: {"action": "spare"}}, key)
    new = library.get_file(paths[1])["album_id"]
    assert new != album and library.get_album(new)["title"] == "Kishinev-des-fous (N&B)"
    assert library.get_file(paths[2])["spare"] == 1 and library.get_file(paths[0])["spare"] == 0


def test_a_pair_kept_as_it_is_is_remembered_and_can_be_listed_again(tmp_path, make_cbz):
    root = tmp_path / "comics"
    root.mkdir()
    settings = build_settings({"config_version": 2, "collection_path": str(root), "library": str(tmp_path / "l.sqlite")})[0]
    library = Library.for_settings(settings)
    first, second = library.add_album(AlbumInfo("b", "1", "A", volume=1)), library.add_album(AlbumInfo("b", "2", "B", volume=1))
    for name, album in (("a.cbz", first), ("b.cbz", second)):
        shutil.copy(make_cbz(name, pages=3), root / name)
        library.add_file(str(root / name), album)
    (item,) = dupes.listing(library, settings)["items"]  # the same bytes under two albums
    assert item["why"] == "identical content" and item["common"]["same_album"] is False
    dupes.mark(library, item["key"], "not a duplicate")
    assert dupes.listing(library, settings)["items"] == []
    (again,) = dupes.listing(library, settings, state="resolved")["items"]
    assert again["resolved"] == {"how": "not a duplicate"}
    assert dupes.unmark(library, item["key"]) and dupes.listing(library, settings)["counts"] == {"open": 1, "resolved": 0}
    assert dupes.best_of_identical(library, settings) == []  # two albums: a person looks, never the bulk answer


def test_the_bulk_answer_keeps_the_suggested_file_of_identical_copies(tmp_path, make_cbz):
    root = tmp_path / "comics"
    root.mkdir()
    settings = build_settings({"config_version": 2, "collection_path": str(root), "library": str(tmp_path / "l.sqlite")})[0]
    library = Library.for_settings(settings)
    album = library.add_album(AlbumInfo("b", "1", "A", volume=1))
    for name in ("a.cbz", "copy.cbz"):
        shutil.copy(make_cbz("x.cbz", pages=3), root / name)
        library.add_file(str(root / name), album)
    ((key, rows, choices),) = dupes.best_of_identical(library, settings)
    assert sorted(c["action"] for c in choices.values()) == ["keep", "trash"]
    dupes.apply(library, settings, rows, choices, key)
    assert len(library.files_for_album(album)) == 1


def test_a_main_file_with_a_spare_version_is_a_pair_to_look_at(env):
    settings, library, album, paths, ids = env
    library.set_file_fields(paths[0], spare=1)  # what the spare versions folder holds: settled by bdnex, but never looked at by a person
    library.set_file_fields(paths[2], spare=1)
    (item,) = dupes.listing(library, settings)["items"]
    assert "spare version" in item["reasons"] and len(item["files"]) == 3
    assert [f["spare"] for f in item["files"]].count(True) == 2
    assert dupes.listing(library, settings, why="similar cover")["items"] == []


def test_a_spare_file_with_no_main_file_is_a_card_of_one_and_can_be_made_the_main_file(env, make_cbz):
    settings, library, album, paths, ids = env
    other = library.add_album(AlbumInfo("b", "2", "Orphan", volume=1))
    alone = paths[0].replace("T05.cbz", "alone.cbz")
    shutil.copy(make_cbz("lone.cbz", pages=2), alone)
    library.add_file(alone, other)
    library.set_file_fields(alone, spare=1)  # marked spare, but nothing else holds this album: `move` would put the only copy in the spare folder
    items = dupes.listing(library, settings, why="spare without a main file")["items"]
    (item,) = items
    assert [f["name"] for f in item["files"]] == ["alone.cbz"] and item["files"][0]["spare"] is True
    row = library.get_file(alone)
    with pytest.raises(dupes.Refused, match="exactly one main"):
        dupes.check(library, [row], {row["id"]: {"action": "spare"}})
    dupes.apply(library, settings, [row], {row["id"]: {"action": "keep"}}, item["key"])
    assert library.get_file(alone)["spare"] == 0
    assert dupes.listing(library, settings, why="spare without a main file")["items"] == []


def test_one_group_is_found_again_by_its_key_and_is_gone_when_its_files_are_not_a_group_any_more(env):
    settings, library, album, paths, ids = env
    (item,) = dupes.listing(library, settings)["items"]
    again = dupes.one(library, settings, item["key"])
    assert again["key"] == item["key"] and len(again["files"]) == 3
    other = library.add_album(AlbumInfo("b", "9", "Elsewhere", volume=1))
    library.conn.execute("UPDATE files SET album_id = ? WHERE id IN (?, ?)", (other, ids[1], ids[2]))  # two of the three linked to another album: the three are no longer one group
    library.conn.commit()
    dupes._groups_cache.clear()
    gone = dupes.one(library, settings, item["key"])
    assert gone is None  # (the two that moved are a group of their own, under another key)
    assert {tuple(f["file_id"] for f in i["files"]) for i in dupes.listing(library, settings)["items"]} == {(ids[1], ids[2])}


def test_a_card_says_who_made_the_book_and_whether_each_file_s_own_tags_agree_with_its_album(tmp_path, make_cbz):
    import json

    root = tmp_path / "comics"
    root.mkdir()
    settings = build_settings({"config_version": 2, "collection_path": str(root), "library": str(tmp_path / "l.sqlite")})[0]
    library = Library.for_settings(settings)
    album = library.add_album(AlbumInfo("b", "1", "Dolorès", series=SeriesInfo("b", "s", "Dolorès"), volume=1, year=1999, publisher="Dargaud",
                                        credits={"Writer": ["Dupont"], "Penciller": ["Martin"]}))
    for name, says in (("a.cbz", {"Series": "Dolorès", "Writer": "Dupont"}), ("b.cbz", {"Series": "Autre série", "Writer": "Quelqu'un"})):
        shutil.copy(make_cbz(name, pages=3 if name == "a.cbz" else 5), root / name)
        library.add_file(str(root / name), album)
        library.conn.execute("UPDATE files SET embedded = ? WHERE path = ?", (json.dumps(says), library._store(str(root / name))))
    library.conn.commit()
    (item,) = dupes.listing(library, settings)["items"]
    assert item["common"]["authors"] == "Writer: Dupont · Penciller: Martin" and item["common"]["publisher"] == "Dargaud" and item["common"]["year"] == 1999
    by = {f["name"]: f for f in item["files"]}
    assert by["a.cbz"]["says"] == {"Series": "Dolorès", "Writer": "Dupont"} and by["b.cbz"]["says"]["Series"] == "Autre série"  # what the file's own tags say
    assert by["a.cbz"]["album"]["series"] == "Dolorès" and by["a.cbz"]["album"]["authors"] == "Writer: Dupont · Penciller: Martin"


# ------------------------------------------------------------------ found by mutation testing: what a decision refuses, counts and remembers
def loose_pair(tmp_path, make_cbz, same_bytes=True):
    """Two files with no album (the same bytes, so they are a group), in a collection."""
    root = tmp_path / "comics"
    root.mkdir()
    settings = build_settings({"config_version": 2, "collection_path": str(root), "library": str(tmp_path / "l.sqlite")})[0]
    library = Library.for_settings(settings)
    for name in ("a.cbz", "b.cbz"):
        shutil.copy(make_cbz("x.cbz", pages=3), root / name)
        library.add_file(str(root / name))
    return settings, library, [library.get_file(str(root / n))["id"] for n in ("a.cbz", "b.cbz")]


def test_a_file_with_no_album_can_stay_but_is_neither_a_spare_version_nor_a_version_of_one(tmp_path, make_cbz):
    settings, library, ids = loose_pair(tmp_path, make_cbz)
    rows = [library.file_by_id(i) for i in ids]
    keep, spare, version, trash = ({"action": a} for a in ("keep", "spare", "version", "trash"))
    dupes.check(library, rows, {ids[0]: keep, ids[1]: trash})  # fine
    dupes.check(library, rows, {ids[0]: keep, ids[1]: keep})  # no album: two files may stay, nothing to be the main file of
    with pytest.raises(dupes.Refused, match="no album cannot be a spare"):
        dupes.check(library, rows, {ids[0]: keep, ids[1]: spare})
    with pytest.raises(dupes.Refused, match="no album cannot be a version"):
        dupes.check(library, rows, {ids[0]: keep, ids[1]: version})


def test_a_decision_says_exactly_what_it_did_and_a_version_is_counted(env):
    settings, library, album, paths, ids = env
    key = dupes.key_of([library.file_by_id(i) for i in ids])
    rows = [library.file_by_id(i) for i in ids]
    done = dupes.apply(library, settings, rows, {ids[0]: {"action": "keep"}, ids[1]: {"action": "version", "note": "N&B"}, ids[2]: {"action": "trash"}}, key)
    assert done == {"trashed": 1, "versions": 1, "spare": 0, "main": 1}


def test_files_with_no_album_that_stay_are_not_counted_as_main_or_spare_and_keep_their_flags(tmp_path, make_cbz):
    settings, library, ids = loose_pair(tmp_path, make_cbz)
    rows = [library.file_by_id(i) for i in ids]
    key = dupes.key_of(rows)
    done = dupes.apply(library, settings, rows, {ids[0]: {"action": "keep"}, ids[1]: {"action": "trash"}}, key)
    assert done == {"trashed": 1, "versions": 0, "spare": 0, "main": 1}
    assert dupes.resolved_marks(library)[key] == {"how": "decided"} and dupes.listing(library, settings, state="all")["items"] == []  # (one file left: no group)


def test_the_bulk_answer_leaves_identical_files_under_two_albums_to_a_person_and_stops_at_the_limit(tmp_path, make_cbz):
    root = tmp_path / "comics"
    root.mkdir()
    settings = build_settings({"config_version": 2, "collection_path": str(root), "library": str(tmp_path / "l.sqlite")})[0]
    library = Library.for_settings(settings)
    one, two = (library.add_album(AlbumInfo("b", str(n), f"A{n}", volume=n)) for n in (1, 2))
    for n, (album, name) in enumerate([(one, "a.cbz"), (two, "b.cbz")]):  # the same bytes under two albums: one of them is wrong
        shutil.copy(make_cbz("x.cbz", pages=3), root / name)
        library.add_file(str(root / name), album)
    assert dupes.best_of_identical(library, settings) == []
    for pages, count in ((5, 2), (6, 2)):  # two more groups of identical copies, each under one album
        album = library.add_album(AlbumInfo("b", f"g{pages}", f"G{pages}", volume=pages))
        for name in range(count):
            shutil.copy(make_cbz(f"y{pages}.cbz", pages=pages), root / f"g{pages}-{name}.cbz")
            library.add_file(str(root / f"g{pages}-{name}.cbz"), album)
    assert len(dupes.best_of_identical(library, settings)) == 2
    assert len(dupes.best_of_identical(library, settings, limit=1)) == 1
