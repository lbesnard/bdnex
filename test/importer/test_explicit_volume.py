"""A name that SAYS its volume (`Tome 01`, `T01`, `Vol. 3`) is read as that volume, whatever bare number comes before it."""

import pytest

from bdnex.importer.folders import title_and_volume
from bdnex.importer.matching import explicit_volume, query_from_filename, series_queries, volumes_for, volumes_in


@pytest.mark.parametrize("name, volume", [
    ("Apocalypse Mania - CYCLE 2 - Tome 01 - Les lois du hasard.pdf", 1),  # `CYCLE 2` is the title's, not the volume
    ("Les Tuniques Bleues - Saison 3 - T07 - Titre.cbz", 7),
    ("Tome 2 - Les 3 mousquetaires.cbz", 2),  # the 3 is in the title
    ("Série - Vol. 4 - Épisode 9.cbz", 4),
    ("Nains - T01 - Redwin de la forge.cbz", 1),
    ("14-18 - T02.cbz", 2),
    ("Astérix Tome 12.cbz", 12),
    ("Eternals vol4 2008 - T01 - The eyes of the fulcrum.cbz", 1),  # `vol4` is the series' fourth run: T01 is the volume
    ("Capitan America Vol 3 Tome 43 - El regreso.cbz", 43),
    ("Thor T05 (Vol2).cbz", 5),
    ("Thor Vol2 - T05.cbz", 5),
    ("Agent 23 v02.cbz", 2),
    ("Agent 23 V2.cbz", 2),
    ("Agent 23 v101.cbz", 101),
    ("Thor v2 T05.cbz", 5),
    ("Cyborg 009 v02HD.cbz", 2),  # a scan's quality tag
    ("Series v02 - Subtitle - Tome 2-2.cbz", 2),
    ("Series T03 v2.cbz", 3),
    ("Series v2 Vol05.cbz", 5),
    ("Series v2 v3.cbz", 2),
    ("Series v2 - Tome 3-2.cbz", 3),
    ("Series v2 2015.cbz", 2),
    ("Thor Vol. 2 - Vol. 7.cbz", 2),  # two alike: the first, as before
])
def test_the_number_the_name_says_is_the_volume(name, volume):
    path = "/comics/" + name
    assert explicit_volume(path) == volume and volumes_for(path)[0] == volume  # (`Agent 23 v02` can also be volume 23: test_two_readings)
    assert title_and_volume(path)[1] == volume


def test_the_bare_number_stays_a_word_of_the_title_not_the_volume():
    words, volume = title_and_volume("/x/Apocalypse Mania - CYCLE 2 - Tome 01 - Les lois du hasard.pdf")
    assert volume == 1 and "cycle" in words and "apocalypse" in words and "hasard" in words


@pytest.mark.parametrize("name, volume", [("100 Bullets - 01.cbz", 1), ("Death_Note_-_003lq.cbz", 3), ("Chapter 5 - X.cbz", 5)])
def test_a_name_that_does_not_say_it_is_read_as_before(name, volume):
    assert explicit_volume("/x/" + name) is None  # no marker: the old reading of the bare numbers is unchanged
    assert title_and_volume("/x/" + name)[1] == volume


def test_a_name_without_a_number_has_no_volume():
    assert explicit_volume("/x/Batman - Killing Joke.cbz") is None and volumes_for("/x/Batman - Killing Joke.cbz") == []


@pytest.mark.parametrize("name, volumes", [
    ("13m28.cbz", []), ("24h01.cbz", []), ("13M28.cbz", []),  # a time: the title, no volume glued to it
    ("13m28 - T02.cbz", [2]), ("13m28 - 2.cbz", [2]),
    ("SOA3.cbz", [3]), ("100Bullets5.cbz", [5]), ("Blam3.cbz", [3]), ("7Nains12.cbz", [12]),  # glued to a title: still read
])
def test_a_time_is_not_a_volume_glued_to_the_title(name, volumes):
    assert volumes_for("/x/" + name) == volumes


@pytest.mark.parametrize("name, query, explicit, volumes", [
    ("Agent 23 v02.cbz", "Agent 23 2", 2, [2, 23]),
    ("Series 05 (v2).cbz", "Series 05", None, [5]),
    ("Series 05 [v2].cbz", "Series 05", None, [5]),
    ("Series (v2).cbz", "Series", None, []),
    ("Series v2015.cbz", "Series v2015", None, []),
    ("Series av02.cbz", "Series av02", None, [2]),  # the old glued-number fallback
    ("Series v02beta.cbz", "Series v02beta", None, []),
    ("Series V 2.cbz", "Series V 2", None, [2]),
])
def test_v_marker_and_scan_version_groups(name, query, explicit, volumes):
    assert query_from_filename(name) == query
    assert explicit_volume(name) == explicit
    assert volumes_for(name) == volumes


def test_v_marker_is_used_in_series_query_and_raw_volume_query():
    assert "Agent 23 2" in series_queries("/comics/Agent 23/Agent 23 v02.cbz")
    assert volumes_in("Agent 23 v02") == [2]
    assert volumes_in("Series v2 T05") == [5]
    assert volumes_in("Series v2 Vol05") == [5]
    assert volumes_in("Series v2 v3") == [2]
    assert volumes_in("Series 05 (v2)") == [5]


def test_numbered_series_with_v_marker_has_one_strong_choice():
    from bdnex.importer.bedetheque import Bedetheque
    from bdnex.importer.matching import find_matches
    from bdnex.importer.source import Candidate
    from bdnex.library import Library

    with Library(":memory:") as library:
        source = Bedetheque(library)
        source._index = [
            Candidate(str(n), f"https://www.bedetheque.com/BD-Agent-23-Tome-{n}-{n}.html", f"agent 23 {n}", n)
            for n in (2, 12)
        ]
        first, second = find_matches(source, "/comics/Agent 23 v02.cbz")[:2]
        assert first.candidate.volume == 2 and first.score >= 90 and not first.doubt
        assert second.score < 90


@pytest.mark.parametrize("marker", ["v04", "T04"])
def test_a_number_in_the_series_name_breaks_a_tie_between_equal_volumes(marker):
    from bdnex.importer.bedetheque import Bedetheque
    from bdnex.importer.matching import find_matches
    from bdnex.importer.source import Candidate
    from bdnex.library import Library

    with Library(":memory:") as library:
        source = Bedetheque(library)
        source._index = [
            Candidate("2", "https://www.bedetheque.com/BD-Signal-Tome-4-2.html", "signal 4", 4),
            Candidate("1", "https://www.bedetheque.com/BD-100-Signal-Tome-4-1.html", "100 signal 4", 4),
        ]
        first, second = find_matches(source, f"/comics/100% Signal {marker}.cbz")
        assert first.candidate.source_id == "1"
        assert first.score == second.score == 100 and first.doubt


@pytest.mark.parametrize("title", ["Red", "Red 2015"])
def test_only_small_title_numbers_change_the_order_of_equal_scores(title):
    from bdnex.importer.matching import find_matches
    from bdnex.importer.source import Candidate

    first = Candidate("1", "https://example.test/1", "other red 4", 4)
    second = Candidate("2", "https://example.test/2", f"{title.lower()} 4", 4)

    class Source:
        def candidates(self, text, limit=5):
            return [(first, 100), (second, 100)]

    match = find_matches(Source(), f"/comics/{title} v04.cbz")[0]
    assert match.candidate == first and match.doubt


@pytest.mark.parametrize("name, wanted, other", [("V2 T05", "v2", "2"), ("V2 Vol05", "v2", "2"), ("Les 100 Signal v04", "100 signal", "signal"), ("The 100 Signal T04", "100 signal", "signal")])
def test_the_title_as_it_is_written_wins_a_tie(name, wanted, other):
    from bdnex.importer.bedetheque import Bedetheque
    from bdnex.importer.matching import find_matches
    from bdnex.importer.source import Candidate
    from bdnex.library import Library

    volume = int(name[-1])
    with Library(":memory:") as library:
        source = Bedetheque(library)
        source._index = [Candidate(str(n), f"https://www.bedetheque.com/BD-X-Tome-{volume}-{n}.html", f"{title} {volume}", volume) for n, title in enumerate((other, wanted))]
        assert find_matches(source, f"/comics/{name}.cbz")[0].candidate.source_id == "1"
