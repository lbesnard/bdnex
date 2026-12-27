"""`tools/eval_reviewer.py`: the test of who could do the review (the cover rules, then a model). The model is a fake: nothing is sent, nothing is paid."""
import hashlib
import importlib.util
import json
import os
import re
import types
import zipfile

import pytest

pytest.importorskip("cv2")

from bdnex.importer import ai
from bdnex.importer.bedetheque import parser
from bdnex.importer.bedetheque.bedetheque import Bedetheque
from bdnex.importer.source import Candidate
from bdnex.library import Library
from helpers import FakeWeb

from importer.test_covers import art, jpeg
from importer.test_session import make_settings

HERE = os.path.dirname(__file__)
spec = importlib.util.spec_from_file_location("eval_reviewer", os.path.join(HERE, "..", "tools", "eval_reviewer.py"))
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)

SITE = "https://www.bedetheque.com/"
NAMES = {"245127": "BD-Nains-Tome-1-Redwin-de-la-Forge-245127.html", "253769": "BD-Nains-Tome-2-Ordo-du-Talion-253769.html",
         "250004": "BD-Authority-2008-Tome-18-Homecoming-part-1-250004.html", "250011": "BD-Authority-2008-Tome-19-Destination-unknown-250011.html",
         "250013": "BD-X-Men-4e-serie-Tome-24-L-aventure-ultime-250013.html"}
SURE = "Nains - T01 - Redwin de la Forge.cbz"


def cover_of(source_id: str) -> bytes:
    return jpeg(art(int(source_id) % 1000))


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A library on disk with five albums of the real album list and their covers, and a function that adds a file someone confirmed."""
    settings = make_settings(library=str(tmp_path / "library.sqlite"), collection_path=str(tmp_path / "comics"),
                             cover={"dir": str(tmp_path / "covers"), "download": True})
    (tmp_path / "comics").mkdir()
    monkeypatch.setattr(Bedetheque, "fetch_cover", lambda self, url: cover_of(re.search(r"(\d+)\.jpg", url).group(1)))
    from bdnex.importer import covers

    with Library.for_settings(settings) as library:
        Bedetheque(library, fetch=FakeWeb(), delay=(0, 0), sitemap_delay=(0, 0), sleep=lambda s: None).update_sitemaps()
        albums = {}
        for source_id, page in NAMES.items():
            candidate = Candidate(source_id, SITE + page, re.sub(r"-", " ", page[3:].rsplit("-", 1)[0]).lower(), None)
            albums[source_id] = library.add_album(parser.partial_album_info(candidate))
            covers.save_cover(settings.cover_path, "bedetheque", source_id, cover_of(source_id))

    def confirm(name: str, source_id: str, page: bytes | None = None, mark: str = "keep") -> str:
        path = tmp_path / "comics" / name
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("page-1.jpg", page or cover_of(source_id))
            archive.writestr("page-2.jpg", jpeg(art(99)))
        with Library.for_settings(settings) as library:
            library.add_file(str(path), albums[source_id])
            library.set_attr("file", library.get_file(str(path))["id"], "checked", mark)
        return str(path)

    return types.SimpleNamespace(settings=settings, confirm=confirm, work=tmp_path / "work", albums=albums)


class FakeModel(ai.Model):
    """Answers with what ``reply(instructions, texts)`` returns, and keeps what it was asked. 1000 tokens in, 100 out."""

    def __init__(self, reply, name="claude-haiku-5-5", why=""):
        super().__init__("claude", name, "key", post=None)
        self.reply, self.why, self.asked = reply, why, []

    def ask(self, instructions, schema, content):
        self.asked.append(content)
        return {"answer": None if self.why else self.reply(instructions, [p for p in content if isinstance(p, str)]), "why": self.why, "in": 1000, "out": 100}


def test_the_cover_rule_only_ever_says_same():
    assert tool.rule_check(45.0) == "same" and tool.rule_check(44.9) == "" and tool.rule_check(None) == ""


def test_the_vote_rule_wants_a_good_cover_well_ahead_and_every_cover():
    def pick(*scores):
        return tool.rule_choose([{"id": str(n), "cover": s} for n, s in enumerate(scores)], 40, 15)

    assert pick(10, 55, 40) == "1" and pick(40) == "0" and pick(0, 40, 25) == "1"
    assert pick(55, 41) == "" and pick(39.9, 0) == "" and pick() == ""
    assert pick(90, None) == ""  # the cover that could not be compared could be the right one


def test_no_mistake_in_a_small_sample_is_not_no_mistake_at_all():
    assert 0.02 < tool.at_most(0, 100) < 0.03 and tool.at_most(5, 100) > 0.05 and tool.at_most(0, 0) == 1.0


def test_a_sure_file_is_paired_with_its_album_and_with_wrong_ones(world):
    world.confirm(SURE, "245127")
    test = tool.prepare(world.work, 10, True, world.settings)
    kinds = {i["kind"]: i for i in test["check"]}
    assert set(kinds) == {"right", "neighbour", "other"} and not test["choose"]
    assert kinds["right"]["album"] == "245127" and kinds["neighbour"]["album"] == "253769" and kinds["other"]["album"] not in ("245127", "253769")
    assert kinds["right"]["cover"] >= tool.RULE > max(kinds["neighbour"]["cover"], kinds["other"]["cover"])


def test_only_what_you_confirmed_is_the_answer_key(world):
    world.confirm(SURE, "245127", mark="unlink")
    world.confirm("Nains - T02 - Ordo du Talion.cbz", "253769", mark="leave")
    kept = world.confirm("Authority 2008 - T18 - Homecoming part 1.cbz", "250004", mark="other:3")
    assert {i["path"] for i in tool.prepare(world.work, 10, True, world.settings)["check"]} == {kept}


def test_the_library_and_the_files_are_only_read(world):
    path = world.confirm(SURE, "245127")

    def prints():
        return [hashlib.sha256(open(p, "rb").read()).hexdigest() for p in (path, world.settings.library_path)]

    before = prints()
    tool.prepare(world.work, 10, True, world.settings)
    tool.ask(world.work, "claude-haiku-5-5", 5, 101, 2, True, FakeModel(lambda how, texts: {"answer": "same"}), world.settings)
    assert prints() == before


def test_the_right_album_is_taken_out_of_every_second_unsure_file(world):
    for number in range(4):
        world.confirm(f"authority hom{number}.cbz", "250004", page=jpeg(art(50 + number)))
    test = tool.prepare(world.work, 10, True, world.settings)
    assert len(test["choose"]) == 4, test["left_out"]
    for number, item in enumerate(test["choose"]):
        ids = [c["id"] for c in item["candidates"]]
        assert ids
        if number % 2:
            assert item["right"] == "" and item["without"] == "250004" and "250004" not in ids
        else:
            assert item["right"] == "250004" and item["without"] == ""


def test_a_candidate_without_cover_leaves_the_file_out(world, monkeypatch):
    """The right album always has its cover: next to one that has none, the model could guess."""
    world.confirm("authority hom.cbz", "250004", page=jpeg(art(50)))
    test = tool.prepare(world.work, 10, False, world.settings)
    assert not test["choose"] and test["left_out"] == {"a candidate's cover is missing": 1}


def made(world, check=(), choose=()):
    """A test written by hand, with one picture for everything."""
    (world.work / "pictures").mkdir(parents=True)
    (world.work / "pictures" / "p.jpg").write_bytes(jpeg(art(1)))
    test = {"check": [{"key": f"check-{n}-{kind}", "kind": kind, "name": f"file {n}", "page": "p.jpg", "picture": "p.jpg", "says": f"album {n}", "cover": cover}
                      for n, (kind, cover) in enumerate(check)],
            "choose": [{"key": f"choose-{n}", "name": name, "page": "p.jpg", "right": right, "without": without,
                        "candidates": [{"id": i, "name": f"album {i}", "picture": "p.jpg", "cover": cover} for i, cover in found]}
                       for n, (name, right, without, found) in enumerate(choose)],
            "left_out": {}, "vote": [40, 15]}
    (world.work / "test.json").write_text(json.dumps(test))
    return test


def test_the_model_is_only_asked_what_the_rules_leave(world):
    made(world, [("right", 80), ("right", 20), ("neighbour", 5)], [("a", "1", "", [("1", 70), ("2", 3)]), ("b", "1", "", [("1", 20), ("2", 3)])])
    client = FakeModel(lambda how, texts: {"answer": "same"} if how == ai.CHECK else {"choice": 1, "search": ""})
    tool.ask(world.work, "claude-haiku-5-5", 5, 45, 2, True, client, world.settings)
    assert set(tool.Answers(world.work / "answers-claude-haiku-5-5.jsonl").all) == {"check-1-right", "check-2-neighbour", "choose-1"}
    tool.ask(world.work, "claude-haiku-5-5", 5, 45, 2, True, client, world.settings)
    assert len(client.asked) == 3  # what was answered (and paid) is not asked twice


def test_the_cost_limit_stops_the_questions(world, capsys):
    made(world, [("right", 0)] * 10)
    client = FakeModel(lambda how, texts: {"answer": "same"}, "claude-opus-5-6")
    tool.ask(world.work, "claude-opus-5-6", 0.01, 45, 1, True, client, world.settings)  # one question is 1000 x $4 + 100 x $20 per million: $0.006
    assert len(client.asked) == 2 and "Stopped at the limit" in capsys.readouterr().err


def test_no_is_no(world, monkeypatch):
    made(world, [("right", 0)])
    monkeypatch.setattr("builtins.input", lambda text: "")
    client = FakeModel(lambda how, texts: {"answer": "same"})
    tool.ask(world.work, "claude-haiku-5-5", 5, 45, 1, False, client, world.settings)
    assert client.asked == []


def test_a_refusal_is_left_to_a_person(world):
    made(world, [("neighbour", 0)], [("a", "1", "", [("1", 0)])])
    tool.ask(world.work, "claude-haiku-5-5", 5, 45, 1, True, FakeModel(lambda how, texts: {"answer": "same", "choice": 1, "search": "x"}, why="refusal"), world.settings)
    answers = tool.Answers(world.work / "answers-claude-haiku-5-5.jsonl").all
    test = json.loads((world.work / "test.json").read_text())
    assert [said for _, _, said in tool.decide_check(test, answers, 45)] == ["unsure"]
    assert [(who, said) for _, who, said in tool.decide_choose(test, answers, {})] == [("", "")]


def test_a_number_outside_the_list_is_no_album():
    found = [{"id": "7"}, {"id": "8"}]
    assert [tool.picked({"choice": n}, found) for n in (-1, 0, 1, 2, 3)] == ["", "", "7", "8", ""] and tool.picked(None, found) == ""


@pytest.mark.parametrize("without, wanted", [("", "245127"), ("245127", "")])
def test_the_model_can_search_again_with_a_better_title(world, without, wanted):
    """The first list has only a wrong album; the title read on the page finds the right one, unless it was taken out."""
    made(world, (), [("scan 0042", "" if without else "245127", without, [("250013", 0)])])

    def reply(how, texts):
        at = next((n for n, text in enumerate(texts) if "redwin" in text.lower()), 0)
        return {"choice": at, "search": "" if at else "Nains 1 Redwin de la Forge"}

    tool.ask(world.work, "claude-haiku-5-5", 5, 45, 1, True, FakeModel(reply), world.settings)
    test = json.loads((world.work / "test.json").read_text())
    again = json.loads((world.work / "again-claude-haiku-5-5.json").read_text())
    (_, who, choice), = tool.decide_choose(test, tool.Answers(world.work / "answers-claude-haiku-5-5.jsonl").all, again)
    assert choice == wanted and who == ("search" if wanted else "")


def test_the_report_counts_right_wrong_and_left(world, capsys):
    made(world, [("right", 80), ("right", 0), ("right", 0), ("neighbour", 60), ("neighbour", 0), ("neighbour", 0)],
         [("a", "1", "", [("1", 0), ("2", 0)]), ("b", "", "1", [("2", 0)]), ("c", "1", "", [("1", 0)])])
    answers = tool.Answers(world.work / "answers-claude-haiku-5-5.jsonl")
    for key, answer in {"check-1-right": {"answer": "same"}, "check-2-right": {"answer": "different"}, "check-4-neighbour": {"answer": "same"},
                        "check-5-neighbour": {"answer": "unsure"}, "choose-0": {"choice": 1, "search": ""}, "choose-1": {"choice": 1, "search": ""},
                        "choose-2": {"choice": 0, "search": ""}}.items():
        answers.add({"key": key, "answer": answer, "why": "", "in": 1000, "out": 100})
    tool.report(world.work, 45)
    said = capsys.readouterr().out
    right, neighbour = (next(line for line in said.splitlines() if line.startswith(f"  {what}")) for what in ("the right album  ", "another volume"))
    assert "rules confirm 1/3 (33%), the model 1/3 (33%), flags 1/3 (33%), leaves to you 0/3 (0%)" in right
    assert "rules confirm 1/3 (33%), the model 1/3 (33%), flags 0/3 (0%), leaves to you 1/3 (33%)" in neighbour
    assert "Wrong answers to look at (4;" in said and "chosen by the model: b  as album 2, its album was not in the list" in said
    assert "flagged by the model though right: file 2" in said and "confirmed by the rule: file 3" in said


def test_the_report_works_before_any_model_was_asked(world, capsys):
    made(world, [("right", 80), ("other", 0)], [("a", "1", "", [("1", 60)])])
    tool.report(world.work, 45)
    said = capsys.readouterr().out
    assert "Rules alone" in said and "rules confirm 1/1 (100%)" in said and "Cost" not in said


def test_the_folder_must_be_outside_the_repository(tmp_path):
    assert tool.outside_the_repository(str(tmp_path)) == tmp_path.resolve()
    with pytest.raises(SystemExit):
        tool.outside_the_repository(os.path.join(HERE, "reviewer"))


def test_the_answers_given_with_hints_are_kept_apart(world, capsys):
    world.confirm(SURE, "245127")
    tool.prepare(world.work, 10, True, world.settings)
    for hints in ("", "An integrale is never a volume.", ""):
        model = FakeModel(lambda how, texts: {"answer": "same"})
        model.hints = hints
        tool.ask(world.work, "claude-haiku-5-5", 5, 101, 1, True, model, world.settings)
        asked = len(model.asked)
    assert asked == 0  # the third run is the first again: nothing to pay
    capsys.readouterr()
    tool.report(world.work, 101)
    said = capsys.readouterr().out
    assert "then claude-haiku-5-5\n" in said and "then claude-haiku-5-5+hints-" in said
    assert len({line for line in said.splitlines() if line.startswith("Cost:")}) == 1  # the same price: the label is not taken for an unknown model
