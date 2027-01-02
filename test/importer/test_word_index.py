"""The word index of the album list: what a person types (or a whole file name) finds the album, and what is wrong is not listed."""

import pytest

from bdnex.importer import album_search, word_index
from bdnex.importer.source import Candidate
from bdnex.importer.word_index import WordIndex, read_text


def album(number, slug, volume=None):
    return Candidate(str(number), f"https://www.bedetheque.com/BD-{slug}-{number}.html", slug.replace("-", " ").lower(), volume)


CATALOGUE = [album(1, "Sisters-Tome-10-Survitaminees", 10), album(2, "Sisters-Tome-1-Un-air-de-famille", 1),
             album(3, "Melusine-Tome-23-Fees-contre-sorciers", 23), album(4, "Melusine-Tome-2-Le-bal-des-vampires", 2),
             album(5, "Thor-Vol2-Tome-5-La-colere", 5), album(6, "Thor-Vol2-Tome-2-La-muerte", 2), album(7, "Thor-Tome-2-Le-marteau", 2),
             album(8, "Conan-the-Barbarian-Vol-1-1970-Tome-67-Talons-of-the-man-tiger", 67),
             album(9, "Pico-Bogue-Tome-8-L-original", 8), album(10, "Original-League-Tome-3-Le-retour", 3),
             album(11, "Great-Pacific-05-Chapitre-5"), album(12, "Spiderman-Tome-1-Le-debut", 1), album(13, "Agent-23-Tome-1-Mission", 1)]


class Source:
    def catalogue(self):
        return CATALOGUE


@pytest.fixture
def albums():
    return album_search.AlbumList(Source())


def ids(albums, text, limit=20):
    return [candidate.source_id for candidate, _ in albums.search(text, limit)[0]]


@pytest.mark.parametrize("typed, wanted", [
    ("Les Sisters 10", "1"),  # the list leaves the article out
    ("Mélusine - T23 - Fées contre sorciers (Clarke, Gilson) [2015] [Digital-1920]", "3"),  # a file name, as the web page fills the box
    ("melusine tome 02", "4"), ("melusine t2", "4"), ("melusine23", "3"),
    ("melusnie 23", "3"), ("mellusine 23", "3"), ("mlusine 23", "3"), ("barbraian 67", "8"),  # one typo of each kind
    ("sorceirs contre fees", "3"),  # any order
    ("Thor Vol2 - T05 - La colere", "5"),  # Vol2 is the series, T05 the volume
    ("L'original", "9"),  # the very words side by side, and `l` is not the start of `League`
    ("great pacific 5", "11"),  # 05 in the list
    ("melusine fees sorciers xyzzyx", "3"),  # a word no name has
])
def test_the_album_meant_comes_first(albums, typed, wanted):
    assert ids(albums, typed)[0] == wanted


def test_vol2_is_a_volume_or_a_word_of_the_series(albums):
    assert set(ids(albums, "thor vol2")[:2]) == {"6", "7"}  # `Thor Vol2 Tome 2` and `Thor Tome 2`; volume 5 of `Thor Vol2` after them


def test_a_number_is_only_itself(albums):
    assert ids(albums, "sisters 1") == ["2"]  # not tome 10
    assert "8" not in ids(albums, "conan 7")[1:] and ids(albums, "conan 67") == ["8"]


def test_a_volume_the_list_lacks_still_shows_the_series_below_a_right_one(albums):
    right, wrong = albums.search("melusine 23")[0][0], albums.search("melusine 99")[0]
    assert {c.source_id for c, _ in wrong} == {"3", "4"} and all(score < right[1] - 10 for _, score in wrong)


def test_unrelated_names_do_not_fill_the_list(albums):
    """It used to add names that hold the letters somewhere, in order, until the list had 20."""
    assert albums.search("melusine 23") == ([(CATALOGUE[2], pytest.approx(albums.search("melusine 23")[0][0][1]))], 1)
    assert ids(albums, "qwertyuiop") == []


def test_a_word_finds_the_words_that_hold_it_and_the_word_itself_comes_first(albums):
    assert ids(albums, "spider") == ["12"] and set(ids(albums, "man")) == {"8", "12"} and ids(albums, "man")[0] == "8"


def test_glued_words_are_still_found_by_their_letters(albums):
    assert ids(albums, "conanthebarbarian")[0] == "8"


def test_what_each_likeness_is_worth():
    index = WordIndex(["dark darkness undark", "de demain", "l league", "nuance"])
    assert index.like("dark") == {"dark": 1.0, "darkness": word_index.STARTS, "undark": word_index.INSIDE}
    assert index.like("de") == {"de": 1.0, "demain": word_index.STARTS}  # may be still being typed
    assert index.like("l", last=False) == {"l": 1.0}  # it is not: a word follows
    assert index.typos_of("draknses") == {"darkness": word_index.TWO_TYPOS} and index.typos_of("nuace") == {"nuance": word_index.ONE_TYPO}
    assert index.typos_of("drk") == {} and index.typos_of("1978") == {}  # too short to guess; a number has no typo


def test_the_look_alikes_kept_do_not_grow_for_ever(monkeypatch):
    monkeypatch.setattr(word_index, "TYPOS_KEPT", 3)
    index = WordIndex(["melusine"])
    for word in ("melusina", "melusinb", "melusinc", "melusind", "melusinf"):
        assert index.typos_of(word) == {"melusine": word_index.ONE_TYPO}
    assert len(index._typos) <= 3


@pytest.mark.parametrize("typed, words, volume, spelling", [
    ("Agent 23 v02", ["agent", "23", "2"], 2, "v02"),
    ("Thor v2 - T05", ["thor", "v2", "5"], 5, "t05"),
    ("Thor v2 - Vol05", ["thor", "v2", "5"], 5, "vol05"),
    ("Series 05 (v2)", ["series", "5"], 5, None),
    ("Series v2015", ["series", "v2015"], None, None),
    ("Thor Vol2 - T05", ["thor", "vol2", "5"], 5, "t05"), ("thor vol2", ["thor", "2"], 2, "vol2"), ("Nains Tome 3", ["nains", "3"], 3, None),
    ("yoko tsuno 2", ["yoko", "tsuno", "2"], 2, None), ("1984", ["1984"], None, None), ("300", ["300"], None, None),
    ("Blake_et_Mortimer (Jacobs) [1950]", ["blake", "et", "mortimer"], None, None)])
def test_what_is_read_of_a_text(typed, words, volume, spelling):
    assert read_text(typed) == (words, volume, spelling)


def test_a_letter_that_thousands_of_names_have_lists_the_short_names_that_start_with_it(monkeypatch):
    monkeypatch.setattr(word_index, "TOO_MANY", 3)
    names = ["the long name of a series", "banana split", "bat", "a bat", "batman returns"]
    found, total = WordIndex(names).search("ba", [None] * 5, 2)
    assert [n for n, _ in found] == [2, 1] and total == 4


def test_a_big_pool_is_cut_down_without_losing_a_name(monkeypatch):
    names = [f"alpha beta {n}" for n in range(1, 40)] + [f"alpha gamma {n}" for n in range(1, 40)] + [f"beta {n}" for n in range(1, 60)]
    volumes = [int(name.split()[-1]) for name in names]
    whole = WordIndex(names).search("alpha beta 7", volumes, 20), WordIndex(names).search("alpha beta", volumes, 100)
    monkeypatch.setattr(word_index, "NARROW", 0)
    assert (WordIndex(names).search("alpha beta 7", volumes, 20), WordIndex(names).search("alpha beta", volumes, 100)) == whole
    assert whole[0][0][0][0] == 6 and whole[1][1] == 39


def found(names, text, volumes=None, limit=20):
    """The numbers of the names found, best first."""
    return [n for n, _ in WordIndex(names).search(text, volumes or [None] * len(names), limit)[0]]


def test_a_text_of_three_words_may_have_one_too_many_a_shorter_one_not():
    names = ["melusine fees sorciers", "thor marteau", "melusine bal"]
    assert found(names, "melusine fees thor")[0] == 0  # `thor` is another album's word
    assert found(names, "melusine thor") == []  # half of it is wrong: no album was meant
    assert found(names + ["zorro masque noir"], "melusine fees thor marteau zorro") == []  # more than one too many


def test_a_word_too_many_does_not_hide_a_name_when_the_list_is_big(monkeypatch):
    monkeypatch.setattr(word_index, "NARROW", 0)
    names = ["alpha omega", "beta one", "beta two", "alpha", "alpha three", "alpha four"]
    assert found(names, "alpha beta omega")[0] == 0  # it lacks `beta`: the pool is not cut by it


def test_two_rare_words_do_not_make_up_for_two_missing_ones():
    assert found(["zorro masque"] + ["alpha beta"] * 8, "zorro masque alpha beta") == []


def test_long_words_forgive_two_letters_and_shorter_ones_one():
    index = WordIndex(["barbarian", "spirou"])
    assert index.typos_of("barbrain") == {"barbarian": word_index.TWO_TYPOS} and index.typos_of("spixxu") == {}
    assert index.typos_of("spiru") == {"spirou": word_index.ONE_TYPO} and WordIndex(["thor"]).typos_of("thar") == {"thor": word_index.ONE_TYPO}


def test_numbers_in_names():
    assert word_index.words_of("great 05 100 007 2005 0100") == ["great", "5", "100", "7", "2005", "0100"]  # only a small number loses its zeros
    assert read_text("naruto 100")[1] == 100 and read_text("batman 2005")[1] is None and read_text("batman 3 2005")[1] == 3


def test_a_number_glued_to_a_word_is_the_volume_unless_the_list_has_that_word():
    names = ["naruto 12", "naruto 1", "rec67 imperia"]
    assert found(names, "naruto12", [12, 1, None]) == [0] and found(names, "naruto012", [12, 1, None]) == [0]
    assert found([*names, "naruto12 special"], "naruto12", [12, 1, None, None]) == [3]
    assert found(names, "rec67") == [2]


def test_what_puts_a_name_before_another():
    assert found(["alpha 2", "alpha 1 part 2"], "alpha 2", [2, 1]) == [0, 1]  # its volume, not a number of its title
    assert found(["x beta y alpha", "x alpha beta y"], "alpha beta") == [1, 0]  # side by side
    assert found(["omega alpha", "alpha omega"], "alpha") == [1, 0]  # starts with it
    assert found(["alpha one two three", "alpha one"], "alpha") == [1, 0]  # little else in it
    assert found(["alphabet", "alpha"], "alpha") == [1, 0]  # the word itself
    names = ["rare common"] + ["common"] * 30 + ["rare"]
    assert found(names, "rarre common") == [0]


def test_the_volume_moves_the_score_by_a_known_amount():
    def score(volume):
        return WordIndex(["z alpha", "beta 5"]).search("alpha 5", [volume, None], 5)[0][0][1]

    assert score(5) - score(None) == pytest.approx(8) and score(None) - score(4) == pytest.approx(12)


def test_only_as_many_as_asked_are_listed_and_all_are_counted():
    listed, total = WordIndex([f"alpha {word}" for word in "one two three four five".split()]).search("alpha", [None] * 5, 2)
    assert len(listed) == 2 and total == 5


def test_the_index_is_made_again_when_the_list_is_replaced(albums):
    assert ids(albums, "zorro") == []
    albums.catalogue = [album(50, "Zorro-Tome-1", 1)]
    albums.folded = album_search.folded_names(albums.catalogue)
    assert ids(albums, "zorro 1") == ["50"]


def test_an_empty_text_lists_nothing(albums):
    assert albums.search("  ") == ([], len(CATALOGUE)) and albums.search("- . (") [0] == []


def test_a_name_that_opens_with_v2_keeps_it_as_a_word():
    from bdnex.importer.matching import query_from_filename

    for name in ("V2 T05.cbz", "V2 Vol05.cbz"):
        assert read_text(query_from_filename(name)) == (["v2", "5"], 5, None)
    assert read_text(query_from_filename("V2 Vol05 - Chapitre 7.cbz"))[1] == 5
    assert read_text(query_from_filename("Thor v2 T05.cbz"))[1] == 5 and read_text("v02")[1] == 2
