"""The AI on the duplicates: the rules that come before it, what it is asked, and that nothing moves before a yes. The model is a fake: nothing is sent."""

import io
import json
import os
import types
import zipfile

import pytest

pytest.importorskip("cv2")

from bdnex import versions
from bdnex.config import build_settings
from bdnex.importer import ai
from bdnex.library import AlbumInfo, Library, SeriesInfo, dupes, dupes_ai
from bdnex.ui import duplicates_ai, duplicates_cmd

from importer.test_covers import art, jpeg


class Fake(ai.Model):
    def __init__(self, answer="same", why="the same names", price=0.0):
        super().__init__("claude", "claude-haiku-5-5", "key", post=None)
        self.answer, self.why, self.price, self.asked = answer, why, price, []

    def ask(self, instructions, schema, content):
        self.asked.append(content)
        self.spent += self.price
        if isinstance(self.answer, Exception):
            raise self.answer
        return {"answer": None if self.answer is None else {"answer": self.answer, "why": self.why}, "why": "refusal", "in": 1, "out": 1}


@pytest.fixture
def env(tmp_path):
    root = tmp_path / "comics"
    root.mkdir()
    settings = build_settings({"config_version": 2, "collection_path": str(root), "library": str(tmp_path / "l.sqlite")})[0]
    with Library.for_settings(settings) as library:
        albums = [library.add_album(AlbumInfo("b", str(n), f"Album {n}", series=SeriesInfo("b", "s", "Nains"), volume=n)) for n in (1, 2, 3)]

    def add(name, album=1, cover=1, pages=3, extra=0):
        path = root / name
        with zipfile.ZipFile(path, "w") as archive:
            for page in range(pages):
                archive.writestr(f"p{page:02}.jpg", jpeg(art(cover if page == 0 else 50 + page)))
            archive.writestr("notes.txt", name + "x" * extra)
        with Library.for_settings(settings) as library:
            library.add_file(str(path), albums[album - 1] if album else None)
            return library.get_file(str(path))["id"]

    def run(model, *argv):
        out = io.StringIO()
        code = duplicates_ai.run_ai(duplicates_cmd.build_parser().parse_args(["--ai", *argv]), settings, out, model)
        return types.SimpleNamespace(code=code, text=out.getvalue())

    def ready():
        with Library.for_settings(settings, readonly=True) as library:
            return [group.key for group, _ in dupes_ai.ready(dupes_ai.groups(library, settings), dupes_ai.Kept(settings))]

    def change(file_id, **fields):
        with Library.for_settings(settings) as library:
            for name, value in fields.items():
                library.conn.execute(f"UPDATE files SET {name} = ? WHERE id = ?", (value, file_id))
            library.conn.commit()

    return types.SimpleNamespace(settings=settings, root=root, add=add, run=run, ready=ready, change=change, albums=albums)


def test_asking_moves_nothing_and_applying_keeps_the_best_and_trashes_the_copy(env):
    small, big = env.add("Nains 1.cbz"), env.add("Nains 1 HD.cbz", extra=9000)
    model = Fake()
    asked = env.run(model)
    assert asked.code == 0 and len(model.asked) == 1 and "1 group(s) can be settled" in asked.text
    assert sorted(os.listdir(env.root)) == ["Nains 1 HD.cbz", "Nains 1.cbz"] and env.ready() == [f"{small}-{big}"]
    assert "Kept: comics/Nains 1 HD.cbz" in model.asked[0] and "To the trash: comics/Nains 1.cbz" in model.asked[0] and "The album: Nains · T01 · Album 1" in model.asked[0]
    assert str(env.root) not in model.asked[0]  # names, not paths
    assert "Nains 1.cbz" in env.run(None, "--apply", "-n").text and (env.root / "Nains 1.cbz").exists()
    done = env.run(None, "--apply")  # (no model is needed)
    assert done.code == 0 and "1 file(s) moved to the trash" in done.text
    assert (env.root / "Nains 1 HD.cbz").exists() and not (env.root / "Nains 1.cbz").exists() and env.ready() == []
    with Library.for_settings(env.settings) as library:
        assert len(library.trash_entries()) == 1 and library.file_by_id(big)["spare"] == 0


@pytest.mark.parametrize("answer", ["different", "unsure", None, "yes"])
def test_only_a_plain_yes_is_taken(env, answer):
    env.add("Nains 1.cbz"), env.add("Nains 1 N&B.cbz", extra=9)
    assert "left for you" in env.run(Fake(answer)).text and env.ready() == []
    assert "No answer of the AI waits" in env.run(None, "--apply").text and len(os.listdir(env.root)) == 2


def test_different_covers_are_left_to_you_and_the_model_is_not_asked(env):
    env.add("Nains 1.cbz"), env.add("Nains 1 bis.cbz", cover=2)
    model = Fake()
    said = env.run(model).text
    assert model.asked == [] and "is not the same" in said and "perhaps a wrong match" in said and env.ready() == []
    assert "0 group(s) of copies" in env.run(model).text  # it is not looked at again


def test_a_cover_that_cannot_be_compared_is_not_the_same(env, monkeypatch):
    env.add("Nains 1.cbz"), env.add("Nains 1 bis.cbz", cover=2)
    monkeypatch.setattr(ai, "alike", lambda page, cover: None)
    model = Fake()
    assert "could not be compared" in env.run(model).text and model.asked == [] and env.ready() == []


@pytest.mark.parametrize("alike, asked", [(39.9, 0), (40.0, 1)])
def test_covers_whose_fingerprints_differ_are_compared_as_pictures(env, monkeypatch, alike, asked):
    env.add("Nains 1.cbz"), env.add("Nains 1 bis.cbz", cover=2)
    monkeypatch.setattr(ai, "alike", lambda page, cover: alike)
    model = Fake()
    env.run(model)
    assert env.settings.match.cover_vote_import_min == 40 and len(model.asked) == asked


def test_close_fingerprints_are_not_enough_the_pictures_are_compared(env, monkeypatch):
    """The volumes of a series drawn on one layout: T01 and T04 have nearly the same fingerprint, and are two books."""
    first, second = env.add("Chimère 1.cbz"), env.add("Chimère 4.cbz", extra=9)
    env.change(first, cover_hash="4b833db8c482c4ec"), env.change(second, cover_hash="4b2b3db8ccc8d6ec")
    seen = []
    monkeypatch.setattr(ai, "alike", lambda page, cover: seen.append((page, cover)) or 17.0)
    model = Fake()
    assert "is not the same (17% alike)" in env.run(model).text and len(seen) == 1 and model.asked == [] and env.ready() == []


def test_a_blank_first_page_proves_nothing(env, monkeypatch):
    first, second = env.add("Nains 1.cbz"), env.add("Nains 1 bis.cbz", extra=9)
    env.change(first, cover_hash="0" * 16), env.change(second, cover_hash="0" * 16)
    monkeypatch.setattr(ai, "alike", lambda page, cover: 0.0)
    model = Fake()
    env.run(model)
    assert model.asked == [] and env.ready() == []


def test_the_very_same_bytes_need_no_model(env):
    first, second = env.add("a.cbz"), env.add("b.cbz", extra=9)
    env.change(first, md5="m"), env.change(second, md5="m")
    model = Fake("different")
    assert "the very same bytes" in env.run(model).text and model.asked == [] and env.ready() == [f"{first}-{second}"]


def test_a_damaged_file_is_replaced_by_the_good_copy(env):
    damaged = (env.add("small.cbz"), env.add("big.cbz", extra=90000))[1]
    env.change(damaged, corrupted=1)
    env.run(Fake()), env.run(None, "--apply")
    assert os.path.exists(env.root / "small.cbz") and not os.path.exists(env.root / "big.cbz")


def test_what_the_rules_leave_to_you(env):
    one, two = env.add("a.cbz"), env.add("b.cbz", extra=9)
    row = {}
    with Library.for_settings(env.settings) as library:
        row = {i: library.file_by_id(i) for i in (one, two)}
        mine = lambda *rows: dupes_ai.Group(library, env.settings, "k", list(rows)).mine  # noqa: E731
        assert mine(row[one], row[two]) == ""
        assert "not on one album" in mine(row[one], {**row[two], "album_id": env.albums[1]}) and "not on one album" in mine(*({**r, "album_id": None} for r in row.values()))
        low, high = {**row[one], "dpi": 100}, {**row[two], "dpi": 300}
        assert "over 10% more pages (3 against 2)" in mine(low, {**high, "page_count": 2}) and mine({**low, "page_count": 2}, high) == ""  # (only when the best one has fewer)
        assert mine({**low, "page_count": 54}, {**high, "page_count": 49}) == ""
        assert "not on the disk" in mine(row[one], {**row[two], "path": "/gone.cbz"})
        assert "not every copy" in mine({**row[one], "corrupted": 1}, {**row[two], "corrupted": 1})


def test_an_answer_goes_when_a_file_changed_and_comes_back_only_by_asking(env):
    env.add("a.cbz"), env.add("b.cbz", extra=9)
    env.run(Fake())
    assert env.ready()
    with open(env.root / "a.cbz", "ab") as out:
        out.write(b"more")
    assert env.ready() == []
    model = Fake()
    env.run(model)
    assert len(model.asked) == 1 and env.ready()


def test_no_group_is_paid_for_twice_unless_asked_or_with_other_hints(env):
    env.add("a.cbz"), env.add("b.cbz", extra=9)
    model = Fake()
    env.run(model), env.run(model)
    assert len(model.asked) == 1
    env.run(model, "--again")
    assert len(model.asked) == 2
    model.hints = "an Intégrale is another book"
    env.run(model)
    assert len(model.asked) == 3


def test_better_words_ask_again_about_what_it_left_only(env, monkeypatch):
    env.add("a.cbz"), env.add("b.cbz", extra=9), env.add("c.cbz", album=2, cover=2), env.add("d.cbz", album=2, cover=2, extra=9)
    model = Fake("same")
    env.run(model)
    path = dupes_ai.Kept(env.settings).path
    first, second = [json.loads(line) for line in path.read_text().splitlines()]
    path.write_text("".join(json.dumps(entry) + "\n" for entry in (first, {**second, "answer": "left"})))
    env.run(model)
    assert len(model.asked) == 2  # (the same words: the same answer)
    monkeypatch.setattr(dupes_ai, "PROMPT", dupes_ai.PROMPT + " Better.")
    env.run(model)
    assert len(model.asked) == 3 and len(env.ready()) == 2
    old = {key: value for key, value in second.items() if key != "prompt"}  # kept by a bdnex that did not note its words
    path.write_text("".join(json.dumps(entry) + "\n" for entry in ({k: v for k, v in first.items() if k != "prompt"}, {**old, "answer": "left"})))
    env.run(model)
    assert len(model.asked) == 4


def test_why_the_groups_are_left_for_you(env):
    env.add("a.cbz"), env.add("b.cbz", extra=9)  # the names
    env.add("c.cbz", album=2, cover=2), env.add("d.cbz", album=2, cover=3)  # covers
    sharp, full = env.add("e.cbz", album=3, cover=4, pages=3), env.add("f.cbz", album=3, cover=4, pages=5)  # pages
    env.change(sharp, dpi=300), env.change(full, dpi=50)
    model = Fake("different")

    def why():
        with Library.for_settings(env.settings, readonly=True) as library:
            return dupes_ai.left_for_you(dupes_ai.groups(library, env.settings), dupes_ai.Kept(env.settings), model)

    assert why() == {"another file has over 10% more pages": 1}
    env.run(model)
    assert why() == {"another file has over 10% more pages": 1, "different covers": 1, "the names or tags disagree": 1}


def test_it_stops_at_the_limit_and_an_error_keeps_what_was_answered(env, capsys):
    for n in (1, 2, 3):
        env.add(f"{n}.cbz", album=n, cover=n), env.add(f"{n} bis.cbz", album=n, cover=n, extra=9)
    env.settings.ai.max_cost = 1.0
    stopped = env.run(Fake(price=0.6))
    assert "Stopped at $1.00" in stopped.text and "1 group(s) left" in stopped.text and len(env.ready()) == 2 and stopped.code == 0
    assert "about $0.00" in env.run(Fake(), "-n").text and len(env.ready()) == 2
    failed = env.run(Fake(ai.AiError("claude does not answer")))
    assert failed.code == 1 and "claude does not answer" in failed.text and len(env.ready()) == 2


def test_a_decided_group_is_not_asked_about_and_its_answer_is_not_applied(env):
    first, second = env.add("a.cbz"), env.add("b.cbz", extra=9)
    env.run(Fake())
    with Library.for_settings(env.settings) as library:
        dupes.mark(library, f"{first}-{second}", "not a duplicate")
    model = Fake()
    env.run(model, "--again")
    assert env.ready() == [] and model.asked == []


def test_the_options_that_go_together(capsys):
    for argv in (["--apply"], ["--again"], ["-n"], ["--ai", "--apply", "--again"]):
        assert duplicates_cmd.run(argv) == 2
    assert "go with --ai" in capsys.readouterr().err


def test_the_rules_shown_say_what_the_code_does():
    assert f"at least {round((versions.PDF_LARGER - 1) * 100)}% bigger" in " ".join(dupes_ai.RULES)
    assert all(word in dupes_ai.PROMPT for word in dupes_ai.SCHEMA["properties"]["answer"]["enum"])


def test_a_first_page_that_cannot_be_read_leaves_the_group_to_you(env, monkeypatch):
    from bdnex.importer import covers

    env.add("a.cbz"), env.add("b.cbz", extra=9)
    monkeypatch.setattr(covers, "front_cover", lambda path, fmt: None if path.endswith("b.cbz") else jpeg(art(1)))
    model = Fake()
    assert "could not be compared" in env.run(model).text and model.asked == [] and env.ready() == []


def test_the_price_counts_only_what_is_asked(env):
    env.add("a.cbz"), env.add("b.cbz", extra=9)
    with Library.for_settings(env.settings) as library:
        (group,) = dupes_ai.groups(library, env.settings)
    model = Fake()
    assert 0 < dupes_ai.estimate(model, [group]) < 0.01
    group.same_bytes = True
    assert dupes_ai.estimate(model, [group]) == 0


def test_the_model_is_not_shown_the_page_counts(env):
    """The rule on pages is bdnex's; shown a small gap, the model doubted real copies."""
    env.add("a.cbz"), env.add("b.cbz", extra=9)
    with Library.for_settings(env.settings) as library:
        library.conn.execute("UPDATE files SET page_count = 54 WHERE id = 1")
        library.conn.execute("UPDATE files SET page_count = 50 WHERE id = 2")
        [group] = dupes_ai.groups(library, env.settings)
        assert group.mine == "" and "a.cbz" in group.content() and "b.cbz" in group.content()
        assert "page" not in group.content() and "54" not in group.content()


def test_it_is_asked_what_contradicts_and_not_to_confirm():
    """Asked to be sure from the names, it left real copies as "unsure" because one of the files had no tags. There is no such answer any more."""
    assert "look for what contradicts" in dupes_ai.PROMPT and "What is missing contradicts nothing" in dupes_ai.PROMPT
    assert dupes_ai.SCHEMA["properties"]["answer"]["enum"] == ["same", "different"]


def test_the_reason_is_asked_for_in_english():
    """The names are French, and the model wrote its reason in French for one group and in English for the next."""
    assert "always in English" in dupes_ai.PROMPT
    assert "in English" in dupes_ai.SCHEMA["properties"]["why"]["description"]


def test_a_file_whose_pages_are_not_known_is_left_to_you(env):
    """A file recorded and never read (skipped by an import, then linked): the 10% rule says nothing of it."""
    env.add("Nains 1 HD.cbz", extra=9000)
    path = env.root / "Nains 1 long.cbz"
    env.add(path.name, pages=30)
    with Library.for_settings(env.settings) as library:
        library.remove_file(str(path))
        library.add_unread_file(str(path))
        library.set_file_album(str(path), env.albums[0])
    model = Fake()
    done = env.run(model, "--again")
    assert model.asked == [] and env.ready() == [] and path.exists(), done.text
    with Library.for_settings(env.settings, readonly=True) as library:
        (group,) = dupes_ai.groups(library, env.settings)
        assert "the number of pages of Nains 1 long.cbz is not known" in group.mine and group.reason.endswith("look at both")
        assert None in group.answers.values() and "trash" not in group.answers.values()  # (*Use the suggestion* too)
        assert dupes_ai.left_for_you([group], dupes_ai.Kept(env.settings), model) == {"the pages of a file are not known": 1}


def test_unknown_pages_do_not_hold_back_the_same_bytes_nor_a_damaged_file():
    from bdnex.library.dupes import not_counted

    one, two = {"path": "/a.cbz", "md5": "x", "page_count": None}, {"path": "/b.cbz", "md5": "x", "page_count": 48}
    assert not_counted([one, two], two) == ""
    assert not_counted([{**one, "md5": "y"}, two], two) and not_counted([{**one, "md5": "y", "page_count": 0}, two], two)
    assert not_counted([{**one, "md5": "y", "corrupted": 1}, two], two) == ""


def test_an_answer_with_odd_characters_is_kept(env):
    env.add("Nains 1.cbz"), env.add("Nains 1 HD.cbz", extra=9000)
    env.run(Fake(why="half \ud83d and\u2028two\u0085lines"))
    assert len(env.ready()) == 1
