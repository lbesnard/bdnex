"""Find a file by a few letters, as fzf does."""

import types

import pytest

from bdnex.library import AlbumInfo, Library, SeriesInfo
from bdnex.library import find


def put(lib, path, album_id=None):
    with lib.conn:
        return lib.conn.execute("INSERT INTO files(path, album_id, md5, size, format) VALUES (?, ?, 'm', 1, 'cbz')", (path, album_id)).lastrowid


@pytest.fixture
def lib(tmp_path):
    lib = Library(":memory:", root=tmp_path)
    series = SeriesInfo("b", "g", "Gunnm")
    for n, title in ((1, "Gunnm"), (3, "L'ange de la mort")):
        album = lib.add_album(AlbumInfo("b", str(n), title, series=series, volume=n))
        put(lib, f"Series/Gunnm/Gunnm - T0{n} - {title}.cbz", album)
    other = lib.add_album(AlbumInfo("b", "9", "Les nains", series=SeriesInfo("b", "n", "Nains"), volume=3))
    put(lib, "Series/Nains/Nains - T03.cbz", other)
    put(lib, "Series/Étrange/Un été étrange.cbz")
    yield lib
    lib.close()


SETTINGS = types.SimpleNamespace(match=types.SimpleNamespace(strong_threshold=90))


def found(lib, text):
    return [item["name"] for item in find.find_files(lib, SETTINGS, text)[1]]


def test_a_few_letters_in_order_find_the_file(lib):
    assert found(lib, "gun t3")[0] == "Gunnm - T03 - L'ange de la mort.cbz"  # the series and the volume, nothing else typed in full
    assert found(lib, "gnm")[:2] == ["Gunnm - T01 - Gunnm.cbz", "Gunnm - T03 - L'ange de la mort.cbz"]


def test_every_word_must_be_there_and_letters_must_be_in_order(lib):
    assert found(lib, "gunnm nains") == []
    assert found(lib, "gunnmq") == []  # a letter that is nowhere
    assert found(lib, "") == []


def test_accents_and_case_do_not_matter_and_the_folder_and_the_album_count(lib):
    assert found(lib, "ETRANGE") == ["Un été étrange.cbz"]
    assert found(lib, "ange mort") == ["Gunnm - T03 - L'ange de la mort.cbz"]  # the album's title, which the name has too
    assert found(lib, "nains") == ["Nains - T03.cbz"]  # the folder and the series name


def test_letters_together_and_at_the_start_of_words_rank_first():
    assert find.score("ang", "l'ange") > find.score("ang", "a n g i")  # side by side beats scattered
    assert find.score("gt", "gunnm t03") > find.score("gt", "agxxxxxtt")  # word starts beat the middle of a word
    assert find.score("xyz", "gunnm") is None


def test_the_result_carries_the_folder_the_album_and_the_colour(lib):
    count, items = find.find_files(lib, SETTINGS, "nains")
    assert count == 1 and items[0]["folder"] == "Series/Nains" and items[0]["album"] == "Nains - T03 - Les nains" and items[0]["level"] in ("red", "cyan", "orange", "green")


def test_the_library_is_read_once_until_its_file_changes(tmp_path):
    """Each keystroke is a request: the files are not read from SQL again for every one of them."""
    lib = Library(str(tmp_path / "l.db"), root=tmp_path)
    album = lib.add_album(AlbumInfo("b", "1", "Universal War One", volume=1))
    put(lib, "Series/Universal War One - T01.cbz", album)
    assert [i["name"] for i in find.find_files(lib, SETTINGS, "universal war")[1]] == ["Universal War One - T01.cbz"]
    reads = []
    lib.conn.set_trace_callback(reads.append)
    assert find.find_files(lib, SETTINGS, "univ war")[0] == 1 and not reads  # the same file: no SQL at all
    put(lib, "Series/Universal War Two - T02.cbz")
    assert find.find_files(lib, SETTINGS, "universal war")[0] == 2 and reads  # the library changed: read again
    lib.close()


def test_the_folders_for_the_tree_hold_the_words_not_scattered_letters(lib):
    """"nains" in order is found in many long paths; the tree keeps only the folders where the word itself is."""
    put(lib, "Series/Un autre nom/Nouvelles aventures inconnues - T01 s.cbz")  # n-a-i-n-s are all there, scattered
    count, items, folders = find.search(lib, SETTINGS, "nains")
    assert count == 2 and folders == ["Series/Nains"]
    assert find.search(lib, SETTINGS, "zzz")[2] == []


def test_a_credited_name_finds_the_files_of_the_album(lib):
    album = lib.add_album(AlbumInfo("b", "77", "Astérix le Gaulois", series=SeriesInfo("b", "a", "Astérix"), volume=1, credits={"Writer": ["Albert Uderzo"]}))
    put(lib, "Series/Astérix/Asterix - T01.cbz", album)
    count, items, folders = find.search(lib, SETTINGS, "uderzo")
    assert items[0]["name"] == "Asterix - T01.cbz" and folders == ["Series/Astérix"]  # (scattered letters elsewhere may follow in the list, not in the tree)


def test_a_search_typed_without_accents_or_odd_letters_still_matches(lib):
    put(lib, "Series/Étrange/Œuvres de Łódź - Straße.cbz")
    for typed in ("oeuvres lodz strasse", "ŒUVRES łódź", "etrange"):
        assert any("Œuvres" in i["name"] for i in find.find_files(lib, SETTINGS, typed)[1]), typed
