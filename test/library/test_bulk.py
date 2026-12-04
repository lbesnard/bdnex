"""One form for many files: what they share, the fields set on all, the series or one-shot, a volume each."""

import pytest

from bdnex.library import AlbumInfo, Library, SeriesInfo
from bdnex.library import bulk
from bdnex.library.bulk import Target
from bdnex.library.review_batch import CHECKED


@pytest.fixture
def lib(tmp_path):
    return Library(":memory:", root=tmp_path)


def make(lib, make_cbz, n, series="Tintin", **kw):
    album = lib.add_album(AlbumInfo("b", str(n), f"Album {n}", series=SeriesInfo("b", f"s-{series}", series) if series else None,
                                    volume=n if series else None, publisher="Casterman", **kw))
    path = make_cbz(f"{n}.cbz")
    lib.add_file(path, album)
    return Target(path, album)


def test_shared_gives_the_common_value_and_nothing_where_they_differ(lib, make_cbz):
    a, b = make(lib, make_cbz, 1, collection="Hergé"), make(lib, make_cbz, 2, collection="Hergé")
    got = bulk.shared(lib, [a.album_id, b.album_id])
    assert got["collection"] == "Hergé" and got["series"] == "Tintin" and got["publisher"] == "Casterman"
    assert got["volume"] is None and got["title"] is None and got["kind"] == "series"
    lib.edit_album(b.album_id, {"collection": None, "publisher": "Dupuis"})
    got = bulk.shared(lib, [a.album_id, b.album_id])
    assert got["collection"] is None and got["publisher"] is None


def test_the_fields_changed_are_set_on_every_album_and_confirm_nothing_unless_asked(lib, make_cbz):
    targets = [make(lib, make_cbz, n) for n in (1, 2, 3)]
    lib.flag_review(targets[0].path, "doubtful")
    out = bulk.apply(lib, targets, {"collection": "Aventures", "category": "BD", "genres": "Aventure; Jeunesse", "writer": "Hergé"})
    assert out.ok and out.changed == 3 and out.marked == 0  # these say nothing about which album a file is: no match is confirmed
    for target in targets:
        album = lib.get_album(target.album_id)
        assert (album["collection"], album["category"], album["genres"]) == ("Aventures", "BD", ["Aventure", "Jeunesse"])
        assert album["credits"]["Writer"] == ["Hergé"] and album["publisher"] == "Casterman"  # not asked: left alone
        assert CHECKED not in lib.attrs_of("file", lib.get_file(target.path)["id"])
    assert lib.get_file(targets[0].path)["review"] == "doubtful"  # the doubt is still there, for the review
    assert bulk.apply(lib, targets, {"collection": "Aventures"}).changed == 0  # nothing differs: nothing changes
    asked = bulk.apply(lib, targets, {"collection": "Autre"}, mark=True)  # confirming is there when it is asked for
    assert asked.marked == 3 and lib.attrs_of("file", lib.get_file(targets[0].path)["id"])[CHECKED] == "keep"
    assert lib.get_file(targets[0].path)["review"] is None


def test_a_form_that_says_which_album_the_files_are_is_a_review_of_the_match(lib, make_cbz):
    targets = [make(lib, make_cbz, n) for n in (1, 2)]
    out = bulk.apply(lib, targets, {}, volumes={targets[0].path: 11})  # a volume, a title, a series or the kind: it says which album
    assert out.marked == 2
    assert bulk.apply(lib, [make(lib, make_cbz, 3)], {"title": "Autre"}).marked == 1


def test_files_with_no_album_are_left_alone_and_named_while_the_others_are_changed(lib, make_cbz):
    targets = [make(lib, make_cbz, n) for n in (1, 2)]
    loose = bulk.Target(make_cbz("Loose.cbz", pages=2), None)
    lib.add_file(loose.path)
    out = bulk.apply(lib, [*targets, loose], {"category": "Manga"})
    assert out.ok and out.changed == 2 and out.skipped == ["Loose.cbz"]
    assert {lib.get_album(t.album_id)["category"] for t in targets} == {"Manga"}


def test_files_that_all_lack_an_album_get_one_by_hand_titled_after_the_file_so_what_was_typed_is_kept(lib, make_cbz):
    loose = [bulk.Target(make_cbz(f"Livre {n}.cbz", pages=2), None) for n in (1, 2)]
    for t in loose:
        lib.add_file(t.path)
    out = bulk.apply(lib, loose, {"writer": "Moebius; Jodorowsky, Alejandro", "artist": "Giraud, Jean;", "publisher": "Humanos"})
    assert out.ok and out.created == 2 and out.skipped == []
    for n, t in zip((1, 2), loose):
        album = lib.get_album(lib.get_file(t.path)["album_id"])
        assert album["title"] == f"Livre {n}" and album["kind"] == "oneshot" and album["publisher"] == "Humanos"
        assert sorted(album["credits"]["Writer"]) == ["Jodorowsky, Alejandro", "Moebius"] and album["credits"]["Penciller"] == ["Giraud, Jean"]


def test_volumes_are_set_per_file(lib, make_cbz):
    targets = [make(lib, make_cbz, n) for n in (1, 2)]
    out = bulk.apply(lib, targets, {}, volumes={targets[0].path: 11, targets[1].path: None})
    assert out.ok and [lib.get_album(t.album_id)["volume"] for t in targets] == [11, None]


def test_a_bad_value_writes_nothing(lib, make_cbz):
    targets = [make(lib, make_cbz, n) for n in (1, 2)]
    out = bulk.apply(lib, targets, {"collection": "Mine", "year": "twenty"})
    assert not out.ok and out.changed == 0
    assert lib.get_album(targets[0].album_id)["collection"] is None  # the valid field was not written either
    assert bulk.apply(lib, targets, {}, volumes={targets[0].path: 1, targets[1].path: 1}).ok
    assert not bulk.apply(lib, targets, {}, kind="series").ok  # a series needs its name


def test_albums_join_one_series_or_become_one_shots(lib, make_cbz):
    targets = [make(lib, make_cbz, n, series=series) for n, series in ((1, "Tintin"), (2, "Tintin - Divers"), (3, None))]
    out = bulk.apply(lib, targets, {"series": "Les Aventures de Tintin"}, kind="series")
    assert out.ok and out.changed == 3
    assert {lib.get_album(t.album_id)["series"] for t in targets} == {"Les Aventures de Tintin"}
    assert len({lib.series_id_of(t.album_id) for t in targets}) == 1 and lib.get_album(targets[2].album_id)["kind"] == "series"
    out = bulk.apply(lib, targets[:1], {}, kind="oneshot")
    assert out.ok and lib.get_album(targets[0].album_id)["kind"] == "oneshot"
    assert lib.get_album(targets[1].album_id)["series"] == "Les Aventures de Tintin"  # the others stayed


def test_a_file_without_album_gets_a_hand_written_one_when_it_is_asked_for_a_series(lib, make_cbz):
    path = make_cbz("loose.cbz")
    lib.add_file(path)
    target = Target(path)
    other = bulk.Target(make_cbz("other.cbz"), None)
    lib.add_file(other.path)
    mixed = make(lib, make_cbz, 9)
    assert bulk.apply(lib, [mixed, other], {"collection": "x"}).skipped == ["other.cbz"]  # with others that have one: it is left alone and named
    out = bulk.apply(lib, [target], {"series": "Klezmer", "collection": "Bayou"}, kind="series", volumes={path: 4})
    assert out.ok and out.created == 1
    album = lib.get_album(lib.get_file(path)["album_id"])
    assert (album["series"], album["volume"], album["collection"], album["source"]) == ("Klezmer", 4, "Bayou", "manual")


def test_a_hors_serie_is_a_number_less_tome_with_a_special_that_counts_up(lib, make_cbz):
    targets = [make(lib, make_cbz, n) for n in (1, 2, 3)]
    specials = {t.path: f"HS {i}" for i, t in enumerate(targets[1:], start=1)}
    out = bulk.apply(lib, targets, {}, volumes={**{t.path: None for t in targets[1:]}}, specials=specials)
    assert out.ok
    got = [lib.get_album(t.album_id) for t in targets]
    assert [(a["volume"], a["alternate_number"]) for a in got] == [(1, None), (None, "HS 1"), (None, "HS 2")]
    out = bulk.apply(lib, targets[1:2], {}, volumes={targets[1].path: 4}, specials={targets[1].path: None})  # back to a number
    assert out.ok and (lib.get_album(targets[1].album_id)["volume"], lib.get_album(targets[1].album_id)["alternate_number"]) == (4, None)


def test_a_dash_in_the_form_empties_a_collection_the_site_gives_on_every_album(tmp_path):
    from bdnex.library import AlbumInfo, Library, SeriesInfo, bulk
    from bdnex.organizer import template

    with Library(tmp_path / "lib.sqlite") as lib:
        ids = [lib.add_album(AlbumInfo("b", f"x{n}", f"Album {n}", series=SeriesInfo("b", "s", "S"), volume=n)) for n in (1, 2)]
        with lib.conn:
            lib.conn.execute("UPDATE albums SET extra = ? WHERE id = ?", ('{"edition_fields": {"Collection": "Pilote"}}', ids[0]))
        lib.edit_album(ids[1], {"collection": "Other"})
        assert bulk.shared(lib, ids)["collection"] is None  # they differ: the form says "(several values)"
        out = bulk.apply(lib, [bulk.Target(f"/x/{n}.cbz", album_id=i) for n, i in enumerate(ids)], {"collection": ""}, mark=False)
        assert out.ok and out.changed == 2
        assert [template.fields_for(lib.get_album(i))["collection"] for i in ids] == ["", ""]  # none on both, whatever they had
        assert bulk.shared(lib, ids)["collection"] == ""


def test_restore_puts_a_field_back_to_what_the_site_says_for_each_album(lib, make_cbz):
    targets = [make(lib, make_cbz, n) for n in (1, 2)]
    bulk.apply(lib, targets, {"publisher": "Mine", "category": "BD"})
    site = {targets[0].album_id: {"publisher": "Casterman", "category": ""}, targets[1].album_id: {"publisher": "Dupuis", "category": ""}}
    out = bulk.apply(lib, targets, {}, restore=["publisher"], site_of=lambda album_id: site[album_id])
    assert out.ok
    assert [lib.get_album(t.album_id)["publisher"] for t in targets] == ["Casterman", "Dupuis"]  # each its own
    assert lib.get_album(targets[0].album_id)["category"] == "BD"  # not asked: left alone


def test_restore_leaves_alone_an_album_with_no_site_value_and_what_you_type_wins(lib, make_cbz):
    targets = [make(lib, make_cbz, n) for n in (1, 2)]
    bulk.apply(lib, targets, {"publisher": "Mine"})
    out = bulk.apply(lib, targets, {}, restore=["publisher"], site_of=lambda album_id: None)
    assert out.ok and [lib.get_album(t.album_id)["publisher"] for t in targets] == ["Mine", "Mine"]
    out = bulk.apply(lib, targets, {"publisher": "Typed"}, restore=["publisher"], site_of=lambda album_id: {"publisher": "Casterman"})
    assert [lib.get_album(t.album_id)["publisher"] for t in targets] == ["Typed", "Typed"]


def test_the_form_of_a_site_page_and_no_site_form_for_a_hand_written_album(lib, make_cbz):
    from bdnex.library import manual

    info = AlbumInfo("b", "9", "Le Lotus bleu", series=SeriesInfo("b", "s", "Tintin"), volume=5, publisher="Casterman", year=1936,
                     credits={"Writer": ["Hergé"]}, genres=["Aventure"], extra={"edition_fields": {"Collection": "Classiques"}})
    form = manual.form_of_info(info)
    assert (form["series"], form["volume"], form["publisher"], form["year"], form["writer"], form["collection"]) == (
        "Tintin", "5", "Casterman", "1936", "Hergé", "Classiques")
    album = manual.create(lib, make_cbz("m.cbz"), {"series": "X", "title": "x"})
    assert manual.site_form(None, lib, album) is None and not manual.is_site_album(lib, album)


def test_a_restored_field_forgets_your_edit_so_the_site_value_is_in_use_again(lib, make_cbz):
    from bdnex.library import manual

    target = make(lib, make_cbz, 1, collection="Site collection")
    bulk.apply(lib, [target], {"publisher": "Mine", "collection": "Mine too", "writer": "Me"})
    assert lib.get_album(target.album_id)["extra"]["edits"]["publisher"] == "Mine"
    site = {"publisher": "Casterman", "collection": "Site collection", "writer": ""}
    out = bulk.apply(lib, [target], {}, restore=["publisher", "collection", "writer"], site_of=lambda album_id: site)
    assert out.ok
    album = lib.get_album(target.album_id)
    edits = album["extra"].get("edits", {})
    assert album["publisher"] == "Casterman" and "publisher" not in edits and "collection" not in edits and "credits" not in edits
    assert album["collection"] is None and manual.form_of(lib, target.album_id)["collection"] == ""  # (the stored page of a test album has none)


def test_a_number_typed_in_the_form_is_set_as_a_number(lib, make_cbz):
    """The form gives text: `1965` must be the year 1965 (it used to be refused as "not a whole number")."""
    targets = [make(lib, make_cbz, n) for n in (1, 2)]
    out = bulk.apply(lib, targets, {"year": "1965", "pages": "48", "month": "6"})
    assert out.ok and out.changed == 2
    got = [lib.get_album(t.album_id) for t in targets]
    assert {(a["year"], a["pages"], a["month"]) for a in got} == {(1965, 48, 6)}
    assert not bulk.apply(lib, targets, {"month": "13"}).ok  # still checked: out of range


def test_three_files_of_one_album_can_be_numbered_one_two_three(lib, make_cbz):
    """Three files linked to one site page (it lists one volume) share an album: numbering them used to be refused, or one number
    changed all three. The files after the first get a copy of the album of their own."""
    from bdnex.library import twins

    first = make(lib, make_cbz, 1, collection="Hergé")
    others = []
    for name in ("b.cbz", "c.cbz"):
        path = make_cbz(name)
        lib.add_file(path, first.album_id)
        others.append(Target(path, first.album_id))
    targets = [first, *others]
    out = bulk.apply(lib, targets, {}, volumes={t.path: n for n, t in enumerate(targets, 1)})
    assert out.ok and out.split == 2
    albums = [lib.get_file(t.path)["album_id"] for t in targets]
    assert len(set(albums)) == 3  # one album each
    assert [lib.get_album(a)["volume"] for a in albums] == [1, 2, 3]
    assert {lib.get_album(a)["series"] for a in albums} == {"Tintin"}
    assert lib.get_album(albums[1])["collection"] == "Hergé"  # the copy has what the first has
    assert all(not lib.get_file(t.path)["spare"] for t in targets)
    with pytest.raises(ValueError):
        twins.own_album(lib, make_cbz("loose.cbz"), 4)  # a file with no album has nothing to copy


def test_a_number_for_a_file_whose_album_has_other_files_gives_it_an_album_of_its_own(lib, make_cbz):
    first = make(lib, make_cbz, 1)
    other = Target(make_cbz("b.cbz"), first.album_id)
    lib.add_file(other.path, first.album_id)
    out = bulk.apply(lib, [other], {}, volumes={other.path: 2})  # only one of the two is in the selection
    assert out.ok and out.split == 1
    mine = lib.get_file(other.path)["album_id"]
    assert mine != first.album_id and lib.get_album(mine)["volume"] == 2 and lib.get_album(first.album_id)["volume"] == 1


def test_only_these_files_takes_a_copy_when_the_album_is_shared_and_all_the_fields_change_on_it(lib, make_cbz):
    first = make(lib, make_cbz, 1)
    other = Target(make_cbz("b.cbz"), first.album_id)
    lib.add_file(other.path, first.album_id)
    shared_edit = bulk.apply(lib, [other], {"publisher": "Dupuis"})  # without `own`: the album is shared, so both change
    assert shared_edit.ok and lib.get_album(first.album_id)["publisher"] == "Dupuis"
    out = bulk.apply(lib, [other], {"title": "Scénario", "pages": "12"}, own=True)
    mine = lib.get_album(lib.get_file(other.path)["album_id"])
    assert out.ok and out.split == 1 and (mine["title"], mine["pages"], mine["publisher"]) == ("Scénario", 12, "Dupuis")
    assert lib.get_album(first.album_id)["title"] == "Album 1"  # the other file's album is untouched


def test_an_unknown_kind_is_refused_and_names_the_kind(lib, make_cbz):
    targets = [make(lib, make_cbz, 1)]
    out = bulk.apply(lib, targets, {"collection": "Mine"}, kind="trilogy")
    assert not out.ok and out.changed == 0 and "trilogy" in out.problems[0]
    assert lib.get_album(targets[0].album_id)["collection"] is None


def test_a_file_without_album_whose_new_album_is_refused_is_named_with_the_reason_and_nothing_is_written(lib, make_cbz):
    good = make(lib, make_cbz, 1)
    loose = bulk.Target(make_cbz("Loose.cbz", pages=2), None)
    lib.add_file(loose.path)
    out = bulk.apply(lib, [good, loose], {"title": "New", "year": "twenty", "collection": "Mine"})
    assert not out.ok and out.changed == 0
    assert any("Loose.cbz" in problem for problem in out.problems)
    assert lib.get_album(good.album_id)["collection"] is None
