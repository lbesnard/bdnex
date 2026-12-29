"""The duplicates page's logic: the groups with facts and a suggestion, the decision checked first and applied, the resolved mark."""

import json
import os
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
    scores = {f["file_id"]: f["score"] for f in item["files"]}
    assert scores[ids[0]]["out"] == "" and scores[ids[0]]["parts"]["pages"] == [0, 5] and scores[ids[0]]["total"] < 100
    assert scores[ids[1]]["total"] == scores[ids[2]]["total"] == 100 and scores[ids[1]]["parts"]["size"] == [25, 25] and set(item["suggest"]) == {"file_id", "reason", "close"}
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


def test_a_copy_that_is_gone_from_the_disk_is_never_the_one_to_keep(tmp_path, make_cbz):
    """The bulk answer trashes the others: keeping a record with no file would have put the only real copy in the trash."""
    root = tmp_path / "comics"
    root.mkdir()
    settings = build_settings({"config_version": 2, "collection_path": str(root), "library": str(tmp_path / "l.sqlite")})[0]
    library = Library.for_settings(settings)
    album = library.add_album(AlbumInfo("b", "1", "A", volume=1))
    for name in ("a.cbz", "copy.cbz"):
        shutil.copy(make_cbz("x.cbz", pages=3), root / name)
        library.add_file(str(root / name), album)
    os.remove(root / "a.cbz")
    ((_, rows, choices),) = dupes.best_of_identical(library, settings)
    assert {os.path.basename(r["path"]): choices[r["id"]]["action"] for r in rows} == {"a.cbz": "trash", "copy.cbz": "keep"}
    os.remove(root / "copy.cbz")  # none is there (a drive that is not mounted): nothing is decided
    assert dupes.best_of_identical(library, settings) == []


def test_the_suggestion_says_when_it_is_a_close_call(env):
    settings, library, album, paths, ids = env
    rows = [library.file_by_id(i) for i in ids[1:]]
    assert dupes.suggest(library, settings, rows)["close"] is False  # the same bytes: nothing to compare
    near = [{**rows[0], "md5": "a", "format": "cbr"}, {**rows[1], "md5": "b"}]
    advice = dupes.suggest(library, settings, near)
    assert advice["close"] is True and advice["file_id"] == ids[2]
    far = [{**near[0], "dpi": 100}, {**near[1], "dpi": 200}]
    assert dupes.suggest(library, settings, far)["close"] is False
    # five points is not close, four is (sharpness is worth 50: a tenth less is 5)
    even = [{**rows[0], "md5": "a", "dpi": 200}, {**rows[1], "md5": "b", "dpi": 180}]
    assert dupes.suggest(library, settings, even)["close"] is False
    assert dupes.suggest(library, settings, [even[0], {**even[1], "dpi": 184}])["close"] is True


def test_the_suggestion_keeps_one_and_trashes_the_other_copies_of_the_same_edition(env):
    settings, library, album, paths, ids = env
    (item,) = dupes.listing(library, settings)["items"]
    advice = {f["file_id"]: f["advice"] for f in item["files"]}
    assert item["relation"] != "identical" and advice == {ids[0]: "trash", ids[1]: "keep", ids[2]: "trash"}  # (the best has the most pages too)
    assert item["suggest"]["close"] is True and "look at both" not in item["suggest"]["reason"]
    rows = [library.file_by_id(i) for i in ids]
    dupes.check(library, rows, {i: {"action": a} for i, a in advice.items()})  # an answer Resolve takes


def test_the_suggestion_never_trashes_what_may_be_another_book_or_the_last_good_copy(env):
    from bdnex.library import editions

    settings, library, album, paths, ids = env
    best, other, copy = ({**library.file_by_id(i), "md5": str(i)} for i in (ids[1], ids[0], ids[2]))

    def said(*rows, using=settings):
        found = dupes.answers(library, using, list(rows), best["id"])
        return [found[row["id"]] for row in rows]

    assert said(best, other, copy) == ["keep", "trash", "trash"]  # the best has 7 pages, this one 4
    assert said(best, {**other, "page_count": 9}, copy) == ["keep", None, "trash"]  # 9 pages against the 7 of the best: a person says
    assert "over 10% more pages (9 against 7): look at both" in dupes.suggest(library, settings, [{**best, "dpi": 300}, {**other, "page_count": 9, "dpi": 100}])["reason"]
    other["page_count"] = 7
    assert said(best, other, copy) == ["keep", "trash", "trash"]
    another = library.add_album(AlbumInfo("b", "2", "Other", volume=1))
    assert said(best, {**other, "album_id": another}, {**copy, "album_id": None}) == ["keep", None, None]  # a person says
    assert said(best, {**other, "album_id": another, "md5": best["md5"]}) == ["keep", "trash"]  # ... unless it is the very same file
    assert said({**best, "album_id": None, "md5": None}, {**other, "album_id": None, "md5": None}) == ["keep", None]
    assert said({**best, "corrupted": 1}, other) == ["keep", "spare"]
    assert said({**best, "path": "/gone.cbz"}, other) == ["keep", "spare"]
    library.conn.execute("UPDATE albums SET extra = json_set(extra, '$.editions', json(?)) WHERE id = ?",
                         (json.dumps([{"id": "1", "label": "Tome 1"}, {"id": "2", "label": "Tome 1 a2005"}]), album))
    library.conn.commit()
    assert editions.differ(library, library.get_album(album), "2", None)
    assert said(best, {**other, "edition": "2"}, {**copy, "edition": "1"}) == ["keep", "spare", "trash"]
    for mode, answer in (("copy", "spare"), ("move", "trash")):  # a source that is only copied from is never changed: Resolve would refuse the trash
        source = build_settings({"config_version": 2, "collection_path": str(settings.collection_path), "library": str(library.path),
                                 "import": {"sources": [{"path": "/nas", "mode": mode, "name": "nas"}]}})[0]
        assert said(best, {**other, "path": "/nas/a.cbz"}, using=source) == ["keep", answer]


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


# ------------------------------------------------------------------------------------------------------------------- different editions
def test_files_that_are_different_editions_are_two_books_not_listed_unless_asked(env):
    from bdnex.library import editions

    settings, library, album, paths, ids = env
    album_row = library.get_album(album)
    library.conn.execute("UPDATE albums SET extra = json_set(extra, '$.editions', json(?)) WHERE id = ?",
                         (json.dumps([{"id": "1", "label": "Tome 1", "badge": "EO"}, {"id": "2", "label": "Tome 1 a2005"}]), album))
    library.conn.commit()
    dupes._groups_cache.clear()
    assert dupes.listing(library, settings)["counts"]["open"] == 1  # (one group: they share their content and their album)
    first, second, third = paths
    editions.choose(library, second, "2")  # the 7-page file is another edition: it leaves the group of same-album files
    dupes._groups_cache.clear()
    page = dupes.listing(library, settings)
    assert page["counts"]["open"] == 1 and all(len(item["files"]) >= 2 for item in page["items"])
    shown = dupes.listing(library, settings, include_editions=True)
    assert shown["counts"]["open"] == 1 and len(shown["items"][0]["files"]) == 3 and shown["items"][0]["why"] == "identical content"


def test_identical_bytes_are_never_split_by_an_edition_choice(env):
    from bdnex.library import editions

    settings, library, album, paths, ids = env
    library.conn.execute("UPDATE albums SET extra = json_set(extra, '$.editions', json(?)) WHERE id = ?",
                         (json.dumps([{"id": "1", "label": "Tome 1", "badge": "EO"}, {"id": "2", "label": "Tome 1 a2005"}]), album))
    library.conn.commit()
    editions.choose(library, paths[1], "2")
    dupes._groups_cache.clear()
    groups = dupes.raw_groups(library)
    assert any(g["why"] == "identical content" and {ids[1], ids[2]} <= {f["id"] for f in g["files"]} for g in groups)  # the two 7-page copies are the same bytes


def test_a_group_nobody_chose_an_edition_for_is_left_alone_and_a_lone_file_drops_out(env):
    from bdnex.library import editions

    settings, library, album, paths, ids = env
    library.conn.execute("UPDATE albums SET extra = json_set(extra, '$.editions', json(?)) WHERE id = ?",
                         (json.dumps([{"id": "1", "label": "Tome 1", "badge": "EO"}, {"id": "2", "label": "Tome 1 a2005"}]), album))
    library.conn.commit()
    dupes._groups_cache.clear()
    plain = dupes.separate_editions(library, [{"why": "same album", "files": [library.file_by_id(i) for i in ids]}])
    assert len(plain) == 1 and len(plain[0]["files"]) == 3
    editions.choose(library, paths[0], "2")
    split = dupes.separate_editions(library, [{"why": "same album", "files": [library.file_by_id(i) for i in ids]}])
    assert len(split) == 1 and {f["id"] for f in split[0]["files"]} == {ids[1], ids[2]}  # the 4-page file (an edition of its own) drops out


def test_different_editions_leave_the_page_by_default_and_come_back_with_the_tick(env, make_cbz, tmp_path):
    """Three different files of one album: the same-album group of three; once one is another edition, the group is the other two (or gone
    when only that file differs from a lone pair), and ``include_editions`` brings the three back."""
    from bdnex.library import editions

    settings, library, _, _, _ = env
    other = library.add_album(AlbumInfo("b", "9", "Ange", series=SeriesInfo("b", "s9", "Gunnm"), volume=1, year=1995,
                                        extra={"editions": [{"id": "1", "label": "Tome 1", "badge": "EO"}, {"id": "2", "label": "Tome 1 a2005"}]}))
    names = []
    for name, pages in (("g1.cbz", 3), ("g2.cbz", 5), ("g3.cbz", 9)):
        path = str(tmp_path / "comics" / name)
        shutil.copy(make_cbz(name, pages=pages), path)
        library.add_file(path, other)
        names.append(path)

    def mine(**kw):
        dupes._groups_cache.clear()
        return [g for g in dupes.raw_groups(library, **kw) if g["files"][0]["album_id"] == other]

    (whole,) = mine()
    assert len(whole["files"]) == 3
    editions.choose(library, names[2], "2")
    (hidden,) = mine()
    assert [f["path"] for f in hidden["files"]] == names[:2]  # two copies of the original, the reprint is another book
    (back,) = mine(include_editions=True)
    assert len(back["files"]) == 3
    editions.choose(library, names[1], "2")  # now a lone original against two reprints: two reprints are the pair
    (pair,) = mine()
    assert [f["path"] for f in pair["files"]] == names[1:]
    page = dupes.listing(library, settings)["items"]
    assert not any(item["files"][0]["path"] == names[0] for item in page if len(item["files"]) == 1)


def test_the_duplicates_command_and_the_page_take_the_same_choice(env, make_cbz, tmp_path, monkeypatch):
    import io

    from bdnex.library import editions
    from bdnex.ui import duplicates_cmd

    settings, library, _, _, _ = env
    other = library.add_album(AlbumInfo("b", "9", "Ange", series=SeriesInfo("b", "s9", "Gunnm"), volume=1, year=1995,
                                        extra={"editions": [{"id": "1", "label": "Tome 1", "badge": "EO"}, {"id": "2", "label": "Tome 1 a2005"}]}))
    for name, pages in (("h1.cbz", 3), ("h2.cbz", 9)):
        path = str(tmp_path / "comics" / name)
        shutil.copy(make_cbz(name, pages=pages), path)
        library.add_file(path, other)
    editions.choose(library, str(tmp_path / "comics" / "h2.cbz"), "2")
    library.close()
    monkeypatch.setenv("BDNEX_CONFIG", str(tmp_path / "bdnex.yaml"))
    (tmp_path / "bdnex.yaml").write_text(f"config_version: 2\ncollection_path: {tmp_path / 'comics'}\nlibrary: {settings.library_path}\n")
    plain, with_editions = io.StringIO(), io.StringIO()
    duplicates_cmd.run([], out=plain)
    duplicates_cmd.run(["--editions"], out=with_editions)
    assert "h1.cbz" not in plain.getvalue() and "h1.cbz" in with_editions.getvalue() and "h2.cbz" in with_editions.getvalue()


def test_a_file_can_be_unlinked_from_the_album_and_stays_where_it_is(env):
    settings, library, album, paths, ids = env
    key = dupes.key_of([library.file_by_id(i) for i in ids])
    rows = [library.file_by_id(i) for i in ids]
    done = dupes.apply(library, settings, rows, {ids[0]: {"action": "keep"}, ids[1]: {"action": "unlink"}, ids[2]: {"action": "spare"}}, key)
    assert done["unlinked"] == 1 and done["main"] == 1 and done["spare"] == 1 and done["trashed"] == 0
    gone = library.get_file(paths[1])
    assert gone is not None and gone["album_id"] is None and gone["spare"] == 0 and os.path.exists(paths[1])  # on disk, in the library, nobody's
    assert library.get_file(paths[0])["album_id"] == album and library.get_file(paths[2])["spare"] == 1
    assert library.trash_entries() == []  # nothing was trashed: an unlink is not a delete


def test_unlinking_a_spare_version_leaves_no_spare_without_an_album(env):
    settings, library, album, paths, ids = env
    library.set_file_fields(paths[1], spare=1)
    rows = [library.file_by_id(i) for i in ids]
    key = dupes.key_of(rows)
    dupes.apply(library, settings, rows, {ids[0]: {"action": "keep"}, ids[1]: {"action": "unlink"}, ids[2]: {"action": "trash"}}, key)
    assert library.get_file(paths[1])["spare"] == 0 and library.get_file(paths[1])["album_id"] is None  # (a spare flag with no album would be a card of its own)


def test_unlinking_the_main_file_lets_another_take_its_place(env):
    settings, library, album, paths, ids = env
    library.set_file_fields(paths[1], spare=1)
    library.set_file_fields(paths[2], spare=1)
    rows = [library.file_by_id(i) for i in ids]
    dupes.apply(library, settings, rows, {ids[0]: {"action": "unlink"}, ids[1]: {"action": "keep"}, ids[2]: {"action": "spare"}}, dupes.key_of(rows))
    assert library.get_file(paths[0])["album_id"] is None
    assert [library.get_file(p)["spare"] for p in paths[1:]] == [0, 1]  # the album still has its one main file


def test_a_file_with_no_album_has_none_to_leave_and_nothing_is_changed(env):
    settings, library, album, paths, ids = env
    library.set_file_album(paths[2], None)
    rows = [library.file_by_id(i) for i in ids]
    with pytest.raises(dupes.Refused, match="no album"):
        dupes.check(library, rows, {ids[0]: {"action": "keep"}, ids[1]: {"action": "trash"}, ids[2]: {"action": "unlink"}})


# ------------------------------------------------------------------------------------------------------------------- guards that only the old review screen used to pin
def test_a_file_under_a_copy_source_is_never_trashed_by_a_decision(tmp_path, make_cbz):
    nas, root = tmp_path / "nas", tmp_path / "comics"
    nas.mkdir()
    root.mkdir()
    settings = build_settings({"config_version": 2, "collection_path": str(root), "library": str(tmp_path / "l.sqlite"),
                               "import": {"sources": [{"path": str(nas), "mode": "copy"}]}})[0]
    library = Library.for_settings(settings)
    album = library.add_album(AlbumInfo("b", "1", "Same", volume=1))
    shutil.copy(make_cbz("a.cbz", pages=3), nas / "a.cbz")
    shutil.copy(make_cbz("a.cbz", pages=3), root / "b.cbz")
    for path in (nas / "a.cbz", root / "b.cbz"):
        library.add_file(str(path), album)
    rows = [library.get_file(str(nas / "a.cbz")), library.get_file(str(root / "b.cbz"))]
    choices = {rows[0]["id"]: {"action": "trash"}, rows[1]["id"]: {"action": "keep"}}
    with pytest.raises(dupes.Refused, match="only copied from"):
        dupes.apply(library, settings, rows, choices, "k")
    assert (nas / "a.cbz").exists() and library.get_file(str(nas / "a.cbz")) is not None  # nothing was touched, before or after the refusal


def test_a_spare_file_with_no_album_is_a_card_of_one(env, make_cbz):
    settings, library, album, paths, ids = env
    lone = paths[0].replace("T05.cbz", "noalbum.cbz")
    shutil.copy(make_cbz("na.cbz", pages=2), lone)
    library.add_file(lone, None)
    library.set_file_fields(lone, spare=1)
    (item,) = dupes.listing(library, settings, why="spare without a main file")["items"]
    assert [f["name"] for f in item["files"]] == ["noalbum.cbz"]


def test_a_group_already_decided_is_left_out_of_the_bulk_answer(env):
    settings, library, album, paths, ids = env
    (key, rows, choices), = dupes.best_of_identical(library, settings)
    dupes.mark(library, key, "kept as they are")
    assert dupes.best_of_identical(library, settings) == []


def test_a_template_that_cannot_say_leaves_the_destination_out_and_the_card_still_shows(env, monkeypatch):
    from bdnex.library import browse

    settings, library, album, paths, ids = env

    def broken(*args, **kwargs):
        raise ValueError("bad template")

    monkeypatch.setattr(browse, "plan", broken)
    assert dupes.planned_for(library, settings, ids) == {}
    assert len(dupes.listing(library, settings)["items"]) == 1


def test_a_library_with_no_file_on_disk_is_never_cached():
    import types

    assert dupes._stamp(types.SimpleNamespace(path="/no/such/folder/l.sqlite")) is None
