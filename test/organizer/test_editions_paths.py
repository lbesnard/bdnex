"""Two editions of one album are two books: `$edition` in the paths template names them apart, and when the template does not, `move` says so
instead of writing one over the other (or sending one to the spare folder)."""

import os

import pytest

from bdnex.library import AlbumInfo, Library, SeriesInfo, editions
from bdnex.organizer.organizer import FAILED, MOVE, MOVED, Organizer

from .test_organizer import FakePrompter, registered, settings_for

EDITIONS = [{"id": "1", "label": "Tome 1", "badge": "EO", "publisher": "Glénat", "pages": "216"},
            {"id": "2", "label": "Tome 1 a2005", "publisher": "Glénat", "pages": "216"},
            {"id": "3", "label": "Tome 1 b2016", "publisher": "Glénat", "pages": "212"}]
SERIES = "Series/$series/$series - T$volume:02 - $title%ifdef{edition, ($edition)}"
PLAIN = {"series": "Series/$series/$series - T$volume:02 - $title"}  # a template with no $edition (the old default, or your own)


@pytest.fixture
def lib():
    with Library(":memory:") as library:
        yield library


def album(lib):
    return lib.add_album(AlbumInfo("bedetheque", "1", "Ange", series=SeriesInfo("bedetheque", "s", "Gunnm"), volume=1, language="fr",
                                   extra={"editions": EDITIONS}))


def two_files(lib, make_cbz, spare_second=False):
    album_id = album(lib)
    first = registered(lib, make_cbz("eo.cbz", pages=3), album_id)
    second = registered(lib, make_cbz("reprint.cbz", pages=4), album_id)
    if spare_second:
        lib.set_file_fields(second["path"], spare=1)
    return album_id, first, second


def test_the_edition_is_a_template_field_and_a_file_nothing_was_chosen_for_has_none(lib, make_cbz, tmp_path):
    settings = settings_for(tmp_path, paths={"series": SERIES})
    album_id = album(lib)
    plain = registered(lib, make_cbz("a.cbz"), album_id)
    other = registered(lib, make_cbz("b.cbz", pages=4), album_id)
    editions.choose(lib, other["path"], "2")
    lib.set_file_fields(other["path"], spare=0)
    first = Organizer(lib, settings).process(plain, MOVE)
    second = Organizer(lib, settings).process(lib.get_file(other["path"]), MOVE)
    assert first.outcome == MOVED and first.dest.endswith("Gunnm - T01 - Ange.cbz")
    assert second.outcome == MOVED and second.dest.endswith("Gunnm - T01 - Ange (a2005).cbz")
    assert os.path.exists(first.dest) and os.path.exists(second.dest)  # two books, two files


def test_without_edition_in_the_template_two_editions_are_an_error_that_names_the_fix_and_nothing_moves(lib, make_cbz, tmp_path):
    settings = settings_for(tmp_path, paths=PLAIN)
    album_id, first, second = two_files(lib, make_cbz)
    editions.choose(lib, second["path"], "3")
    result = Organizer(lib, settings, FakePrompter(collision="replace")).process(lib.get_file(second["path"]), MOVE)
    assert result.outcome == FAILED and "$edition" in result.note and "eo.cbz" in result.note
    assert os.path.exists(second["path"]) and lib.get_file(second["path"]) is not None  # not moved, not replaced, not asked about
    back = Organizer(lib, settings).process(lib.get_file(first["path"]), MOVE)
    assert back.outcome == FAILED and "reprint.cbz" in back.note  # (and the other way round)


def test_a_preview_says_the_same_and_changes_nothing(lib, make_cbz, tmp_path):
    settings = settings_for(tmp_path, paths=PLAIN)
    album_id, first, second = two_files(lib, make_cbz)
    editions.choose(lib, second["path"], "3")
    result = Organizer(lib, settings, pretend=True).process(lib.get_file(second["path"]), MOVE)
    assert result.outcome == FAILED and "$edition" in result.note
    assert not os.path.exists(tmp_path / "library")


def test_the_default_template_already_names_two_editions_apart(lib, make_cbz, tmp_path):
    settings = settings_for(tmp_path)  # bdnex's own default: it ends with %ifdef{edition, [$edition]}
    album_id, first, second = two_files(lib, make_cbz)
    editions.choose(lib, second["path"], "3")
    one = Organizer(lib, settings).process(lib.get_file(first["path"]), MOVE)
    two = Organizer(lib, settings).process(lib.get_file(second["path"]), MOVE)
    assert one.outcome == two.outcome == MOVED
    assert one.dest.endswith("Gunnm - T01 - Ange.cbz") and two.dest.endswith("Gunnm - T01 - Ange [b2016].cbz")


def test_two_files_of_the_same_edition_are_still_the_ordinary_collision(lib, make_cbz, tmp_path):
    settings = settings_for(tmp_path)
    album_id, first, second = two_files(lib, make_cbz)
    editions.choose(lib, first["path"], "2")
    editions.choose(lib, second["path"], "2")
    Organizer(lib, settings, FakePrompter(collision="skip")).process(lib.get_file(first["path"]), MOVE)
    result = Organizer(lib, settings, FakePrompter(collision="skip")).process(lib.get_file(second["path"]), MOVE)
    assert result.outcome != FAILED  # asked, as before (here: skipped)


def test_nothing_chosen_on_either_file_changes_nothing(lib, make_cbz, tmp_path):
    settings = settings_for(tmp_path, paths=PLAIN)
    album_id, first, second = two_files(lib, make_cbz)
    Organizer(lib, settings).process(lib.get_file(first["path"]), MOVE)
    result = Organizer(lib, settings, FakePrompter(collision="skip")).process(lib.get_file(second["path"]), MOVE)
    assert result.outcome != FAILED and "$edition" not in (result.note or "")


def test_the_original_chosen_and_nothing_chosen_are_the_same_edition(lib, make_cbz, tmp_path):
    album_id, first, second = two_files(lib, make_cbz)
    editions.choose(lib, second["path"], "1")
    assert not editions.differ(lib, lib.get_album(album_id), "1", None) and editions.differ(lib, lib.get_album(album_id), "2", None)
    assert not editions.differ(lib, lib.get_album(album_id), None, None) and editions.differ(lib, lib.get_album(album_id), "2", "3")
    assert not editions.differ(lib, lib.get_album(album_id), "2", "2")


def test_a_different_edition_stops_being_a_spare_but_a_copy_of_the_same_edition_stays_one(lib, make_cbz):
    album_id, first, second = two_files(lib, make_cbz, spare_second=True)
    editions.choose(lib, second["path"], "1")  # the original, like the main file: a spare copy of it
    assert lib.get_file(second["path"])["spare"] == 1
    editions.choose(lib, second["path"], "3")
    assert lib.get_file(second["path"])["spare"] == 0  # another book
    other = registered(lib, make_cbz("third.cbz", pages=5), album_id)
    lib.set_file_fields(other["path"], spare=1)
    editions.choose(lib, other["path"], "3")  # same edition as a main file now
    assert lib.get_file(other["path"])["spare"] == 1


def test_clearing_the_edition_or_a_lone_file_never_changes_the_spare_flag(lib, make_cbz):
    album_id = album(lib)
    only = registered(lib, make_cbz("only.cbz"), album_id)
    lib.set_file_fields(only["path"], spare=1)
    editions.choose(lib, only["path"], "2")  # no main file: nothing to differ from
    assert lib.get_file(only["path"])["spare"] == 1
    editions.choose(lib, only["path"], None)
    assert lib.get_file(only["path"])["spare"] == 1


# The site gives one badge to several editions: EO is the original and its two special printings (labelled "Tome 4 TL1", "Tome 4 TL2").
SHARED = [{"id": "10", "label": "Tome 4", "badge": "EO", "publisher": "Dargaud"},
          {"id": "11", "label": "Tome 4 TL1", "badge": "EO", "publisher": "Dargaud - Librairie Bulle"},
          {"id": "12", "label": "Tome 4 TL2", "badge": "EO", "publisher": "Dargaud - Canal BD"},
          {"id": "13", "label": "Tome 4 TT", "badge": "Tirage de tête", "publisher": "Black & White"}]


def shared_album(lib):
    return lib.add_album(AlbumInfo("bedetheque", "2", "Solitude", series=SeriesInfo("bedetheque", "c", "Charlotte"), volume=4, language="fr",
                                   extra={"editions": SHARED}))


def test_editions_that_share_a_badge_get_names_that_tell_them_apart_and_the_plain_original_keeps_its_own(lib, make_cbz, tmp_path):
    settings = settings_for(tmp_path)
    album_id = shared_album(lib)
    files = {}
    for number, edition in enumerate(("10", "11", "12", "13")):
        files[edition] = registered(lib, make_cbz(f"f{number}.cbz", pages=2 + number), album_id)
        editions.choose(lib, files[edition]["path"], edition)
        lib.set_file_fields(files[edition]["path"], spare=0)
    where = {e: Organizer(lib, settings, pretend=True).process(lib.get_file(f["path"]), MOVE) for e, f in files.items()}
    assert all(r.outcome != FAILED for r in where.values()), [r.note for r in where.values()]
    names = {e: os.path.basename(r.dest) for e, r in where.items()}
    assert names == {"10": "Charlotte - T04 - Solitude [EO].cbz", "11": "Charlotte - T04 - Solitude [EO TL1].cbz",
                     "12": "Charlotte - T04 - Solitude [EO TL2].cbz", "13": "Charlotte - T04 - Solitude [Tirage de tête].cbz"}


def test_a_lone_printing_or_editions_with_different_names_are_named_as_before(lib, make_cbz, tmp_path):
    settings = settings_for(tmp_path)
    album_id = shared_album(lib)
    lone = registered(lib, make_cbz("lone.cbz"), album_id)
    editions.choose(lib, lone["path"], "11")  # (nothing else of the album is here: no clash, so no new name)
    assert os.path.basename(Organizer(lib, settings, pretend=True).process(lib.get_file(lone["path"]), MOVE).dest) == "Charlotte - T04 - Solitude [EO].cbz"
    other = registered(lib, make_cbz("other.cbz", pages=5), album_id)
    editions.choose(lib, other["path"], "13")
    lib.set_file_fields(other["path"], spare=0)
    assert os.path.basename(Organizer(lib, settings, pretend=True).process(lib.get_file(lone["path"]), MOVE).dest) == "Charlotte - T04 - Solitude [EO].cbz"
