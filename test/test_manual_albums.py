"""Albums written by hand: the form, the album it makes, the file linked."""

import pytest

from bdnex.library import AlbumInfo, Library, manual


def test_a_file_gets_an_album_written_by_hand_and_it_can_be_edited(make_cbz):
    lib = Library(":memory:")
    path = make_cbz("Fell 02 (2005).cbz")
    lib.add_file(path, lib.add_album(AlbumInfo("b", "1", "wrong")))  # a file the review screen shows: it is in the library
    album = manual.create(lib, path, {"series": "Fell", "volume": "2", "publisher": "Image", "year": "2005",
                                      "writer": "Warren Ellis; Ben Templesmith", "genres": "Policier, Horreur"})
    got = lib.get_album(album)
    assert (got["source"], got["series"], got["volume"], got["title"]) == ("manual", "Fell", 2, "Fell - T02")
    assert sorted(got["credits"]["Writer"]) == ["Ben Templesmith", "Warren Ellis"] and sorted(got["genres"]) == ["Horreur", "Policier"]
    assert lib.get_file(path)["album_id"] == album and manual.is_manual(lib, album)
    form = manual.form_of(lib, album)
    assert form["publisher"] == "Image" and sorted(form["writer"].split("; ")) == ["Ben Templesmith", "Warren Ellis"]
    manual.update(lib, album, {**form, "title": "Feral City", "year": "2006"})
    assert lib.get_album(album)["title"] == "Feral City" and lib.get_album(album)["year"] == 2006


def test_the_form_covers_every_field_bdnex_edit_has(make_cbz):
    lib = Library(":memory:")
    path = make_cbz("Doc.cbz")
    album = manual.create(lib, path, {
        "series": "Amazonie", "volume": "", "alternate_number": "Making-of", "title": "Les coulisses", "subseries": "Making-of",
        "collection": "Kathy Austin", "cycle": "3",
        "publisher": "Glénat", "isbn": "978-2-7234-0000-0", "year": "2020", "month": "6", "day": "15",
        "language": "fr", "format": "Format normal", "pages": "48",
        "writer": "A", "artist": "B", "inker": "C", "colorist": "D", "letterer": "E", "coverartist": "F",
        "genres": "Documentaire", "summary": "Un bonus",
    })
    got = lib.get_album(album)
    assert got["alternate_number"] == "Making-of" and got["subseries"] == "Making-of" and got["isbn"] == "978-2-7234-0000-0"
    assert got["collection"] == "Kathy Austin" and got["cycle"] == "3"
    assert (got["month"], got["day"], got["pages"], got["language"], got["format"]) == (6, 15, 48, "fr", "Format normal")
    assert got["credits"] == {"Writer": ["A"], "Penciller": ["B"], "Inker": ["C"], "Colorist": ["D"], "Letterer": ["E"], "CoverArtist": ["F"]}
    form = manual.form_of(lib, album)
    assert form["isbn"] == "978-2-7234-0000-0" and form["subseries"] == "Making-of" and form["coverartist"] == "F"
    assert form["collection"] == "Kathy Austin" and form["cycle"] == "3"
    manual.update(lib, album, {**form, "subseries": "", "isbn": "", "collection": "", "cycle": ""})
    got = lib.get_album(album)
    assert got["subseries"] is None and got["isbn"] is None  # cleared, not left as empty text
    assert got["collection"] is None and got["cycle"] is None


def test_several_files_make_one_series_each_with_its_own_volume(make_cbz):
    lib = Library(":memory:")
    paths = [make_cbz(f"Fell 0{n}.cbz") for n in (2, 3)]
    for path in paths:
        lib.add_file(path, lib.add_album(AlbumInfo("b", path, "wrong")))
    ids = manual.create_series(lib, [(paths[0], 2), (paths[1], 3)], {"series": "Fell", "publisher": "Image"})
    albums = [lib.get_album(i) for i in ids]
    assert [a["volume"] for a in albums] == [2, 3] and {a["series"] for a in albums} == {"Fell"}
    assert len(lib.conn.execute("SELECT id FROM series").fetchall()) == 1  # one series, not one per file


def test_the_form_says_what_is_wrong(make_cbz):
    lib = Library(":memory:")
    path = make_cbz("A.cbz")
    with pytest.raises(manual.FormError):
        manual.create(lib, path, {"series": "A", "volume": "abc"})
    with pytest.raises(manual.FormError):
        manual.create_series(lib, [(path, 1)], {"series": " "})


def test_a_first_form_comes_from_the_folder_and_the_name():
    assert manual.guess("/c/Comics/fell/Fell 02 (2005) (c2c).cbz") == {"series": "fell", "volume": "2"}
    assert manual.guess("/c/Comics/Sons Of Anarchy/Sons Of Anarchy - SOA3.pdf")["volume"] == "3"


def test_a_file_the_import_skipped_is_registered_with_its_hand_written_album(make_cbz):
    lib = Library(":memory:")
    path = make_cbz("Skipped.cbz")
    album = manual.create(lib, path, {"series": "S", "volume": "1"})
    assert lib.get_file(path)["album_id"] == album


def test_two_series_names_that_fold_alike_stay_two_series_and_one_name_stays_one(make_cbz):
    from bdnex.library import manual

    assert manual.series_key("C++") != manual.series_key("C#") and manual.series_key("!!") != manual.series_key("??")
    assert manual.series_key("Les Nains") == manual.series_key("Les Nains ")
    with Library(":memory:") as lib:
        a = manual.create(lib, make_cbz("a.cbz"), {"series": "C++"}, 1)
        b = manual.create(lib, make_cbz("b.cbz"), {"series": "C#"}, 1)
        c = manual.create(lib, make_cbz("c.cbz"), {"series": "C++"}, 2)
        assert lib.get_album(a)["series"] == "C++" and lib.get_album(b)["series"] == "C#"  # the second did not rename the first
        assert lib.get_album(c)["series"] == "C++" and lib.series_albums(a) == [a, c]


def test_a_name_with_a_comma_is_not_split_when_the_form_is_saved_again(make_cbz):
    from bdnex.library import manual

    with Library(":memory:") as lib:
        album_id = manual.create(lib, make_cbz("a.cbz"), {"series": "S", "writer": "Dupuy, Philippe; Berberian"}, 1)
        form = manual.form_of(lib, album_id)
        manual.update(lib, album_id, form)
        assert sorted(lib.get_album(album_id)["credits"]["Writer"]) == ["Berberian", "Dupuy, Philippe"]


def test_clearing_the_series_name_makes_the_album_a_one_shot_and_it_stays_one(make_cbz):
    lib = Library(":memory:")
    path, other = make_cbz("Fell 02.cbz"), make_cbz("Fell 03.cbz")
    one = manual.create(lib, path, {"series": "Fell", "volume": "2", "title": "Feral City"})
    two = manual.create(lib, other, {"series": "Fell", "volume": "3", "title": "Suite"})
    assert lib.get_album(one)["kind"] == "series"
    manual.update(lib, one, {**manual.form_of(lib, one), "series": ""})
    got = lib.get_album(one)
    assert got["kind"] == "oneshot" and got["series"] is None and manual.form_of(lib, one)["series"] == ""  # `e` again: still empty
    assert lib.get_album(two)["series"] == "Fell"  # only this album leaves: the other volume keeps its series
    manual.update(lib, one, manual.form_of(lib, one))  # saved again as it is: still a one-shot
    assert lib.get_album(one)["kind"] == "oneshot"


def test_typing_a_series_name_on_a_one_shot_makes_it_a_series_album(make_cbz):
    lib = Library(":memory:")
    album = manual.create(lib, make_cbz("Doc.cbz"), {"title": "Les coulisses"})
    assert lib.get_album(album)["kind"] == "oneshot"
    manual.update(lib, album, {**manual.form_of(lib, album), "series": "Amazonie"})
    got = lib.get_album(album)
    assert got["kind"] == "series" and got["series"] == "Amazonie" and manual.form_of(lib, album)["series"] == "Amazonie"


def test_a_name_with_a_comma_is_one_person_and_only_a_semicolon_separates_people(tmp_path, make_cbz):
    """`Giraud, Jean` is `Last, First`: one person (85% of the names of a real library have that comma), as in `bdnex edit --set`; genres still split on commas."""
    with Library(tmp_path / "l.sqlite", root=tmp_path) as lib:
        album_id = manual.create(lib, make_cbz("a.cbz"), {"series": "S", "writer": "Giraud, Jean", "artist": "Giraud, Jean; Moebius", "colorist": "Moebius",
                                                           "genres": "Western, Humour"}, 1)
        album = lib.get_album(album_id)
    assert album["credits"]["Writer"] == ["Giraud, Jean"] and sorted(album["credits"]["Penciller"]) == ["Giraud, Jean", "Moebius"]
    assert album["credits"]["Colorist"] == ["Moebius"] and sorted(album["genres"]) == ["Humour", "Western"]
