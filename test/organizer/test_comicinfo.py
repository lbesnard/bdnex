import xml.etree.ElementTree as ET
import pytest
import xmlschema

from bdnex.organizer import comicinfo

SERIES_ALBUM = {
    "title": "Redwin de la Forge", "series": "Nains", "kind": "series", "volume": 1, "alternate_number": None,
    "year": 2015, "month": 6, "day": 3, "pages": 56, "rating": 4.25, "summary": "Résumé & <co>",
    "publisher": "Soleil Productions", "isbn": "978-2-302-04644-3", "language": "fr", "format": "Grand format",
    "url": "https://www.bedetheque.com/BD-Nains-Tome-1-245127.html",
    "credits": {"Writer": ["Jarry, Nicolas"], "Penciller": ["Goux, Pierre-Denis", "Autre"]},
    "genres": ["Fantasy", "Aventure"]}
ONESHOT = {"title": "La bibliomule de Cordoue", "series": None, "kind": "oneshot", "volume": None,
           "alternate_number": None, "credits": {}, "genres": []}


def test_series_album_fields():
    f = comicinfo.album_to_fields(SERIES_ALBUM, page_count=3)
    assert f["Series"] == "Nains" and f["Number"] == "1" and f["Volume"] == "1"
    assert f["Writer"] == "Nicolas Jarry" and f["Penciller"] == "Pierre-Denis Goux, Autre"  # (first name first: a comma separates people)
    assert (f["Year"], f["Month"], f["Day"]) == ("2015", "6", "3")
    assert f["PageCount"] == "3"  # the real count wins over the site's "planches"
    assert f["CommunityRating"] == "4.25" and f["Genre"] == "Fantasy, Aventure"
    assert f["Notes"] == "ISBN: 978-2-302-04644-3" and f["LanguageISO"] == "fr"


def test_oneshot_uses_title_as_series_and_has_no_number():
    f = comicinfo.album_to_fields(ONESHOT)
    assert f == {"Title": "La bibliomule de Cordoue", "Series": "La bibliomule de Cordoue"}


def test_alternate_number_and_rating_clamped():
    f = comicinfo.album_to_fields({**SERIES_ALBUM, "volume": None, "alternate_number": "Hors-série", "rating": 9})
    assert "Number" not in f and f["AlternateNumber"] == "Hors-série" and f["CommunityRating"] == "5.00"


def test_xml_is_valid_roundtrips_and_escapes():
    data = comicinfo.build_xml(comicinfo.album_to_fields(SERIES_ALBUM, 3))
    assert data.startswith(b"<?xml") and b"&amp;" in data
    parsed = comicinfo.parse_xml(data)
    assert parsed["Summary"] == "Résumé & <co>" and parsed["Series"] == "Nains"


def test_invalid_field_rejected_by_schema():
    with pytest.raises(xmlschema.XMLSchemaException):
        comicinfo.build_xml({"Title": "x", "CommunityRating": "12"})


def test_diff_reports_added_and_changed_values_only():
    old = {"Title": "A", "Series": "S", "Writer": "W", "Manga": "No", "Notes": "keep"}
    new = {"Title": "B", "Series": "S", "Year": "2015"}
    diff = comicinfo.diff_fields(old, new)
    assert diff == ["~ Title: A  ->  B", "+ Year: 2015"]
    assert comicinfo.diff_fields(new, new) == []


def test_a_field_the_database_lacks_is_never_a_difference():
    old = {"Format": "One Shot", "Writer": "W", "Title": "T"}
    assert comicinfo.diff_fields(old, {"Title": "T"}) == []  # nothing to decide: nothing is erased


def test_merge_database_wins_where_it_has_a_value_and_the_rest_is_kept():
    merged = comicinfo.merge_with_existing({"Title": "old", "Manga": "No", "Format": "One Shot"}, {"Title": "new"})
    assert merged == {"Title": "new", "Manga": "No", "Format": "One Shot"}


# --------------------------------------------------------------- readable differences
def test_change_is_a_plain_string_with_its_parts_attached():
    [change] = comicinfo.diff_fields({"Series": "A"}, {"Series": "B"})
    assert isinstance(change, str) and change == "~ Series: A  ->  B"
    assert (change.kind, change.field, change.before, change.after, change.note) == ("~", "Series", "A", "B", "")


def test_squash_collapses_newlines_and_runs_of_spaces():
    assert comicinfo.squash("a\n\n  b \t c ") == "a b c" and comicinfo.squash(None) is None


def test_short_values_are_shown_in_full():
    assert comicinfo.excerpts("a" * 100, "b" * 100) == ("a" * 100, "b" * 100, "")


def test_long_values_are_cut_around_their_first_difference():
    common = "mot " * 100
    before, after, note = comicinfo.excerpts(common + "UN reste", common + "DEUX reste")
    assert "UN" in before and "DEUX" in after and before.startswith("…") and len(before) <= 102
    assert note == f"({len(common) + 8} -> {len(common) + 10} characters, first difference at {len(common)})"
    assert after.split("UN")[0] == "" or "UN" not in after  # each side shows its own text


def test_a_long_value_present_on_one_side_only_is_cut_to_its_start():
    before, after, note = comicinfo.excerpts(None, "x" * 500)
    assert before is None and after == "x" * 100 + "…" and note == "(500 characters)"
    before, after, note = comicinfo.excerpts("y" * 500, None)
    assert after is None and before == "y" * 100 + "…"


def test_multiline_values_become_one_line_in_the_plain_text():
    [change] = comicinfo.diff_fields({"Summary": "line one\nline two"}, {"Summary": "line one\nline 2"})
    assert "\n" not in change and change == "~ Summary: line one line two  ->  line one line 2"


def test_a_huge_summary_no_longer_floods_the_output():
    old = {"Summary": ("Un texte. " * 400) + "fin A"}
    new = {"Summary": ("Un texte. " * 200) + "fin B"}
    [change] = comicinfo.diff_fields(old, new)
    assert len(change) < 400 and "characters, first difference at" in change


def test_a_rewrite_keeps_the_pages_element_an_existing_file_had():
    existing = (b'<ComicInfo><Title>Old</Title><Pages><Page Image="0" Type="FrontCover"/><Page Image="1" Type="Story"/></Pages></ComicInfo>')
    new = comicinfo.build_xml({"Title": "New", "Series": "Nains"}, keep=existing)
    from xml.etree import ElementTree as ET

    root = ET.fromstring(new)
    assert root.find("Title").text == "New" and root.find("Series").text == "Nains"
    assert [p.get("Type") for p in root.find("Pages")] == ["FrontCover", "Story"]  # the page types ComicTagger or Komga wrote
    assert ET.fromstring(comicinfo.build_xml({"Title": "x"})).find("Pages") is None  # nothing to keep: nothing added
    assert ET.fromstring(comicinfo.build_xml({"Title": "x"}, keep=b"not xml")).find("Title").text == "x"  # unreadable: ignored


def test_fields_other_tools_wrote_are_kept_not_refused():
    """A file tagged by another tool has Artist / Tags, which the packaged schema does not list: they stay, the rest is still checked."""
    existing = b"<ComicInfo><Artist>Enki Bilal</Artist><Tags>a, b</Tags><Title>Old</Title></ComicInfo>"
    fields = comicinfo.merge_with_existing(comicinfo.parse_xml(existing), {"Title": "New"})
    root = ET.fromstring(comicinfo.build_xml(fields, keep=existing))
    assert root.find("Artist").text == "Enki Bilal" and root.find("Tags").text == "a, b" and root.find("Title").text == "New"
    with pytest.raises(Exception):
        comicinfo.build_xml({"Artist": "x", "CommunityRating": "12"})  # a known field is still validated


# ComicInfo says several creators are separated by commas, and Komga splits a creator field on "," only: "Rochette, Jean-Marc" became two people.
def test_a_person_is_written_first_name_first_so_a_comma_only_separates_people():
    assert comicinfo.person("Rochette, Jean-Marc") == "Jean-Marc Rochette"
    assert comicinfo.person("De Jongh, Aimée") == "Aimée De Jongh"
    assert comicinfo.person("Hergé") == "Hergé" and comicinfo.person("  Zep ") == "Zep"  # no comma: as it is
    assert comicinfo.person("A, B, C") == "A, B, C" and comicinfo.person(", Marc") == ", Marc"  # not a "Last, First": left alone


def test_the_credits_of_an_album_split_into_the_same_people_as_the_library_has():
    album = {**SERIES_ALBUM, "credits": {"Writer": ["Christin, Pierre", "Hergé"], "Colorist": ["Rochette, Jean-Marc"]}}
    fields = comicinfo.album_to_fields(album)
    assert fields["Writer"] == "Pierre Christin, Hergé" and fields["Colorist"] == "Jean-Marc Rochette"
    komga_reads = lambda value: [p.strip() for p in value.split(",") if p.strip()]  # what Komga's ComicInfoProvider does
    assert komga_reads(fields["Writer"]) == ["Pierre Christin", "Hergé"] and komga_reads(fields["Colorist"]) == ["Jean-Marc Rochette"]
    assert comicinfo.album_to_fields(album, legacy=True)["Colorist"] == "Rochette, Jean-Marc"  # how bdnex wrote it before (two people to Komga)


# The site writes `Lepage, Emmanuel (2)` for the second author of that name: a label of the library's person, not part of the name Komga should show.
def test_the_sites_number_for_a_namesake_is_not_written_into_the_name():
    assert comicinfo.person("Lepage, Emmanuel (2)") == "Emmanuel Lepage"
    assert comicinfo.person("Dubois, Pierre (1)") == "Pierre Dubois"
    assert comicinfo.person("Walter (1)") == "Walter" and comicinfo.person("Walter (12) ") == "Walter"  # no comma: the number still goes
    assert comicinfo.person("Batet, François (2)") == "François Batet"
    assert comicinfo.person("Zep (1998)") == "Zep (1998)" and comicinfo.person("Moi (A)") == "Moi (A)"  # a year or a word in brackets is part of the name
    album = {**SERIES_ALBUM, "credits": {"Writer": ["Lepage, Emmanuel (2)"], "Penciller": ["Lepage, Emmanuel"]}}
    assert comicinfo.album_to_fields(album)["Writer"] == comicinfo.album_to_fields(album)["Penciller"] == "Emmanuel Lepage"


def test_a_python_style_boolean_in_the_kept_pages_does_not_refuse_the_file():
    """A file whose Pages say DoublePage="False" (a tool that prints a Python boolean) failed with "'False' is not a boolean value": the whole file
    could not be written. The kept pages get the XML spelling; their page types and every other value stay."""
    from xml.etree import ElementTree as ET

    existing = (b'<ComicInfo><Pages><Page DoublePage="False" Image="0" ImageHeight="3300" Type="FrontCover"/>'
                b'<Page DoublePage="True" Image="1" Type="Story"/><Page DoublePage="false" Image="2"/></Pages></ComicInfo>')
    root = ET.fromstring(comicinfo.build_xml({"Title": "New"}, keep=existing))
    pages = list(root.find("Pages"))
    assert [p.get("DoublePage") for p in pages] == ["false", "true", "false"]
    assert [p.get("Type") for p in pages] == ["FrontCover", "Story", None] and pages[0].get("ImageHeight") == "3300"  # nothing else touched
    assert root.find("Title").text == "New"
