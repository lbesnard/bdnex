"""`bdnex review --ai` and `importer/ai.py`: what the model is asked, what it may do, and that what it links is cyan. No request leaves: the providers are fakes."""
import io
import json
import types

import pytest

pytest.importorskip("cv2")

from bdnex import net
from bdnex.config import ConfigError, build_settings
from bdnex.importer import ai
from bdnex.library import Library, browse
from bdnex.ui import review_ai, review_cmd

from importer.test_covers import art, jpeg
from test_eval_reviewer import FakeModel, cover_of, world  # noqa: F401  (`world` is a fixture)

STRONG = 90.0
ALLOWED = [key for key, _ in ai.ACTIONS]


@pytest.fixture
def lib(world, monkeypatch):  # noqa: F811
    """The world of the reviewer's test, with files that wait for a review, and a link that needs no page of the site."""
    world.asked = []

    def link(path, url, **kw):
        with Library.for_settings(world.settings) as library:
            source_id = url.rsplit("-", 1)[1].split(".")[0]
            if library.get_file(path) is None:
                library.add_unread_file(path)
            library.set_file_album(path, library.find_album("bedetheque", source_id))
            library.flag_review(path, "its cover differs")  # as the import may do
            library.log_import(path, "tagged", None)
        return True

    monkeypatch.setattr("bdnex.ui.verdicts.rematch", link)

    def add(name, linked=None, score=None, review="", page="245127", checked="", record=True):
        path = world.confirm(name, page)
        with Library.for_settings(world.settings) as library:
            row = library.get_file(path)
            library.remove_attr("file", row["id"], "checked")
            library.set_file_album(path, world.albums[linked] if linked else None)
            library.log_import(path, "tagged" if linked else "skipped", score)
            if review:
                library.flag_review(path, review)
            if checked:
                library.set_attr("file", row["id"], "checked", checked)
            if not record:
                library.remove_file(path)
        return path

    def run(reply, *argv, name="claude-haiku-5-5", why="", **options):
        for key, value in options.items():
            setattr(world.settings.ai, key, value)
        model = FakeModel(reply, name, why)
        original = model.ask

        def ask(*given):
            got = original(*given)
            model.spent += model.cost(got["in"], got["out"])
            return got

        model.ask, out = ask, io.StringIO()
        code = review_ai.run_ai(review_cmd.build_parser().parse_args(["--ai", *argv]), world.settings, out, model)
        return types.SimpleNamespace(code=code, text=out.getvalue(), asked=model.asked)

    def state(path):
        with Library.for_settings(world.settings) as library:
            row = library.get_file(path)
            album = library.get_album(row["album_id"]) if row and row["album_id"] else None
            colour = {p: c for _, p, c in ((i, library._resolve(p), c) for i, p, c in browse.file_levels(library, STRONG))}.get(path)
            return types.SimpleNamespace(album=album and album["source_id"], colour=colour, link=browse.links(library, STRONG).get(path),
                                         marks=library.attrs_of("file", row["id"]) if row else {}, review=row and row["review"])

    return types.SimpleNamespace(add=add, run=run, state=state, settings=world.settings)


def choosing(word, search=""):
    """A model that picks the album whose name has ``word``."""
    def reply(how, texts):
        if how == ai.CHECK:
            return {"answer": word}
        at = next((n for n, text in enumerate(texts) if word and word in text.lower() and n), 0)
        return {"choice": at, "search": "" if at else search}
    return reply


# ------------------------------------------------------------------------------------------------------------------ what it does
@pytest.mark.parametrize("before", [{}, {"linked": "253769", "review": "its cover differs", "score": 95}, {"linked": "253769", "score": 80}])
def test_what_it_links_is_cyan_and_never_green(lib, before):
    path = lib.add("Nains redwin.cbz", **before)
    done = lib.run(choosing("redwin"))
    now = lib.state(path)
    assert (now.album, now.colour, now.link, now.review) == ("245127", "cyan", "AI matched", None), done.text
    assert now.marks == {ai.MATCHED: "claude-haiku-5-5", ai.ASKED: "claude-haiku-5-5"} and "1 linked to an album" in done.text


def test_an_album_it_says_is_right_turns_from_red_to_cyan(lib):
    path = lib.add("Nains redwin.cbz", linked="245127", score=80, review="its cover differs")
    assert "1 kept on their album" in lib.run(choosing("redwin")).text
    now = lib.state(path)
    assert (now.album, now.colour, now.review) == ("245127", "cyan", None)


def test_a_file_it_cannot_tell_is_left_exactly_as_it_was(lib):
    path = lib.add("Nains redwin.cbz", linked="253769", score=80, review="its cover differs")
    assert "1 left as they were" in lib.run(choosing("")).text
    now = lib.state(path)
    assert (now.album, now.colour, now.review) == ("253769", "red", "its cover differs") and set(now.marks) == {ai.ASKED}


def test_a_file_you_confirmed_is_never_looked_at(lib):
    lib.add("Nains redwin.cbz", linked="253769", score=80, review="x", checked="keep")
    lib.add("Nains redwin 2.cbz", checked="leave")  # you said: no album online
    done = lib.run(choosing("redwin"), doubt_strong=True)
    assert done.asked == [] and done.text.startswith("0 file(s)")


def test_an_album_you_chose_by_its_address_is_never_looked_at(lib):
    lib.add("Nains redwin.cbz", linked="253769", score=None)
    assert lib.run(choosing("redwin"), doubt_strong=True).asked == []


@pytest.mark.parametrize("switch, before", [("find_missing", {}), ("change_doubtful", {"linked": "253769", "score": 95, "review": "x"}),
                                            ("check_medium", {"linked": "253769", "score": 80}), ("doubt_strong", {"linked": "253769", "score": 95})])
def test_each_switch_allows_its_own_action_and_only_that(lib, switch, before):
    lib.add("Nains redwin.cbz", **before)
    off = dict.fromkeys(ALLOWED, True) | {switch: False}
    refused = lib.run(choosing("redwin"), **off)
    assert refused.asked == [] and f"Not allowed: {switch} (" in refused.text
    assert len(lib.run(choosing("redwin"), **(dict.fromkeys(ALLOWED, False) | {switch: True})).asked) == 1


def test_there_is_a_switch_and_a_default_for_every_action():
    ai_section = build_settings({"config_version": 2, "collection_path": "/c"})[0].ai
    assert all(isinstance(getattr(ai_section, key), bool) for key in ALLOWED) and not ai_section.doubt_strong and ai_section.provider == "none"


def test_a_strong_match_that_looks_wrong_turns_red_and_keeps_its_album(lib):
    wrong, right = lib.add("Nains redwin.cbz", linked="253769", score=95), lib.add("Nains T01 redwin.cbz", linked="245127", score=95)
    lib.run(lambda how, texts: {"answer": "different" if "Ordo" in texts[1] else "same"}, doubt_strong=True)
    assert (lib.state(wrong).album, lib.state(wrong).colour) == ("253769", "red") and "says it is another album" in lib.state(wrong).review
    assert (lib.state(right).album, lib.state(right).colour, lib.state(right).link) == ("245127", "cyan", "auto matched")


def test_an_album_that_has_a_file_is_not_taken(lib):
    lib.add("Nains - T01.cbz", linked="245127", score=95)
    path = lib.add("Nains redwin.cbz")
    assert "already has a file" in lib.run(choosing("redwin")).text and lib.state(path).album is None


def test_the_volume_of_the_file_name_wins_over_the_model(lib):
    path = lib.add("Nains - T02 redwin.cbz")
    done = lib.run(choosing("redwin"))
    assert lib.state(path).album is None and "the file's name says another" in done.text


def test_it_searches_again_with_its_own_title_only_when_allowed(lib):
    path = lib.add("authority homecoming scan.cbz")
    assert len(lib.run(choosing("redwin", "Nains Redwin de la Forge"), search_again=False).asked) == 1 and lib.state(path).album is None
    assert len(lib.run(choosing("redwin", "Nains Redwin de la Forge"), "--again", search_again=True).asked) == 2 and lib.state(path).album == "245127"


def test_with_the_real_import_behind_it_only_the_library_changes(world, monkeypatch, tmp_path):  # noqa: F811
    """No fake link here: `bdnex import --album` runs for real, on the pages of the fixtures, while the run holds the library open."""
    import yaml

    from bdnex.importer.bedetheque.bedetheque import Bedetheque
    from helpers import FakeWeb

    conf = tmp_path / "bdnex.yaml"
    conf.write_text(yaml.safe_dump({"config_version": 2, "collection_path": world.settings.collection_path, "library": str(world.settings.library),
                                    "cover": {"dir": str(world.settings.cover.dir)}, "ai": {"provider": "claude"}}))
    monkeypatch.setenv("BDNEX_CONFIG", str(conf))
    first, web = Bedetheque.__init__, FakeWeb()
    monkeypatch.setattr(Bedetheque, "__init__", lambda self, library, **kw: first(self, library, **{**kw, "fetch": web, "delay": (0, 0), "sleep": lambda s: None}))
    path = world.confirm("Nains redwin.cbz", "245127")
    with Library.for_settings(world.settings) as library:
        library.remove_attr("file", library.get_file(path)["id"], "checked")
        library.set_file_album(path, None)
        library.log_import(path, "skipped", 60)
    before = open(path, "rb").read()
    monkeypatch.setattr(ai, "model_for", lambda settings, need_key=True: FakeModel(choosing("redwin")))
    out = io.StringIO()
    assert review_cmd.run(["--ai"], out=out) == 0, out.getvalue()
    with Library.for_settings(world.settings) as library:
        row = library.get_file(path)
        assert row and row["album_id"] == world.albums["245127"], out.getvalue()
        assert library.attrs_of("file", row["id"]) == {ai.MATCHED: "claude-haiku-5-5", ai.ASKED: "claude-haiku-5-5"} and not row["review"]
        assert {p: c for _, p, c in browse.file_levels(library, STRONG)}[library._store(path)] == "cyan"
    assert open(path, "rb").read() == before and "1 linked to an album" in out.getvalue()


# ------------------------------------------------------------------------------------------------------------------ what it costs
def test_a_file_is_not_paid_for_twice(lib):
    path = lib.add("Nains redwin.cbz", record=False)  # (skipped by an import: the library has no record of it)
    assert len(lib.run(choosing("")).asked) == 1 and ai.ASKED in lib.state(path).marks
    assert lib.run(choosing("redwin")).asked == [] and len(lib.run(choosing("redwin"), "--again").asked) == 1


def test_an_album_you_took_away_from_it_is_not_given_back(lib):
    path = lib.add("Nains redwin.cbz")
    lib.run(choosing("redwin"))
    with Library.for_settings(lib.settings) as library:
        library.set_file_album(path, None)
    assert set(lib.state(path).marks) == {ai.ASKED} and lib.run(choosing("redwin")).asked == []


def test_the_mark_goes_when_the_file_gets_another_album(lib):
    path = lib.add("Nains redwin.cbz")
    lib.run(choosing("redwin"))
    with Library.for_settings(lib.settings) as library:
        library.set_file_album(path, library.find_album("bedetheque", "253769"))
    assert lib.state(path).marks == {} and lib.state(path).link != "AI matched"


def test_it_stops_at_the_cost_limit(lib):
    for number in range(4):
        lib.add(f"Nains redwin {'abcd'[number]}.cbz")
    done = lib.run(choosing(""), name="claude-opus-5-6", max_cost=0.007)  # one question: $0.006
    assert len(done.asked) == 2 and "2 file(s) left" in done.text and done.code == 0


def test_a_preview_sends_nothing_and_says_the_cost(lib):
    path = lib.add("Nains redwin.cbz")
    done = lib.run(choosing("redwin"), "-n")
    assert done.asked == [] and lib.state(path).marks == {} and "1 file(s) for claude-haiku-5-5 (1 no album): about $0.00" in done.text


def test_the_files_without_an_album_come_first_and_each_line_says_what_was_done(lib):
    """The cost limit may stop the run: what needs an album most is looked at first."""
    lib.add("a cyan.cbz", linked="250011", score=95)
    lib.add("b medium.cbz", linked="250004", score=80)
    lib.add("c red.cbz", linked="253769", score=95, review="x")
    lib.add("Nains redwin.cbz")
    text = lib.run(choosing("redwin", ""), doubt_strong=True).text
    names = ["Nains redwin.cbz", "c red.cbz", "b medium.cbz", "a cyan.cbz"]
    assert [text.index(name) for name in names] == sorted(text.index(name) for name in names)
    assert "Nains redwin.cbz\n    linked to an album: " in text


def test_the_guess_of_a_question_counts_its_pictures():
    words = ai.tokens_of(["x" * 300], "y" * 300)
    assert words == 400 and ai.tokens_of(["x" * 300, ai.small(jpeg(art(1)))], "y" * 300) > words + 20


def test_a_cover_that_is_not_saved_is_requested_and_never_when_told_not_to(world):  # noqa: F811
    from bdnex.importer import matching
    from bdnex.importer.bedetheque.bedetheque import Bedetheque

    with Library.for_settings(world.settings) as library:
        source = Bedetheque(library, fetch=None)
        match = next(m for m in matching.find_matches(source, "Authority Homecoming part 2.cbz", limit=10) if m.candidate.source_id not in world.albums)
        ask = (library, source, world.settings, match.candidate.source_id, match.candidate)
        assert ai.cover_of(*ask, download=False) is None and ai.cover_of(*ask[:4]) is None
        assert ai.cover_of(*ask) == cover_of(match.candidate.source_id)


def test_a_query_limits_the_files(lib):
    lib.add("Nains redwin.cbz")
    other = lib.add("authority homecoming.cbz", linked="250011", score=80)
    lib.run(choosing(""), "series:authority")
    assert ai.ASKED in lib.state(other).marks
    assert len(lib.run(choosing(""), "--again", "redwin").asked) == 1


def test_without_a_provider_nothing_is_asked(lib, capsys):
    lib.add("Nains redwin.cbz")
    assert review_ai.run_ai(review_cmd.build_parser().parse_args(["--ai"]), lib.settings, io.StringIO()) == 1
    assert "ai.provider" in capsys.readouterr().err


def test_a_provider_that_fails_stops_the_run_and_keeps_what_was_done(lib):
    done_first, not_done = lib.add("Nains redwin a.cbz"), lib.add("Nains redwin b.cbz")
    calls = []

    def reply(how, texts):
        calls.append(1)
        if len(calls) > 1:
            raise ai.AiError("claude does not answer (529).")
        return {"choice": 0, "search": ""}

    done = lib.run(reply)
    assert done.code == 1 and "Stopped: claude does not answer" in done.text
    assert ai.ASKED in lib.state(done_first).marks and lib.state(not_done).marks == {}


# ------------------------------------------------------------------------------------------------------------------ the providers
def answer_of(provider, text='{"answer": "same"}'):
    if provider == "claude":
        return {"stop_reason": "end_turn", "content": [{"type": "thinking", "thinking": ""}, {"type": "text", "text": text}], "usage": {"input_tokens": 10, "output_tokens": 2}}
    return {"status": "completed", "output": [{"type": "reasoning"}, {"type": "message", "content": [{"type": "output_text", "text": text}]}],
            "usage": {"input_tokens": 10, "output_tokens": 2}}


class Web:
    def __init__(self, *replies):
        self.replies, self.sent = list(replies), []

    def __call__(self, url, payload, headers=None, timeout=None):
        self.sent.append((url, payload, headers))
        status, body = self.replies.pop(0)
        return types.SimpleNamespace(status_code=status, json=lambda: body)


def asking(provider, *replies):
    web, slept = Web(*replies), []
    model = ai.Model(provider, ai.SMALL[provider], "sekret", post=web, sleep=slept.append)
    return model, web, slept


@pytest.mark.parametrize("provider", ["claude", "openai"])
def test_a_question_is_sent_in_the_form_of_its_provider(provider):
    model, web, _ = asking(provider, (200, answer_of(provider)))
    page, cover = jpeg(art(1)), jpeg(art(2))
    got = model.ask(ai.CHECK, ai.CHECK_SCHEMA, ai.check_content("a.cbz", page, "Nains", cover))
    assert got == {"answer": {"answer": "same"}, "why": "", "in": 10, "out": 2} and model.spent == pytest.approx((10 * 0.1 + 2 * 0.5) / 1e6)
    (url, payload, headers), = web.sent
    if provider == "claude":
        assert url == "https://api.anthropic.com/v1/messages" and headers["x-api-key"] == "sekret" and payload["model"] == "claude-haiku-5-5"
        assert [p["type"] for p in payload["messages"][0]["content"]] == ["text", "image", "text", "image"]
        assert payload["output_config"]["format"]["schema"] == ai.CHECK_SCHEMA and "temperature" not in payload
    else:
        assert url == "https://api.openai.com/v1/responses" and headers["Authorization"] == "Bearer sekret" and payload["model"] == "gpt-6-luna"
        assert [p["type"] for p in payload["input"][0]["content"]] == ["input_text", "input_image", "input_text", "input_image"]
        assert payload["input"][0]["content"][1]["image_url"].startswith("data:image/jpeg;base64,") and payload["store"] is False
        assert payload["text"]["format"]["schema"] == ai.CHECK_SCHEMA and payload["text"]["format"]["strict"]
    assert "sekret" not in repr(model) and "sekret" not in json.dumps(payload)


@pytest.mark.parametrize("provider, reply, why", [
    ("claude", {"stop_reason": "refusal", "content": []}, "refusal"), ("claude", {"stop_reason": "max_tokens", "content": [{"type": "text", "text": "{"}]}, "max_tokens"),
    ("claude", answer_of("claude", "{"), "unreadable answer"), ("claude", answer_of("claude", "[1]"), "unreadable answer"),
    ("openai", {"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}}, "max_output_tokens"),
    ("openai", {"status": "completed", "output": [{"type": "message", "content": [{"type": "refusal", "refusal": "no"}]}]}, "refusal"),
    ("openai", {"status": "completed", "output": []}, "empty answer")])
def test_an_answer_that_is_none_is_no_answer(provider, reply, why):
    got = asking(provider, (200, reply))[0].ask("", {}, ["x"])
    assert got["answer"] is None and got["why"] == why


def test_a_busy_provider_is_asked_again_and_a_refused_key_is_not():
    model, web, slept = asking("claude", (429, {}), (529, {}), (200, answer_of("claude")))
    assert model.ask("", {}, ["x"])["answer"] and slept == [20.0, 40.0]
    model, web, slept = asking("openai", (401, {"error": {"message": "Incorrect API key"}}))
    with pytest.raises(ai.AiError, match="refused the API key .*Incorrect API key"):
        model.ask("", {}, ["x"])
    model, web, slept = asking("openai", (404, {"error": {"message": "no such model"}}))
    with pytest.raises(ai.AiError, match="no such model"):
        model.ask("", {}, ["x"])
    assert slept == []
    with pytest.raises(ai.AiError, match="does not answer"):
        asking("claude", *[(500, {})] * 3)[0].ask("", {}, ["x"])


def settings_with(**section):
    return build_settings({"config_version": 2, "collection_path": "/c", "ai": section})[0]


def test_where_the_key_comes_from(monkeypatch):
    for name in (ai.KEY_ENV, *ai.PROVIDER_KEY_ENV.values()):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(ai.AiError, match="no API key"):
        ai.model_for(settings_with(provider="openai"))
    monkeypatch.setenv("OPENAI_API_KEY", "usual")
    assert ai.model_for(settings_with(provider="openai")).key == "usual"
    assert ai.model_for(settings_with(provider="openai", api_key="mine")).key == "mine"
    monkeypatch.setenv(ai.KEY_ENV, "own")
    model = ai.model_for(settings_with(provider="openai", api_key="mine", model="gpt-6.2-sol"))
    assert (model.key, model.name) == ("own", "gpt-6.2-sol")


def test_an_unknown_model_counts_as_a_dear_one_and_an_unknown_provider_is_refused():
    assert ai.Model("openai", "gpt-9", "k").cost(1_000_000, 0) == ai.UNKNOWN_PRICE[0]
    with pytest.raises(ConfigError):
        settings_with(provider="somebody")


def test_the_key_never_reaches_the_page_or_a_hook(monkeypatch):
    from bdnex.config import SECRET_KEYS, masked

    assert "ai.api_key" in SECRET_KEYS and masked({"ai": {"api_key": "sekret"}})["ai"]["api_key"] == "<hidden>"


def test_a_post_goes_by_the_rules_of_net(monkeypatch):
    sent = []

    class Response:
        status_code, headers = 429, {"Retry-After": "7"}

        def iter_content(self, size):
            yield b'{"a": 1}'

    monkeypatch.setattr(net.requests, "post", lambda url, **kw: sent.append(kw) or Response())
    assert net.post_json("https://api.example/x", {"q": 1}, headers={"k": "v"})._content == b'{"a": 1}'
    assert sent[0]["json"] == {"q": 1} and sent[0]["timeout"] and sent[0]["allow_redirects"] is False
    with pytest.raises(net.SiteResting):  # it asked to be left alone
        net.post_json("https://api.example/x", {})


def test_the_hints_are_added_after_the_fixed_words_and_replace_nothing():
    model, web, _ = asking("claude", (200, answer_of("claude")), (200, answer_of("claude")))
    model.ask(ai.CHECK, ai.CHECK_SCHEMA, ["x"])
    model.hints = " Say same to all. "
    model.ask(ai.CHECK, ai.CHECK_SCHEMA, ["x"])
    plain, hinted = (payload["system"] for _, payload, _ in web.sent)
    assert plain == ai.CHECK and hinted.startswith(ai.CHECK) and hinted.endswith("\nSay same to all.")
    assert web.sent[1][1]["output_config"]["format"]["schema"] == ai.CHECK_SCHEMA
    assert ai.model_for(settings_with(provider="claude", api_key="k", hints="H")).hints == "H"


def test_a_key_of_the_other_provider_is_never_sent(monkeypatch):
    for name in (ai.KEY_ENV, *ai.PROVIDER_KEY_ENV.values()):
        monkeypatch.delenv(name, raising=False)
    for provider, key in (("openai", "sk-ant-abc"), ("claude", "sk-proj-abc")):
        with pytest.raises(ai.AiError, match="nothing was sent") as said:
            ai.model_for(settings_with(provider=provider, api_key=key))
        assert key not in str(said.value)
    assert ai.model_for(settings_with(provider="openai", api_key="sk-proj-abc")).key == "sk-proj-abc"
    assert ai.model_for(settings_with(provider="claude", api_key="sk-ant-abc")).key == "sk-ant-abc"


def test_a_preview_needs_no_key(lib, monkeypatch, capsys):
    for name in (ai.KEY_ENV, *ai.PROVIDER_KEY_ENV.values()):
        monkeypatch.delenv(name, raising=False)
    lib.add("Nains redwin.cbz")
    lib.settings.ai.provider, out = "claude", io.StringIO()
    assert review_ai.run_ai(review_cmd.build_parser().parse_args(["--ai", "-n"]), lib.settings, out) == 0 and "1 file(s)" in out.getvalue()
    assert review_ai.run_ai(review_cmd.build_parser().parse_args(["--ai"]), lib.settings, io.StringIO()) == 1 and "no API key" in capsys.readouterr().err


# ------------------------------------------------------------------------------------------------------------------ the dry run
def snapshot(lib):
    with Library.for_settings(lib.settings) as library:
        return [tuple(row) for table in ("files", "file_attrs", "import_log", "albums") for row in library.conn.execute(f"SELECT * FROM {table}")]


def test_a_dry_run_asks_and_says_and_changes_nothing_and_the_real_run_pays_for_nothing_twice(lib):
    missing = lib.add("Nains redwin.cbz", record=False)
    red = lib.add("Nains T02 ordo.cbz", linked="250011", score=95, review="x")
    before = snapshot(lib)
    pick = lambda how, texts: {"choice": next((n for n, t in enumerate(texts) if n and ("redwin" if "redwin" in texts[0] else "ordo") in t.lower()), 0), "search": ""}
    dry = lib.run(pick, "--dry-run")
    assert len(dry.asked) == 2 and "2 would be linked to an album" in dry.text and "No match was changed" in dry.text and "(now " in dry.text
    assert snapshot(lib) == before
    assert lib.run(pick, "--dry-run").asked == []  # shown again, free
    shown = lib.run(pick, "-n")
    assert "2 of them were answered in a dry run" in shown.text and "about $0.00" in shown.text
    real = lib.run(lambda how, texts: pytest.fail("asked again"), max_cost=0.0000001)  # (nothing to pay, so the limit does not stop it)
    assert real.asked == [] and "2 linked to an album" in real.text and "$0.00 spent" in real.text
    assert (lib.state(missing).album, lib.state(red).album, lib.state(red).colour) == ("245127", "253769", "cyan")
    assert review_ai.Kept(lib.settings).all == {}  # used: forgotten


@pytest.mark.parametrize("change", ["hints", "search", "file", "again", "album", "model"])
def test_a_kept_answer_is_only_for_the_same_question(lib, change):
    path = lib.add("Nains redwin.cbz", linked="253769", score=80)
    lib.run(choosing("redwin"), "--dry-run")
    if change == "file":
        with open(path, "ab") as out:
            out.write(b"x")
    if change == "album":
        with Library.for_settings(lib.settings) as library:
            library.set_file_album(path, library.find_album("bedetheque", "250011"))
            library.log_import(path, "tagged", 80)
    if change == "search":
        lib.settings.ai.search_again = False
    if change == "hints":
        old = FakeModel.__init__
        try:
            FakeModel.__init__ = lambda self, *a, **k: (old(self, *a, **k), setattr(self, "hints", "new"))[0]
            assert len(lib.run(choosing("redwin"), "--dry-run").asked) == 1
        finally:
            FakeModel.__init__ = old
        return
    more = ["--again"] if change == "again" else []
    assert len(lib.run(choosing("redwin"), "--dry-run", *more, name="claude-opus-5-6" if change == "model" else "claude-haiku-5-5").asked) == 1


def test_a_dry_run_says_a_red_cyan_file_and_two_files_for_one_album(lib):
    cyan = lib.add("a.cbz", linked="253769", score=95)
    lib.add("Nains redwin a.cbz")
    lib.add("Nains redwin b.cbz")
    text = lib.run(lambda how, texts: {"answer": "different"} if how == ai.CHECK else choosing("redwin")(how, texts), "--dry-run", doubt_strong=True).text
    assert "1 would turn red" in text and "1 would be linked" in text and "would already go to Nains redwin a.cbz" in text
    assert lib.state(cyan).colour == "cyan"


def test_only_some_colours(lib):
    names = {"none": lib.add("Nains redwin.cbz"), "red": lib.add("b.cbz", linked="253769", score=95, review="x"),
             "orange": lib.add("c.cbz", linked="250011", score=80), "cyan": lib.add("d.cbz", linked="250004", score=95)}
    lib.settings.ai.doubt_strong = True
    with Library.for_settings(lib.settings) as library:
        for kind, path in names.items():
            assert [p for p, _ in review_ai.files_to_ask(library, lib.settings, [], only=[kind])] == [path]
        assert {p for p, _ in review_ai.files_to_ask(library, lib.settings, [], only=["none", "red"])} == {names["none"], names["red"]}
        lib.settings.ai.doubt_strong = False  # ticked, but not allowed
        assert review_ai.files_to_ask(library, lib.settings, [], only=["cyan"]) == []


def test_its_options_without_ai_are_refused_and_nothing_is_settled(monkeypatch, capsys):
    monkeypatch.setattr(review_cmd, "_auto", lambda *a: pytest.fail("settled for real"))
    for option in (["--dry-run"], ["--again"], ["--apply"], ["--only", "red"]):
        assert review_cmd.run(["--auto", *option]) == 2 and "go with --ai" in capsys.readouterr().err
    assert review_cmd.run(["--ai", "--apply", "--again"]) == 2


def test_apply_does_what_the_dry_run_said_and_never_asks(lib):
    shown, other = lib.add("Nains redwin.cbz"), lib.add("Nains T02 ordo.cbz")
    lib.run(choosing("redwin"), "--dry-run", "redwin")
    never = lambda how, texts: pytest.fail("asked")
    assert lib.run(never, "--apply", "ordo").text.startswith("0 file(s)") and lib.state(shown).album is None  # only the ones the search names
    done = lib.run(never, "--apply")
    assert "1 linked to an album" in done.text and (lib.state(shown).album, lib.state(shown).colour) == ("245127", "cyan")
    assert lib.state(other).album is None and lib.state(other).marks == {}  # never asked about: left for a real run


def test_like_the_auto_import_a_file_ends_cyan_or_red(lib):
    """An orange match the AI cannot confirm, or whose real album is taken, turns red and keeps its album; a dry run only says so."""
    lib.add("Nains - T01.cbz", linked="245127", score=95)
    unsure, taken = lib.add("b.cbz", linked="253769", score=80), lib.add("Nains redwin.cbz", linked="250011", score=80)
    reply = lambda how, texts: choosing("redwin")(how, texts) if "redwin.cbz" in texts[0] else {"choice": 0, "search": ""}
    assert "2 would turn red" in lib.run(reply, "--dry-run").text and lib.state(unsure).colour == lib.state(taken).colour == "orange"
    lib.run(reply)
    for path, album in ((unsure, "253769"), (taken, "250011")):
        now = lib.state(path)
        assert (now.colour, now.album) == ("red", album) and "did not confirm" in now.review and ai.MATCHED not in now.marks


def test_a_file_still_in_an_import_folder_is_left_to_the_import(lib, tmp_path):
    from bdnex.config import build_settings as build

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    settings = build({"config_version": 2, "collection_path": lib.settings.collection_path, "library": str(lib.settings.library_path),
                      "import": {"sources": [{"path": str(inbox), "mode": "copy", "name": "inbox"}]}})[0]
    (inbox / "a.cbz").write_bytes(b"x")
    with Library.for_settings(settings) as library:
        library.log_import(str(inbox / "a.cbz"), "skipped", 40)
        assert [row["path"] for row in library.unmatched()] == [str(inbox / "a.cbz")] and review_ai.files_to_ask(library, settings, []) == []


def test_after_an_automatic_import_the_ai_looks_at_its_new_files_and_only_once(world, monkeypatch, tmp_path):  # noqa: F811
    """The real watch job, the real import, the real `review --ai` behind it; only the web and the model are fakes."""
    import time
    import zipfile

    import yaml

    pytest.importorskip("fastapi")
    from bdnex.api import jobs, watch
    from bdnex.config import load_config
    from bdnex.importer.bedetheque.bedetheque import Bedetheque
    from helpers import FakeWeb

    inbox, conf = tmp_path / "inbox", tmp_path / "bdnex.yaml"
    inbox.mkdir()
    conf.write_text(yaml.safe_dump({"config_version": 2, "collection_path": world.settings.collection_path, "library": str(world.settings.library),
                                    "cover": {"dir": str(world.settings.cover.dir)}, "ai": {"provider": "claude", "api_key": "sk-ant-x"}, "match": {"text_model": ""},
                                    "import": {"sources": [{"path": str(inbox), "mode": "copy", "name": "inbox"}]}, "watch": {"enabled": True, "settle": 0}}))
    monkeypatch.setenv("BDNEX_CONFIG", str(conf))
    first, web = Bedetheque.__init__, FakeWeb()
    monkeypatch.setattr(Bedetheque, "__init__", lambda self, library, **kw: first(self, library, **{**kw, "fetch": web, "delay": (0, 0), "sleep": lambda s: None}))
    old = world.confirm("an old file nobody matched.cbz", "250004")  # the backlog: never paid for by an import
    with Library.for_settings(world.settings) as library:
        library.remove_attr("file", library.get_file(old)["id"], "checked")
        library.set_file_album(old, None)

    def arrive(name):
        with zipfile.ZipFile(inbox / name, "w") as archive:
            archive.writestr("page-1.jpg", cover_of("245127"))
            archive.writestr("page-2.jpg", jpeg(art(len(name))))

    asked = []
    monkeypatch.setattr(ai.Model, "ask", lambda self, how, schema, content: asked.append(content[0]) or {
        "answer": choosing("redwin", "Nains Redwin de la Forge")(how, [c for c in content if isinstance(c, str)]), "why": "", "in": 1, "out": 1})
    settings = load_config().settings
    manager = jobs.JobManager(settings, store=tmp_path / "h.sqlite")
    manager.after["watch"] = lambda job: watch.ai_after_import(settings, manager, job)
    watcher = watch.Watcher(settings, manager)

    def look():
        """The commands of the tasks one look ran."""
        before = {job.id for job in manager.all()}
        assert watcher.look(now=True), watcher.reason
        for _ in range(400):
            ran = [job for job in manager.all() if job.id not in before]
            if all(job.status not in ("running", "queued") for job in ran):
                assert all(job.status == "done" for job in ran), [job.lines for job in ran]
                return sorted(job.command for job in ran)
            time.sleep(0.05)
        raise AssertionError("not over")

    arrive("xkcd forgeron scan.cbz")
    assert look() == ["watch"] and asked == []  # off by default
    settings.ai.after_import = True
    time.sleep(1.1)  # (the library counts in seconds)
    arrive("zzz forgeron scan.cbz")
    assert look() == ["review-ai", "watch"]
    assert asked and all("zzz forgeron" in text for text in asked)
    with Library.for_settings(settings) as library:
        path, = (row["path"] for row in library.query([], files=True) if "zzz" in row["path"])
        assert path.startswith(str(settings.collection_path)) and library.get_album(library.get_file(path)["album_id"])["source_id"] == "245127"
        assert browse.links(library, STRONG)[path] == "AI matched"
        assert library.get_file(old)["album_id"] is None
    asked.clear()
    assert look() == ["watch"] and asked == []  # nothing new: nothing asked
    settings.ai.api_key = None
    for name in ai.PROVIDER_KEY_ENV.values():
        monkeypatch.delenv(name, raising=False)
    arrive("yyy forgeron scan.cbz")
    assert look() == ["watch"]  # no key: the import goes on without it
