"""The ranker (``importer/ranker.py``) is careful like the language model: it can put another candidate first and make the first choice doubtful,
never raise a score or clear a doubt. Without the model, the weights or a second candidate it does nothing."""
import json
import math
import types
from dataclasses import replace

import pytest

from bdnex.importer import matching, ranker, textmodel
from bdnex.importer.matching import Match
from bdnex.importer.source import Candidate


def match(sid, name, score, volume=1, **more):
    return Match(Candidate(sid, f"https://x/{sid}", name, volume), score, score, **more)


class FakeModel:
    """Similarity = the share of the album's name words that the file name has."""

    def similarities(self, query, names):
        words = set(query.lower().split())
        return [len(words & set(n.split())) / max(1, len(set(n.split()))) for n in names]


def weights(**by_feature):
    """Weights that look at the named features only (already 'standardised': mean 0, scale 1)."""
    names = list(by_feature)
    return {"features": names, "mean": [0.0] * len(names), "scale": [1.0] * len(names), "coef": [by_feature[n] for n in names], "intercept": 0.0}


def source(**more):
    """A source with the ranker on and asking at 95% (the setting's default is 0: it only orders)."""
    return types.SimpleNamespace(**{"text_model_folder": "/model", "ranker": True, "ranker_confidence": 0.95, **more})


@pytest.fixture(autouse=True)
def fresh(monkeypatch, tmp_path):
    monkeypatch.setattr(textmodel, "load", lambda folder: FakeModel())
    monkeypatch.setattr(ranker, "_weights", {})
    monkeypatch.setattr(ranker, "WEIGHTS_PATH", tmp_path / "ranker.json")


def use(monkeypatch, tmp_path, data):
    (tmp_path / "ranker.json").write_text(json.dumps(data))
    monkeypatch.setattr(ranker, "_weights", {})


SHIPPED = ranker.WEIGHTS_PATH  # (before the fixture points it elsewhere)
PATH = "/x/Bob Morane - T71 - Oeil Iguanodon.pdf"
CANDIDATES = [match("1", "coria bob morane 71", 84), match("2", "bob morane 71 oeil iguanodon", 80)]


# ----------------------------------------------------------------- the arithmetic
def test_a_chance_is_the_logistic_function_of_the_weighted_features():
    rows = [{"a": 0.0, "b": 2.0}, {"a": 10.0, "b": 2.0}]
    w = {"features": ["a", "b"], "mean": [0.0, 1.0], "scale": [1.0, 2.0], "coef": [0.5, 2.0], "intercept": -1.0}
    low, high = ranker.chances(rows, w)
    assert low == pytest.approx(1 / (1 + math.exp(-(-1.0 + 2.0 * (2 - 1) / 2))))  # -1 + 1 = 0 -> one half
    assert low == pytest.approx(0.5) and high == pytest.approx(1 / (1 + math.exp(-5.0)))


def test_a_huge_weighted_sum_does_not_overflow():
    assert ranker.chances([{"a": 1e9}], weights(a=1.0)) == [pytest.approx(1.0)]
    assert ranker.chances([{"a": -1e9}], weights(a=1.0)) == [pytest.approx(0.0, abs=1e-12)]


def test_the_shipped_weights_load_and_every_feature_they_name_is_computed(monkeypatch):
    monkeypatch.setattr(ranker, "WEIGHTS_PATH", SHIPPED)
    shipped = ranker.load()
    assert shipped and len(shipped["features"]) == len(shipped["coef"]) == len(shipped["mean"]) == len(shipped["scale"])
    rows = ranker._numbers(PATH, CANDIDATES, [0.9, 0.5])
    assert set(shipped["features"]) <= set(rows[0])
    assert all(0.0 <= p <= 1.0 for p in ranker.chances(rows, shipped))


def test_missing_or_broken_weights_mean_no_ranker(monkeypatch, tmp_path):
    assert ranker.load() is None  # no file
    (tmp_path / "ranker.json").write_text("{not json")
    ranker._weights.clear()
    assert ranker.load() is None
    use(monkeypatch, tmp_path, {"features": ["a"], "mean": [0], "scale": [1], "coef": [1, 2], "intercept": 0})  # lists of different lengths
    assert ranker.load() is None


def test_the_numbers_say_how_the_candidate_and_the_name_agree():
    rows = ranker._numbers("/x/Bob Morane - T71 - Oeil Iguanodon.pdf",
                           [match("1", "bob morane 71 oeil iguanodon", 90, volume=71), match("2", "bob morane 5", 80, volume=5), match("3", "bob morane", 70, volume=None)],
                           [0.9, 0.5, 0.7])
    first, second, third = rows
    assert (first["volsame"], second["volmiss"], third["cnovol"]) == (True, True, True)
    assert first["rank"] == 0 and second["rank"] == 1 and first["behind"] == 0 and second["behind"] == 10
    assert first["cover_q"] == 1.0 and second["cover_q"] < 1.0  # every word of the name is in the first address
    assert first["v1_behind"] == 0 and second["v1_behind"] == pytest.approx(0.4)
    assert first["cwords"] == 5 and first["qwords"] == 5


# ------------------------------------------------------------------- the reordering
def test_it_puts_first_the_candidate_with_the_best_chance_and_raises_no_score(monkeypatch, tmp_path):
    use(monkeypatch, tmp_path, weights(v1=8.0))
    out = ranker.reorder(list(CANDIDATES), list(CANDIDATES), PATH, source())
    assert [m.candidate.source_id for m in out] == ["2", "1"]  # the album that reads like the name
    assert out[0].chance > out[1].chance > 0
    assert {m.candidate.source_id: m.score for m in out} == {"1": 84, "2": 80}  # nobody gained a point


@pytest.mark.parametrize("what", ["off", "one candidate", "no model folder", "no weights", "model not loaded", "model fails"])
def test_it_does_nothing_without_what_it_needs(monkeypatch, tmp_path, what):
    use(monkeypatch, tmp_path, weights(v1=8.0))
    src, matches = source(), list(CANDIDATES)
    if what == "off":
        src = source(ranker=False)
    elif what == "one candidate":
        matches = matches[:1]
    elif what == "no model folder":
        src = source(text_model_folder="")
    elif what == "no weights":
        monkeypatch.setattr(ranker, "_weights", {str(ranker.WEIGHTS_PATH): None})
    elif what == "model not loaded":
        monkeypatch.setattr(textmodel, "load", lambda folder: None)
    else:
        class Broken:
            def similarities(self, *a):
                raise RuntimeError("no")

        monkeypatch.setattr(textmodel, "load", lambda folder: Broken())
    assert ranker.reorder(matches, list(matches), PATH, src) is matches


# --------------------------------------------------------------------- the doubt
def chance(*values):
    return [replace(match(str(i), f"a{i}", 90), chance=v) for i, v in enumerate(values)]


def test_a_first_choice_with_too_little_chance_is_asked_about():
    assert "not sure enough" in ranker.doubt(chance(0.9, 0.01), source())
    assert ranker.doubt(chance(0.96, 0.01), source()) == ""


def test_a_close_second_is_asked_about_even_when_the_first_is_sure():
    assert "another album" in ranker.doubt(chance(0.97, 0.7), source())
    assert ranker.doubt(chance(0.97, 0.3), source()) == ""


@pytest.mark.parametrize("src, matches", [(source(ranker_confidence=0), chance(0.1, 0.1)), (source(), chance(0.0, 0.0)), (source(), [])])
def test_no_doubt_when_it_is_off_or_was_not_asked(src, matches):
    assert ranker.doubt(matches, src) == ""


def test_the_matcher_keeps_a_reason_it_already_had_and_adds_this_one_only_when_there_was_none():
    matches = chance(0.5, 0.01)
    out = matching._doubts(source(min_margin=10), "/x/a.cbz", [replace(matches[0], score=95), replace(matches[1], score=40)], None, None)
    assert "ranker" in out[0].doubt and out[0].chance == 0.5
    already = matching._doubts(source(min_margin=10), "/x/a.cbz", [replace(matches[0], score=95), replace(matches[1], score=94)], None, None)
    assert "point(s) behind" in already[0].doubt  # the margin said it first
    sure = chance(0.99, 0.01)
    assert matching._doubts(source(min_margin=10), "/x/a.cbz", [replace(sure[0], score=95), replace(sure[1], score=40)], None, None)[0].doubt == ""


# ------------------------------------------------ the numbers are the ones the weights were fitted on
def numbers(path, *specs):
    """specs: (name, volume, score, parts, ceiling, url)."""
    ms = [Match(Candidate(str(i), url or f"https://x/{i}", name, volume), score, score if base is None else base, parts=parts, ceiling=ceiling)
          for i, (name, volume, score, base, parts, ceiling, url) in enumerate(specs)]
    return ranker._numbers(path, ms, [0.9, 0.5, 0.7, 0.1][:len(ms)])


def spec(name, volume, score, base=None, parts=(), ceiling=100.0, url=None):
    return name, volume, score, base, parts, ceiling, url


def test_every_number_has_the_value_it_was_fitted_on():
    a, b, c = numbers("/x/Bob Morane - T71 - Oeil Iguanodon.pdf",
                      spec("bob morane 71 oeil iguanodon", 71, 90, base=85, parts=("the address ends with the file's whole title: at least 88",)),
                      spec("bob morane 5", 5, 80, parts=("found by series and volume only: at most 89", "x"), ceiling=89.0),
                      spec("bob morane", None, 70))
    assert a == {"score": 90, "base": 85, "ceiling": 100.0, "rank": 0, "behind": 0, "nparts": 1, "tail": True, "seriesonly": False, "cwords": 5, "qwords": 5,
                 "lendiff": 0, "lenratio": 1.0, "cover_c": 1.0, "cover_q": 1.0, "extra_c": 0, "extra_q": 0, "jacc": 1.0, "ratio": 100.0, "set": 100.0, "sort": 100.0,
                 "partial": 100.0, "fvol": 71, "cvol": 71, "volsame": True, "volmiss": False, "cnovol": False, "fnovol": False, "integral": False, "hs": False,
                 "foreign": False, "v1": 0.9, "v1_behind": 0.0}
    assert {k: b[k] for k in ("score", "base", "ceiling", "rank", "behind", "nparts", "tail", "seriesonly", "cwords", "qwords", "lendiff", "extra_c", "extra_q",
                              "fvol", "cvol", "volsame", "volmiss", "cnovol", "fnovol")} == \
        {"score": 80, "base": 80, "ceiling": 89.0, "rank": 1, "behind": 10, "nparts": 2, "tail": False, "seriesonly": True, "cwords": 3, "qwords": 5, "lendiff": -2,
         "extra_c": 1, "extra_q": 3, "fvol": 71, "cvol": 5, "volsame": False, "volmiss": True, "cnovol": False, "fnovol": False}
    assert (b["lenratio"], b["cover_c"], b["cover_q"], b["jacc"], b["v1_behind"]) == pytest.approx((0.6, 2 / 3, 0.4, 1 / 3, 0.4))
    assert (b["ratio"], b["set"], b["sort"], b["partial"]) == pytest.approx((55.0, 90.909, 55.0, 95.652), abs=0.01)
    assert (c["cvol"], c["cnovol"], c["volmiss"], c["volsame"], c["rank"], c["behind"], c["lendiff"], c["v1_behind"]) == (-1, True, False, False, 2, 20, -3, pytest.approx(0.2))


def test_a_file_without_a_volume_is_told_apart_from_one_with_volume_zero():
    none, = numbers("/x/Alpha.cbz", spec("alpha omega", None, 84))
    assert (none["fvol"], none["fnovol"], none["cnovol"], none["volsame"], none["volmiss"]) == (-1, True, True, False, False)
    zero, = numbers("/x/Alpha - T0.cbz", spec("alpha 0", 0, 84))
    assert (zero["fvol"], zero["cvol"], zero["fnovol"], zero["cnovol"], zero["volsame"]) == (0, 0, False, False, True)


def test_an_integral_a_hors_serie_and_a_foreign_edition_are_flagged_from_the_address():
    plain, integral, special, foreign = numbers(
        "/x/Aslak - T6.cbz", spec("aslak 6", 6, 90, url="https://x/BD-Aslak-Tome-6-1.html"), spec("aslak integrale", None, 80, url="https://x/BD-Aslak-INT01-2.html"),
        spec("aslak hs", None, 70, url="https://x/BD-Aslak-HS2-3.html"), spec("aslak anglais", 6, 60, url="https://x/BD-Aslak-en-anglais-Tome-6-4.html"))
    assert [(r["integral"], r["hs"], r["foreign"]) for r in (plain, integral, special, foreign)] == \
        [(False, False, False), (True, False, False), (False, True, False), (False, False, True)]


# ---------------------------------------------------------------------- the edges
def test_two_candidates_are_enough_and_a_source_that_says_nothing_is_left_alone(monkeypatch, tmp_path):
    use(monkeypatch, tmp_path, weights(v1=8.0))
    assert ranker.reorder(list(CANDIDATES), list(CANDIDATES), PATH, source())[0].candidate.source_id == "2"
    bare = types.SimpleNamespace(text_model_folder="/model")  # no `ranker` setting at all: off
    matches = list(CANDIDATES)
    assert ranker.reorder(matches, list(matches), PATH, bare) is matches
    assert ranker.doubt(chance(0.1, 0.1), types.SimpleNamespace()) == ""  # no `ranker_confidence`: it never asks


def test_a_chance_exactly_at_the_limits_is_not_doubted():
    assert ranker.doubt(chance(0.95, 0.0), source()) == ""  # (not below the confidence)
    assert ranker.doubt(chance(0.75, 0.25), source(ranker_confidence=0.7)) == ""  # (exactly the gap asked for)
    assert ranker.doubt(chance(0.75, 0.26), source(ranker_confidence=0.7)) != ""
    assert ranker.doubt(chance(0.96, 0.0), source(ranker_confidence=0.97)) != ""


def test_the_second_choice_is_another_album_not_the_same_one_again():
    twin = chance(0.96, 0.9)
    twin[1] = replace(twin[1], candidate=twin[0].candidate)  # the same album listed twice
    assert ranker.doubt(twin, source()) == ""


def test_volume_zero_counts_as_a_volume_and_an_empty_name_divides_by_nothing():
    file_zero, = numbers("/x/Alpha - T0.cbz", spec("alpha 5", 5, 84))
    other_zero, = numbers("/x/Alpha - T5.cbz", spec("alpha 0", 0, 84))
    assert file_zero["volmiss"] and other_zero["volmiss"] and not file_zero["cnovol"] and not other_zero["cnovol"]
    empty, = numbers("/x/Alpha.cbz", spec("", 1, 50))
    assert (empty["cover_c"], empty["jacc"], empty["cwords"], empty["extra_c"], empty["extra_q"]) == (0.0, 0.0, 0, 0, 1)
