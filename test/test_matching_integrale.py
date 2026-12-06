"""A file that says "intégrale" is matched to the collected edition, not to a single tome that has the same words."""

from bdnex.importer import matching
from bdnex.importer.source import Candidate

BASE = "https://www.bedetheque.com/"
TOME5 = Candidate("5", BASE + "BD-Universal-War-One-Tome-5-Le-dernier-5.html", "universal war one 5 dernier", 5)
TOME1 = Candidate("1", BASE + "BD-Universal-War-One-Tome-1-La-guerre-1.html", "universal war one 1 guerre", 1)
INTEGRALE = Candidate("9", BASE + "BD-Universal-War-One-INT-9.html", "universal war one int", None)


class Source:
    name = "stub"
    use_embedded = False

    def candidates(self, text, limit=5):
        return [(TOME5, 90.0), (TOME1, 90.0), (INTEGRALE, 90.0)][:limit]


def first(path):
    return matching.find_matches(Source(), path)[0]


def test_the_word_is_read_in_the_whole_name_even_in_parentheses_and_brackets():
    for name in ("Universal War One (Intégrale) [HD]", "Rubrique-A-Brac(integrale)", "Rose (Alibert) [Intégrale, 2021]", "Les Intégrales"):
        assert matching.asks_for_integral(name), name
    for name in ("Nains - T01", "Intégralement vôtre", "Disintegrale"):
        assert not matching.asks_for_integral(name), name


def test_an_integrale_file_prefers_the_collected_edition_and_says_why():
    best = first("/x/Universal War One (Intégrale) [HD].cbz")
    assert best.candidate is INTEGRALE and any("intégrale and so is the album" in part for part in best.parts)
    tomes = [m for m in matching.find_matches(Source(), "/x/Universal War One (Intégrale) [HD].cbz") if m.candidate is not INTEGRALE]
    assert all(m.score < best.score for m in tomes) and any("the album is tome" in part for m in tomes for part in m.parts)


def test_a_file_with_a_volume_or_without_the_word_is_not_touched():
    with_volume = matching.find_matches(Source(), "/x/Universal War One (Intégrale) - T05.cbz")
    assert with_volume[0].candidate is TOME5  # the volume decides, as before
    plain = matching.find_matches(Source(), "/x/Universal War One.cbz")
    assert not any("intégrale" in part for m in plain for part in m.parts)


def test_without_a_collected_edition_among_the_candidates_nothing_is_taken_away():
    only_tomes = [(TOME5, 90.0), (TOME1, 88.0)]
    plain = matching.rerank("universal war one", only_tomes, [], None, integral=False)
    asked = matching.rerank("universal war one", only_tomes, [], None, integral=True)
    assert [(m.candidate, m.score) for m in plain] == [(m.candidate, m.score) for m in asked]  # a penalty would only lift unrelated albums


INT1 = Candidate("11", BASE + "BD-Universal-War-One-INT1-TT-11.html", "universal war one int1", None)
INT2 = Candidate("12", BASE + "BD-Universal-War-One-INT2-TT-12.html", "universal war one int2", None)


class SeveralEditions(Source):
    def candidates(self, text, limit=5):
        return [(TOME5, 90.0), (INT1, 90.0), (INT2, 90.0), (INTEGRALE, 90.0)][:limit]


def test_intégrale_2_is_the_second_collected_edition_and_a_plain_intégrale_the_whole_one():
    numbered = matching.find_matches(SeveralEditions(), "/x/Universal War One - Intégrale 2.cbz")
    assert numbered[0].candidate is INT2 and any("intégrale 2 asked for and found" in part for part in numbered[0].parts)
    plain = matching.find_matches(SeveralEditions(), "/x/Universal War One (Intégrale).cbz")
    by_id = {m.candidate.source_id: m.score for m in plain}
    assert plain[0].candidate is INTEGRALE and by_id["9"] > by_id["11"] == by_id["12"]  # the whole one first; "one of several" gets less
    assert matching.integral_number(INT2) == 2 and matching.integral_number(INTEGRALE) is None


# The site's own numbering: `INT3` (the third collected edition) and `HS2` (the second hors-série) have no volume, so a file
# "… INT3 …" used to hit the "file has a volume, album has none: at most 85" cap and lose to anything that ties or has a volume.
def blanche(slug, volume=None):
    return Candidate(slug, BASE + f"BD-Blanche-Epiphanie-{slug}.html", "blanche epiphanie", volume)


BE_INT1, BE_INT2, BE_INT3 = (blanche("INT1-Integrale-tome-1-1"), blanche("INT2-Integrale-tome-2-2"), blanche("INT3-Integrale-tome-3-3"))
BE_T1, BE_T3 = blanche("Tome-1-1", 1), blanche("Tome-3-3", 3)
DRUUNA_HS2 = Candidate("7", BASE + "BD-Druuna-HS2-X-7.html", "druuna x", None)
OTHER_HS2 = Candidate("8", BASE + "BD-Druuna-en-anglais-HS2-Druuna-X-8.html", "druuna x", None)


class NumberedSource:
    name = "stub"
    use_embedded = False

    def __init__(self, cands):
        self.cands = cands

    def candidates(self, text, limit=5):
        return [(c, 88.0) for c in self.cands][:limit]


def test_intn_in_the_file_is_the_nth_collected_edition_not_a_tome():
    for name in ("Blanche Épiphanie - INT3@BD_fr", "Blanche_Epiphanie_Intégrale_NB_03_La_croisière"):
        best = matching.find_matches(NumberedSource([BE_T1, BE_T3, BE_INT1, BE_INT2, BE_INT3]), f"/x/{name}.cbz")[0]
        assert best.candidate is BE_INT3 and any("intégrale 3 asked for and found" in p for p in best.parts), name
    assert matching.find_matches(NumberedSource([BE_T1, BE_INT1, BE_INT2, BE_INT3]), "/x/Blanche_Epiphanie_Intégrale_NB_01_x.cbz")[0].candidate is BE_INT1


def test_underscores_do_not_hide_the_word_integrale():
    assert matching.asks_for_integral("Blanche_Epiphanie_Intégrale_NB_02_La_croisière")
    assert not matching.asks_for_integral("Disintegrale_2") and not matching.asks_for_integral("Pint3")


def test_hsn_in_the_file_is_found_by_the_address_and_is_no_longer_capped():
    matches = matching.find_matches(NumberedSource([OTHER_HS2, DRUUNA_HS2]), "/x/Druuna - HS2 - X - (Serpieri).cbz")
    assert all(any("hors-série 2 asked for and found" in p for p in m.parts) for m in matches)
    assert matches[0].score > 85  # the cap of an album with no volume does not apply
    other = matching.find_matches(NumberedSource([DRUUNA_HS2]), "/x/Druuna - HS3 - X.cbz")[0]
    assert not any("asked for and found" in p for p in other.parts) and other.score <= 85  # another number: still capped


# A foreign edition has its own address (`-en-anglais-`): a French file that does not say English is not that album.
KENYA_FR = Candidate("1", BASE + "BD-Kenya-Saison-1-Tome-1-Apparitions-1.html", "kenya saison 1 apparitions", 1)
KENYA_EN = Candidate("2", BASE + "BD-Kenya-en-anglais-Tome-1-Apparitions-2.html", "kenya apparitions", 1)


def test_a_foreign_edition_is_not_applied_for_a_file_that_does_not_say_its_language():
    best = matching.find_matches(NumberedSource([KENYA_EN]), "/x/Kenya (Cycle 1) - T01 - Apparitions.cbr")[0]
    assert best.score <= 85 and any("the anglais edition and the file does not say so" in p for p in best.parts)
    both = matching.find_matches(NumberedSource([KENYA_EN, KENYA_FR]), "/x/Kenya (Cycle 1) - T01 - Apparitions.cbr")
    assert both[0].candidate is KENYA_FR


def test_a_file_that_says_its_language_keeps_the_foreign_edition():
    for name in ("Kenya - T01 - Apparitions [ENG]", "Kenya (English) T01 Apparitions", "Kenya T01 Apparitions en anglais"):
        best = matching.find_matches(NumberedSource([KENYA_EN]), f"/x/{name}.cbz")[0]
        assert not any("does not say so" in p for p in best.parts), name
    assert matching.languages_named("Nevada 02 [GER] Route 99") == {"allemand"} and not matching.languages_named("Nevada 02 Route 99")
