"""The series that belong together (`conf/families.yaml`)."""

import collections

import pytest

from bdnex.organizer import families


@pytest.mark.parametrize("series, family", [
    ("Aldébaran", "Les mondes d'Aldébaran"), ("Antarès (Leo)", "Les mondes d'Aldébaran"), ("ANTARES (leo)", "Les mondes d'Aldébaran"),
    ("Thorgal", "Thorgal"), ("Thorgal (Les mondes de) - Louve", "Thorgal"), ("Thorgalian", ""),  # a beginning is whole words
    ("Affaires d’État - Jihad", "Affaires d'État"), ("Mœbius œuvres", "Moebius œuvres"),
    ("Merlin - Le Prophète", "Merlin (Istin)"), ("Merlin (Sfar/Munuera)", ""), ("Antarès", ""),  # another author's book of the same name
    ("Secrets - Samsara", "Secrets"), ("Secrets bancaires USA", "Secrets bancaires"), ("Secrets", ""),
    ("I.R.$. - All Watcher", "I.R.$."), ("B.P.R.D. : Origines", "B.P.R.D."), ("Uchronie(s) - New York", "Uchronie(s)"),
    ("Le siècle des ombres", "L'Univers des Stryges"), ("La loi des 12 tables", "L'Univers des Stryges"),
    ("Le donjon de Naheulbeuk", "Naheulbeuk"), ("Donjon Zénith", "Donjon"), ("Orbital", ""), ("", ""), (None, ""),
])
def test_the_family_of_a_series(series, family):
    assert families.of(series) == family


def test_a_name_in_full_wins_and_so_does_the_longest_beginning(monkeypatch):
    monkeypatch.setattr(families, "known", lambda: {"Short": ["Alix*"], "Long": ["Alix Senator*"], "Exact": ["Alix Senator Hors Série"]})
    families._index.cache_clear(), families.of.cache_clear()
    try:
        assert [families.of(n) for n in ("Alix", "Alix Senator (2)", "Alix Senator Hors Série")] == ["Short", "Long", "Exact"]
    finally:
        monkeypatch.undo()
        families._index.cache_clear(), families.of.cache_clear()


def test_the_list_that_comes_with_bdnex_is_sound():
    """What an addition can get wrong: a name YAML reads as something else, one series in two families, a star that takes another family's series."""
    known, seen = families.known(), collections.Counter()
    for family, series in known.items():
        assert isinstance(family, str) and isinstance(series, list) and series and all(isinstance(name, str) and name.strip("* ") for name in series), family
        seen.update({families._plain(name) for name in series})
        for name in series:
            assert "*" not in name[:-1], name
            assert families.of(name.rstrip("*").strip(" -") if name.endswith("*") and name != "Secrets - *" else name.replace("*", "x")) == family, name
    assert [name for name, times in seen.items() if times > 1] == []
