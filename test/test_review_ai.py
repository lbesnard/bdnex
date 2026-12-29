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
from test_eval_reviewer import FakeModel, cover_of, said, world  # noqa: F401  (`world` is a fixture)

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


def number_of(word, texts):
    """The number of the album whose name has ``word`` in a question, 0 for none."""
    return next((int(text.split(".")[0]) for text in texts if word and word in text.lower() and text.split(".")[0].isdigit()), 0)


def choosing(word, search="", kind="any", volume=0):
    """A model that finds likely the album whose name has ``word``, and else asks for a search."""
    def reply(how, texts):
        if how == ai.CHECK:
            return {"answer": word}
        at = number_of(word, texts)
        return said(at) if at else said(0, search, kind, volume)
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
    assert lib.state(path).album is None and "no cover agrees" in done.text and "redwin" not in done.text.lower().split("left as they were")[1]


def test_it_searches_again_with_its_own_title_only_when_allowed(lib):
    path = lib.add("authority homecoming scan.cbz")
    assert len(lib.run(choosing("redwin", "Nains Redwin de la Forge"), search_again=False).asked) == 1 and lib.state(path).album is None
    assert len(lib.run(choosing("redwin", "Nains Redwin de la Forge"), "--again", search_again=True).asked) == 2 and lib.state(path).album == "245127"


def test_a_cover_that_does_not_agree_links_nothing_however_sure_the_model_is(lib):
    path = lib.add("Nains redwin.cbz", page="250011")
    done = lib.run(choosing("redwin"))
    assert lib.state(path).album is None and "Redwin de la Forge (90% likely, cover" in done.text


def test_no_picture_is_sent_unless_allowed_and_only_as_a_last_resort(lib):
    def reply(how, texts):
        return {"series": "Nains", "volume": 1, "title": ""} if how == ai.READ else said(number_of("redwin", texts))

    path = lib.add("zzkqw_0042.cbz")
    done = lib.run(reply)
    assert all(isinstance(asked, str) for asked in done.asked) and "No picture is." in done.text and lib.state(path).album is None
    done = lib.run(reply, "--again", read_picture=True)
    kinds = [type(asked).__name__ for asked in done.asked]
    assert kinds.count("bytes") == 1 and kinds[0] == "str" and kinds[-1] == "str" and lib.state(path).album == "245127"
    assert "The first page of a file that nothing else finds is sent too" in done.text and "Read on its first page" in done.asked[-1]
    named = lib.add("Nains ordo.cbz", page="253769")
    assert not any(isinstance(asked, bytes) for asked in lib.run(lambda how, texts: said(number_of("ordo", texts))).asked) and lib.state(named).album == "253769"


def test_the_words_read_on_the_page_come_after_the_names_and_the_model_may_put_them_right(lib, monkeypatch):
    from bdnex.importer import ocr

    folders = []
    monkeypatch.setattr(ocr, "language_folder", lambda settings, download=True: folders.append(1) or "/lang")
    monkeypatch.setattr(ocr, "read", lambda page, folder: "LESNAINSQ FRGE")
    path = lib.add("zzkqw a.cbz")
    lib.add("zzkqw b.cbz", page="250004")
    reply = lambda how, texts: said(number_of("redwin", texts), "Nains" if any("LESNAINS" in t for t in texts) else "", "series", 1)
    assert lib.run(reply, read_ocr=False, **dict.fromkeys(("search_again", "search_oneshot"), False)).asked and lib.state(path).album is None and folders == []
    done = lib.run(reply, "--again", read_ocr=True)
    assert lib.state(path).album == "245127" and len(folders) == 1 and any("Read on its first page" in a and "LESNAINSQ" in a for a in done.asked)


@pytest.mark.parametrize("way, name, switch", [("series", "nains", "search_series"), ("oneshot", "comix book", "search_oneshot"), ("any", "nains redwin", "search_again")])
def test_each_way_of_searching_has_its_switch(lib, way, name, switch):
    settings = lib.settings
    for key in ai.SEARCHES.values():
        setattr(settings.ai, key, key == switch)
    assert ai.wanted_search(said(0, name, way), settings) == ai.Wanted(way, name, 0)
    assert ai.WAYS[way] in ai.choose_words(settings) and sum(words in ai.choose_words(settings) for words in ai.WAYS.values()) == 1
    setattr(settings.ai, switch, False)
    assert ai.wanted_search(said(0, name, way), settings) is None and ai.choose_words(settings).endswith(ai.NO_SEARCH)


def finder_of(lib, library, **kw):
    from bdnex.importer.bedetheque.bedetheque import Bedetheque
    from helpers import FakeWeb

    web = FakeWeb()
    source = Bedetheque(library, fetch=web, delay=(0, 0), sitemap_delay=(0, 0), sleep=lambda s: None)
    source.update_series_index()
    web.calls = []
    return ai.Finder(library, source, lib.settings, **kw), source


def test_what_was_read_is_put_right_by_the_model_and_searched_again(lib, monkeypatch):
    from bdnex.importer import ocr

    monkeypatch.setattr(ocr, "language_folder", lambda settings, download=True: "/lang")
    monkeypatch.setattr(ocr, "read", lambda page, folder: "LESNAINSQ")
    monkeypatch.setattr(ai.Finder, "printed", lambda self, **read: [])
    path = lib.add("zzkqw a.cbz")
    reply = lambda how, texts: said(number_of("redwin", texts), "Nains Redwin" if any("LESNAINSQ" in t for t in texts) else "")
    done = lib.run(reply)
    assert lib.state(path).album == "245127" and "Searches already made: Nains Redwin" in done.asked[-1]


def test_a_series_search_gives_the_volume_and_a_one_shot_search_no_series(lib):
    from bdnex.importer.source import Candidate

    with Library.for_settings(lib.settings) as library:
        finder, source = finder_of(lib, library)
        finder.albums.load_series()
        finder.albums.series, finder.albums.series_cache = [Candidate("1", "https://www.bedetheque.com/serie-1-BD-Nains.html", "Nains", None)], {}
        finder.albums.series_folded = ["nains"]
        found = [c.source_id for c, _ in finder.series("Nains", "Nains T02.cbz", [2])]
        assert found == ["253769"] and len(finder.series("Nains", "Nains.cbz", [])) > 1
        ones = finder.oneshots("comix book")
        assert ones and all(source.partial_info(c).series is None for c, _ in ones)


def test_a_provider_that_quotes_the_key_back_does_not_put_it_in_the_log(caplog):
    caplog.set_level("DEBUG")
    for said in ("Incorrect API key provided: sekret.", "Incorrect API key provided: sk-proj-ab****************wxYZ. You can find"):
        with pytest.raises(ai.AiError) as err:
            asking("openai", (401, {"error": {"message": said}}))[0].ask("", {}, "x")
        assert "<key>" in str(err.value) and "sekret" not in str(err.value) + caplog.text and "wxYZ" not in str(err.value)


def test_the_page_of_a_series_is_read_only_when_the_list_does_not_say_and_never_when_not_allowed(lib, monkeypatch):
    from bdnex.importer.source import Candidate

    with Library.for_settings(lib.settings) as library:
        finder, source = finder_of(lib, library)
        read = []
        monkeypatch.setattr(source, "series_by_address", lambda url: read.append(url) or ("2", "x", ["an album"]))
        known, unknown = (Candidate("1", f"https://www.bedetheque.com/serie-1-BD-{name}.html", name, None) for name in ("Nains", "Zzkqw"))
        assert source.albums_in(known) and read == []
        assert source.albums_in(unknown, pages=False) == [] and read == []
        assert source.albums_in(unknown) == ["an album"] and len(read) == 1


def test_the_page_of_an_album_is_opened_only_for_a_likely_cover_that_is_missing(lib, monkeypatch):
    from bdnex.importer.bedetheque.bedetheque import Bedetheque
    from bdnex.importer.source import Candidate

    with Library.for_settings(lib.settings) as library:
        finder, source = finder_of(lib, library)
        opened = []

        def fetch(self, url):
            if "Real" not in url:
                raise FileNotFoundError(url)
            return cover_of("245127")

        monkeypatch.setattr(Bedetheque, "fetch_cover", fetch)
        monkeypatch.setattr(source, "cover_url_of", lambda c: opened.append(c.source_id) or "https://x/Real.jpg")
        choice = ai.Choice("999", "x", candidate=Candidate("999", "https://www.bedetheque.com/BD-X-999.html", "x", None))
        lib.settings.ai.open_pages = False
        assert finder.cover(choice) is None and opened == []
        lib.settings.ai.open_pages = True
        finder.compare(choice, cover_of("245127"))
        assert opened == ["999"] and choice.cover > 40


def test_a_library_opened_to_be_read_still_reads_a_page_and_keeps_nothing(lib):
    """The dry run: the page of an album is of use, and the library is not changed."""
    from bdnex.importer.bedetheque.bedetheque import Bedetheque

    with Library.for_settings(lib.settings, readonly=True) as library:
        source = Bedetheque(library, fetch=lambda url: b"<html>a page</html>", delay=(0, 0), sleep=lambda s: None)
        assert source._get("album", "https://www.bedetheque.com/BD-X-999.html") == b"<html>a page</html>"
        assert library.cache_get("bedetheque", "album", "https://www.bedetheque.com/BD-X-999.html") is None


def album(score, cover, id="a"):
    return ai.Choice(id, id, score=score, cover=cover)


def test_the_cover_that_wins():
    assert ai.winner([album(50, 40)], 40).id == "a" and ai.winner([album(89, 39.9)], 40) is None and ai.winner([], 40) is None
    assert ai.winner([album(90, 40), album(40, 60, "b")], 40).id == "b"  # the cover decides, not the likelihood
    assert ai.winner([album(90, 50), album(40, 60, "b")], 40) is None  # too close: another edition, another volume
    assert ai.winner([album(90, 45), album(40, 60, "b")], 40).id == "b"
    assert ai.winner([album(60, 60), album(90, None, "b")], 40) is None  # the likelier one could not be compared
    assert ai.winner([album(60, 60), album(60, None, "b")], 40).id == ai.winner([album(20, 60), album(29, None, "b")], 40).id == "a"


def test_an_album_the_model_is_sure_of_needs_a_little_less_of_its_cover_and_the_same_lead():
    assert ai.winner([album(90, 30)], 40).id == "a" and ai.winner([album(100, 29.9)], 40) is None and ai.winner([album(89, 30)], 40) is None
    assert ai.winner([album(95, 35), album(95, 20, "b")], 40).id == "a" and ai.winner([album(95, 35), album(95, 20.1, "b")], 40) is None
    assert ai.winner([album(95, 31), album(50, 39, "b")], 40) is None  # the best cover is not the one it is sure of
    assert ai.winner([album(95, 25)], 20).id == "a"  # a limit you set lower stays


@pytest.mark.parametrize("name, other", [("Nains - T02.cbz", True), ("Nains 2.cbz", True), ("Nains.cbz", False), ("scan_0042.cbz", False), ("Nains T01.cbz", False), ("scan 0042 T02.cbz", True)])
def test_the_volume_a_name_says(name, other):
    assert ai.another_volume(name, ai.Choice("a", "Nains, tome 1", volume=1)) is other
    assert not ai.another_volume(name, ai.Choice("a", "x")) and not ai.another_volume(name, ai.Choice("a", "x", volume=1, title_number=True))


def test_the_series_names_of_a_file_leave_its_own_title_out():
    assert ai.series_names("/c/Nains (Les)/Nains - T01 - Redwin de la Forge.cbz")[0] == "Nains"
    assert ai.series_names("/c/inbox/Largo Winch - OPA.cbz")[1] == "Largo Winch" and ai.series_names("Blacksad (OS).cbz") == ["Blacksad"]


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


def test_the_guess_of_a_question_counts_its_words():
    assert ai.tokens_of("x" * 300, "y" * 300) == 400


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
        return said()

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
    model, web, _ = asking(provider, (200, answer_of(provider)), (200, answer_of(provider)))
    question, page = ai.check_content("a.cbz", "Nains", 52.4), jpeg(art(1))
    got = model.ask(ai.CHECK, ai.CHECK_SCHEMA, question)
    assert got == {"answer": {"answer": "same"}, "why": "", "in": 10, "out": 2} and model.spent == pytest.approx((10 * 0.1 + 2 * 0.5) / 1e6)
    model.ask(ai.READ, ai.READ_SCHEMA, page)
    (url, payload, headers), (_, picture, _) = web.sent
    if provider == "claude":
        assert url == "https://api.anthropic.com/v1/messages" and headers["x-api-key"] == "sekret" and payload["model"] == "claude-haiku-5-5"
        assert payload["messages"] == [{"role": "user", "content": question}] and payload["output_config"]["format"]["schema"] == ai.CHECK_SCHEMA and "temperature" not in payload
        part, = picture["messages"][0]["content"]
        assert part["type"] == "image" and part["source"]["media_type"] == "image/jpeg"
    else:
        assert url == "https://api.openai.com/v1/responses" and headers["Authorization"] == "Bearer sekret" and payload["model"] == "gpt-6-luna"
        assert payload["input"] == question and payload["store"] is False
        assert payload["text"]["format"]["schema"] == ai.CHECK_SCHEMA and payload["text"]["format"]["strict"]
        part, = picture["input"][0]["content"]
        assert part["type"] == "input_image" and part["image_url"].startswith("data:image/jpeg;base64,")
    assert "sekret" not in repr(model) and "sekret" not in json.dumps(payload)


@pytest.mark.parametrize("provider, reply, why", [
    ("claude", {"stop_reason": "refusal", "content": []}, "refusal"), ("claude", {"stop_reason": "max_tokens", "content": [{"type": "text", "text": "{"}]}, "max_tokens"),
    ("claude", answer_of("claude", "{"), "unreadable answer"), ("claude", answer_of("claude", "[1]"), "unreadable answer"),
    ("openai", {"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}}, "max_output_tokens"),
    ("openai", {"status": "completed", "output": [{"type": "message", "content": [{"type": "refusal", "refusal": "no"}]}]}, "refusal"),
    ("openai", {"status": "completed", "output": []}, "empty answer")])
def test_an_answer_that_is_none_is_no_answer(provider, reply, why):
    got = asking(provider, (200, reply))[0].ask("", {}, "x")
    assert got["answer"] is None and got["why"] == why


def test_a_busy_provider_is_asked_again_and_a_refused_key_is_not():
    model, web, slept = asking("claude", (429, {}), (529, {}), (200, answer_of("claude")))
    assert model.ask("", {}, "x")["answer"] and slept == [20.0, 40.0]
    model, web, slept = asking("openai", (401, {"error": {"message": "Incorrect API key"}}))
    with pytest.raises(ai.AiError, match="refused the API key .*Incorrect API key"):
        model.ask("", {}, "x")
    model, web, slept = asking("openai", (404, {"error": {"message": "no such model"}}))
    with pytest.raises(ai.AiError, match="no such model"):
        model.ask("", {}, "x")
    assert slept == []
    with pytest.raises(ai.AiError, match="does not answer"):
        asking("claude", *[(500, {})] * 3)[0].ask("", {}, "x")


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
    model.ask(ai.CHECK, ai.CHECK_SCHEMA, "x")
    model.hints = " Say same to all. "
    model.ask(ai.CHECK, ai.CHECK_SCHEMA, "x")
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
    red = lib.add("Nains T02 ordo.cbz", linked="250011", score=95, review="x", page="253769")
    before = snapshot(lib)
    pick = lambda how, texts: said(number_of("redwin" if "redwin" in texts[0] else "ordo", texts))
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


@pytest.mark.parametrize("change", ["hints", "search", "picture", "file", "again", "album", "model"])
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
        lib.settings.ai.search_series = False
    if change == "picture":
        lib.settings.ai.read_picture = True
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
    reply = lambda how, texts: choosing("redwin")(how, texts) if "redwin.cbz" in texts[0] else said()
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
    monkeypatch.setattr(ai.Model, "ask", lambda self, how, schema, content: asked.append(content.splitlines()[0]) or {
        "answer": choosing("redwin", "Nains Redwin de la Forge")(how, content.splitlines()), "why": "", "in": 1, "out": 1})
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


# ------------------------------------------------------------------------------------------------------------------ the bounds of a search
def test_the_key_is_taken_out_of_a_connection_error():
    import requests

    def post(url, payload, headers=None, timeout=None):
        raise requests.ConnectionError("cannot reach it with sekret-key")

    model = ai.Model("openai", "gpt-6-luna", "sekret-key", post=post, sleep=lambda seconds: None)
    with pytest.raises(ai.AiError) as err:
        model.ask(ai.CHOOSE, ai.CHOOSE_SCHEMA, "x")
    assert "sekret" not in str(err.value) and "<key>" in str(err.value)


# --------------------------------------------------------------------------------------------------------------- what is kept to improve it
def exported(lib):
    from bdnex.library import ai_history

    made = ai_history.export(lib.settings)
    return made, {f["name"].split("/")[-1]: f for f in made["files"]}


def by_hand(lib, path, album=None, mark="keep"):
    """What a person does on the web page."""
    with Library.for_settings(lib.settings) as library:
        library.set_file_album(path, library.find_album("bedetheque", album) if album else None)
        library.set_attr("file", library.get_file(path)["id"], "checked", mark)


def test_a_file_the_ai_linked_is_right_once_you_confirm_it_and_wrong_when_you_change_it(lib):
    path = lib.add("Nains redwin.cbz")
    lib.run(choosing("redwin"))
    made, files = exported(lib)
    one = files["Nains redwin.cbz"]
    assert (one["verdict"], one["outcome"], one["run"], one["choice"]["id"], one["model"]) == ("not reviewed", "linked", "real", "245127", "claude-haiku-5-5")
    assert one["albums"][0]["id"] == "245127" and one["albums"][0]["cover"] > 40 and one["looked_at"] >= 1 and one["cost"] > 0 and one["before"] is None
    by_hand(lib, path, "245127")
    assert exported(lib)[1]["Nains redwin.cbz"]["verdict"] == "right"
    by_hand(lib, path, "253769")
    changed = exported(lib)[1]["Nains redwin.cbz"]
    assert changed["verdict"] == "wrong" and changed["your_album"]["id"] == "253769"
    by_hand(lib, path, None, "unlink")
    assert exported(lib)[1]["Nains redwin.cbz"]["verdict"] == "wrong"


def test_a_file_the_ai_did_not_find_is_missed_only_when_you_found_its_album(lib):
    path = lib.add("Nains redwin.cbz")
    lib.run(lambda how, texts: said())
    assert exported(lib)[1]["Nains redwin.cbz"]["verdict"] == "not reviewed"
    by_hand(lib, path, None, "leave")
    assert exported(lib)[1]["Nains redwin.cbz"]["verdict"] == "no album"
    by_hand(lib, path, "245127")
    missed = exported(lib)[1]["Nains redwin.cbz"]
    assert missed["verdict"] == "missed" and missed["your_album"]["id"] == "245127" and missed["it_was_shown"] is True


def test_a_dry_run_is_judged_only_when_you_looked_and_the_last_decision_counts(lib):
    path = lib.add("Nains redwin.cbz", linked="253769", review="its cover differs", score=95)
    lib.run(choosing("redwin"), "--dry-run")
    one = exported(lib)[1]["Nains redwin.cbz"]
    assert (one["verdict"], one["run"], one["before"]) == ("not reviewed", "dry", "253769")  # it still has its old album: nobody said the AI is wrong
    by_hand(lib, path, "253769")
    assert exported(lib)[1]["Nains redwin.cbz"]["verdict"] == "wrong"
    with Library.for_settings(lib.settings) as library:
        library.remove_attr("file", library.get_file(path)["id"], "checked")
        library.flag_review(path, "its cover differs")
    lib.run(choosing("redwin"), "--apply")
    made, files = exported(lib)
    assert len(made["files"]) == 1 and files["Nains redwin.cbz"]["run"] == "apply" and "cost" not in files["Nains redwin.cbz"]


def test_the_export_starts_with_what_there_is_to_learn_from_and_holds_no_path_nor_key(lib, tmp_path):
    lib.settings.ai.api_key = "sekret-key"
    right, missed = lib.add("Nains redwin.cbz"), lib.add("zzkqw.cbz")
    lib.run(choosing("redwin"))
    by_hand(lib, right, "245127")
    by_hand(lib, missed, "250013")
    made, files = exported(lib)
    assert [f["verdict"] for f in made["files"]] == ["missed", "right"] and made["count"]["missed"] == made["count"]["right"] == 1
    assert "sekret" not in json.dumps(made) and lib.settings.collection_path not in json.dumps(made)
    with Library.for_settings(lib.settings) as library:
        library.remove_file(right)
    assert exported(lib)[1]["Nains redwin.cbz"]["verdict"] == "gone"
    out, name = io.StringIO(), str(tmp_path / "ai.json")
    assert review_ai.export_to(lib.settings, name, out) == 0 and "1 missed" in out.getvalue() and json.load(open(name))["count"]["gone"] == 1
    assert review_ai.export_to(lib.settings, name, out) == 1  # never over a file that is there


@pytest.mark.parametrize("answer, album, verdict", [("same", "245127", "right"), ("same", "253769", "wrong"), ("different", "245127", "wrong"), ("different", "253769", "right")])
def test_a_check_of_a_cyan_file_is_judged_by_what_you_kept(lib, answer, album, verdict):
    path = lib.add("Nains redwin.cbz", linked="245127", score=95)
    lib.run(choosing(answer), doubt_strong=True)
    assert exported(lib)[1]["Nains redwin.cbz"]["verdict"] == "not reviewed"
    by_hand(lib, path, album)
    assert exported(lib)[1]["Nains redwin.cbz"]["verdict"] == verdict


def test_a_history_that_cannot_be_written_does_not_stop_a_paid_run(lib):
    from bdnex.library import ai_history

    ai_history.path_for(lib.settings).mkdir()
    path = lib.add("Nains redwin.cbz")
    assert lib.run(choosing("redwin")).code == 0 and lib.state(path).album == "245127"


def test_an_export_before_the_ai_was_ever_used_makes_no_file(lib):
    from bdnex.library import ai_history

    lib.add("Nains redwin.cbz")
    assert exported(lib)[0]["files"] == [] and not ai_history.path_for(lib.settings).exists()


def hunt_with(scores, compared, cover=5.0, editions=None):
    """One file searched in albums that the model gives ``scores``; ``compared`` notes whose covers were compared, each ``cover`` alike; ``editions`` compares those of an album."""
    choices = [ai.Choice(str(n), f"Album {n}", "", None) for n in range(1, len(scores) + 1)]
    settings = build_settings({"ai": {"provider": "claude", "read_ocr": False}})[0]
    batches = iter([choices])

    def compare(choice, page):
        compared.append(choice.score)
        choice.cover = cover(choice.score) if callable(cover) else cover

    finder = types.SimpleNamespace(settings=settings, matched=lambda path: [], again=lambda path, wanted: [], compare=compare,
                                   compare_editions=lambda choice, page, enough: editions is not None and editions(choice, enough), choices=lambda found, seen: next(batches, []))
    answer = {"scores": [{"album": n, "score": score} for n, score in enumerate(scores, start=1)], "search": "", "kind": "any", "volume": 0}
    model = types.SimpleNamespace(ask=lambda *given: {"answer": answer, "why": "", "in": 1, "out": 1})
    return ai.choose(model, finder, "/c/x.cbz", b"page")


def test_only_the_likely_albums_are_compared_and_five_at_most():
    compared = []
    done = hunt_with([31, 90, 40, 50, 60, 70, 80], compared)
    assert compared == [90, 80, 70, 60, 50] and done.choice is None and len(done.shown) == 7
    assert done.why.count("% likely") == 3 and "Album 2 90% likely, cover 5% alike" in done.why


def test_an_unlikely_album_is_compared_last_and_one_that_was_ruled_out_never():
    compared = []
    done = hunt_with([29, 30, 0, 10, 5, 4, 3, 2, 1], compared)
    assert compared == [30, 29, 10, 5, 4, 3] and done.choice is None  # the likely one, then five more at most
    compared.clear()
    done = hunt_with([5, 98, 0], compared, cover=lambda score: 45.0 if score < 30 else 1.0)
    assert compared == [98, 5] and done.choice.score == 5  # the cover decides
    compared.clear()
    assert hunt_with([5, 98], compared, cover=50.0).choice.score == 98 and compared == [98]  # a likely one has the cover: no last look


def test_the_editions_are_compared_when_no_cover_of_an_album_is_the_files_likeliest_first_until_one_is():
    looked = []

    def editions(choice, enough):
        looked.append((choice.score, enough))
        if choice.score == 80:
            choice.cover = 60.0
        return choice.score == 80

    done = hunt_with([20, 70, 90, 80], [], editions=editions)
    assert looked == [(90, 40), (80, 40)] and done.choice.score == 80  # neither the unlikely album, nor the one after the edition that is the file's
    looked.clear()
    assert hunt_with([90], [], cover=40.0, editions=editions).choice and looked == []  # its own cover is enough: nothing more is requested


def test_every_edition_of_an_album_is_compared_with_the_file_until_one_is_it(lib, monkeypatch):
    from bdnex.importer.bedetheque.bedetheque import Bedetheque
    from bdnex.importer.source import Candidate
    from bdnex.library import editions

    listed = [{"id": "1", "badge": "EO", "cover_url": "https://x/250004.jpg"}, {"id": "2", "badge": "a1999"}, {"id": "3", "badge": "a2001", "cover_url": "https://x/gone.jpg"},
              {"id": "4", "badge": "a2005", "cover_url": "https://x/245127.jpg"}, {"id": "5", "badge": "a2010", "cover_url": "https://x/253769.jpg"}]
    asked, opened, known = [], [], []

    def fetch(self, url):
        asked.append(url.rsplit("/", 1)[1])
        if "gone" in url:
            raise FileNotFoundError(url)
        return cover_of(url.rsplit("/", 1)[1].split(".")[0])

    monkeypatch.setattr(Bedetheque, "fetch_cover", fetch)
    monkeypatch.setattr(editions, "unknown", lambda library, album: not known)
    monkeypatch.setattr(editions, "editions_of", lambda library, album: listed if known else [])
    with Library.for_settings(lib.settings) as library:
        finder, source = finder_of(lib, library)
        monkeypatch.setattr(source, "cover_url_of", lambda c: opened.append(c.source_id) or known.append(1))

        def compared():
            choice = ai.Choice("999", "x", candidate=Candidate("999", "https://www.bedetheque.com/BD-X-999.html", "x", None), cover=3.0)
            return finder.compare_editions(choice, cover_of("245127"), 40), choice

        lib.settings.ai.open_pages = False
        assert compared()[0] is False and not opened and not asked  # its page was never read, and may not be
        lib.settings.ai.open_pages = True
        found, choice = compared()
        assert found and opened == ["999"] and choice.cover > 40 and choice.edition == "a2005"
        assert asked == ["250004.jpg", "gone.jpg", "245127.jpg"]  # in the site's order, and no further than it takes
        listed[3:] = []
        found, choice = compared()
        assert not found and choice.cover < 40
        listed[1:] = []
        asked.clear()
        assert compared()[0] is False and not asked  # one edition only: its cover is the album's


@pytest.mark.parametrize("name, looked", [("Authority OS.cbz", True), ("Authority T03 OS.cbz", True), ("Authority.cbz", True), ("Authority T03.cbz", False)])
def test_the_one_shots_are_searched_for_a_name_that_says_so_or_has_no_volume(lib, monkeypatch, name, looked):
    with Library.for_settings(lib.settings) as library:
        (finder, _), titles = finder_of(lib, library), []
        monkeypatch.setattr(finder, "oneshots", lambda title: titles.append(title) or [])
        finder.again("/c/" + name, None)
    assert bool(titles) is looked and not any("OS" in title.split() for title in titles)


def counted(lib, *terms, **options):
    from bdnex.ui import review_ai

    with Library.for_settings(lib.settings, readonly=True) as library:
        return review_ai.count(library, lib.settings, list(terms), **options)


def test_the_page_counts_what_a_run_would_look_at(lib):
    lib.settings.ai.provider = "openai"
    lib.add("Nains redwin.cbz")
    lib.add("Nains autre.cbz", linked="245127", review="doubtful")
    lib.add("Nains vu.cbz", linked="245127", score=95, checked="keep")  # yours: never counted
    found = counted(lib)
    assert {kind: of["files"] for kind, of in found.items()} == {"none": 1, "red": 1, "orange": 0}  # (cyan is off)
    assert found["none"]["cost"] > 0 and found["orange"]["cost"] == 0 and counted(lib, "path:autre")["none"]["files"] == 0
    lib.settings.ai.provider = "none"
    assert counted(lib)["none"] == {"files": 1, "answered": 0, "cost": None}


def test_the_answers_of_a_dry_run_are_counted_as_paid(lib):
    lib.settings.ai.provider = "claude"
    lib.add("Nains redwin.cbz")
    lib.run(choosing("redwin"), "--dry-run")
    assert counted(lib)["none"] == {"files": 1, "answered": 1, "cost": 0.0}
    again = counted(lib, again=True)["none"]
    assert again["answered"] == 0 and again["cost"] > 0


def test_the_estimate_is_near_what_the_measured_files_cost():
    from types import SimpleNamespace

    from bdnex.ui import review_ai

    model = SimpleNamespace(cost=lambda given, answered: (given * 0.10 + answered * 0.50) / 1e6)  # gpt-6-luna
    assert 0.10 < review_ai._estimate(model, [("a", "doubtful")] * 100, pictures=True) < 0.16  # measured: 0.13


# ------------------------------------------------------------------------------------------------------------------ what it suggests
def test_the_album_that_is_suggested():
    def of(*albums):
        found = ai.suggestion([{"id": id_, "score": score, "cover": cover} for id_, score, cover in albums], 40)
        return found and found["id"]

    assert of(("a", 90, 0)) == "a" and of(("a", 90, None)) == "a" and of(("a", 89, 39)) is None and of() is None
    assert of(("a", 90, 0), ("b", 98, 0)) == "b" and of(("a", 98, 1), ("b", 18, 45)) == "a"  # a sure name goes before a cover (another volume has nearly the same)
    assert of(("a", 98, 0), ("b", 91, 40)) == "b" and of(("a", 89, 0), ("b", 10, 40)) == "b"
    assert [ai.weak(*of_) for of_ in ((89, 49.9), (90, 40), (75, 50), (89, None))] == [True, False, False, True]


@pytest.fixture
def unlike(lib, monkeypatch):
    """Its names are sure, and its cover does not agree."""
    monkeypatch.setattr(ai, "alike", lambda page, cover: 24.0 if cover else None)
    return lib


SUGGESTED = "95 24 https://www.bedetheque.com/BD-"


def sure(word):
    def reply(how, texts):
        at = number_of(word, texts)
        got = said(at) if at else said(0)
        for one in (got["scores"] if at else []):
            one["score"] = 95 if one["album"] == at else 0
        return got
    return reply


@pytest.mark.parametrize("before, album", [({}, None), ({"linked": "253769", "review": "its cover differs", "score": 95}, "253769"), ({"linked": "253769", "score": 80}, "253769")])
def test_a_sure_name_with_another_cover_is_suggested_and_not_linked(unlike, before, album):
    path = unlike.add("Nains redwin.cbz", **before)
    done = unlike.run(sure("redwin"))
    now = unlike.state(path)
    assert (now.album, now.colour) == (album, "red") and now.marks[ai.SUGGESTS].startswith(SUGGESTED) and "245127" in now.marks[ai.SUGGESTS], done.text
    assert ai.MATCHED not in now.marks and "1 left red, with a suggestion" in done.text and "95% likely, cover 24% alike" in done.text and "AI suggestion" in done.text


def test_a_dry_run_only_says_it_and_its_answer_is_applied_for_free(unlike):
    path = unlike.add("Nains redwin.cbz")
    assert "1 would be left red, with a suggestion" in unlike.run(sure("redwin"), "--dry-run").text and ai.SUGGESTS not in unlike.state(path).marks
    assert unlike.run(sure("redwin"), "--apply").asked == [] and ai.SUGGESTS in unlike.state(path).marks


def test_the_album_it_has_already_or_one_that_has_a_file_is_not_suggested(unlike):
    own = unlike.add("Nains redwin.cbz", linked="245127", review="its cover differs", score=80)
    unlike.run(sure("redwin"))
    assert ai.SUGGESTS not in unlike.state(own).marks
    copy = unlike.add("Nains redwin 2.cbz")
    unlike.run(sure("redwin"))
    assert ai.SUGGESTS not in unlike.state(copy).marks


def test_an_album_that_is_unsure_by_its_names_and_its_cover_is_suggested(lib, monkeypatch):
    monkeypatch.setattr(ai, "alike", lambda page, cover: 45.0 if cover else None)
    monkeypatch.setattr(ai, "winner", lambda shown, enough: next((c for c in shown if "redwin" in c.name.lower() and c.score), None))
    path = lib.add("Nains redwin.cbz")

    def seventy(how, texts):
        got = sure("redwin")(how, texts)
        for one in got["scores"]:
            one["score"] = min(one["score"], 70)
        return got

    lib.run(seventy)
    now = lib.state(path)
    assert now.album is None and now.marks[ai.SUGGESTS].startswith("70 45 ")


@pytest.mark.parametrize("answer", ["link", "confirm", "ask again"])
def test_a_suggestion_goes_when_it_is_answered(unlike, answer):
    path = unlike.add("Nains redwin.cbz")
    unlike.run(sure("redwin"))
    if answer == "ask again":
        unlike.run(choosing(""), "--again")
    else:
        by_hand(unlike, path, "245127" if answer == "link" else None, mark="keep" if answer == "confirm" else "unlink")
    assert ai.SUGGESTS not in unlike.state(path).marks


def test_the_page_shows_the_suggestion_and_forgets_it(unlike):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from bdnex.api.app import create_app

    path = unlike.add("Nains redwin.cbz")
    unlike.run(sure("redwin"))
    with Library.for_settings(unlike.settings) as library:
        file_id = library.get_file(path)["id"]
    web = TestClient(create_app(unlike.settings, allow_changes=True), base_url="http://127.0.0.1")
    found = web.get(f"/api/browse/file/{file_id}").json()["suggestion"]
    assert (found["id"], found["score"], found["cover"]) == ("245127", 95, 24) and "Redwin" in found["label"]
    assert [i["file_id"] for i in web.get("/api/browse/files", params={"facet": "Other:AI suggestion"}).json()["items"]] == [file_id]
    kept = unlike.settings.cover_path / "ai" / "245127.jpg"
    assert web.get(f"/api/files/{file_id}/suggestion/cover").status_code == 200 and kept.is_file()
    assert web.post(f"/api/files/{file_id}/suggestion/dismiss").status_code == 403  # (no header of the page)
    assert web.post(f"/api/files/{file_id}/suggestion/dismiss", headers={"X-Requested-With": "bdnex"}).json() == {"dismissed": True}
    assert web.get(f"/api/browse/file/{file_id}").json()["suggestion"] is None and web.get(f"/api/files/{file_id}/suggestion/cover").status_code == 404
    assert unlike.state(path).album is None and ai.ASKED in unlike.state(path).marks  # (it is not asked again)


def test_the_album_is_kept_and_the_question_of_its_edition_stays(lib):
    from bdnex.library import editions

    path = lib.add("Nains redwin.cbz", linked="245127", score=100, review=editions.UNCLEAR + "b2016 or b2014")
    assert "1 kept on their album" in lib.run(choosing("redwin")).text
    now = lib.state(path)
    assert (now.album, now.colour, now.link) == ("245127", "red", "doubtful") and now.review.startswith(editions.UNCLEAR)
    assert lib.run(choosing("redwin")).asked == []  # (and it is not paid for again)


def test_a_link_whose_edition_is_not_clear_asks_for_it(lib, monkeypatch):
    from bdnex.library import editions

    monkeypatch.setattr(editions, "still_open", lambda library, settings, path: editions.UNCLEAR + "b2016 or b2014")
    path = lib.add("Nains redwin.cbz")
    lib.run(choosing("redwin"))
    now = lib.state(path)
    assert (now.album, now.colour) == ("245127", "red") and now.review.startswith(editions.UNCLEAR)


# ---------------------------------------------------------------- you decide while it runs
def decide(lib, path, album, mark):
    with Library.for_settings(lib.settings) as library:
        if album != "same":
            library.set_file_album(path, album and library.find_album("bedetheque", album))
        library.set_attr("file", library.get_file(path)["id"], "checked", mark)


@pytest.mark.parametrize("before", [{}, {"linked": "253769", "score": 80}, {"linked": "253769", "score": 95}])
@pytest.mark.parametrize("album, mark", [("253769", "linked"), ("same", "none"), (None, "unlink")])
@pytest.mark.parametrize("when", ["before its turn", "during its question"])
def test_a_file_you_decided_about_while_it_runs_is_yours(lib, before, album, mark, when):
    first = lib.add("Nains 0.cbz") if when == "before its turn" else None
    path = lib.add("Nains redwin.cbz", **before)
    if not before and album is None:
        pytest.skip("it had no album to take away")
    model, decided = choosing("redwin"), []

    def reply(how, texts):
        if not decided:
            decide(lib, path, album, mark)
            decided.append(lib.state(path))
        return said(0) if first and len(decided) == 1 and decided.append(None) is None else model(how, texts)

    done = lib.run(reply, doubt_strong=True)
    assert lib.state(path) == decided[0], done.text  # its album, its colour, its marks: as you left them
    assert "you decided about it meanwhile" in done.text and "1 left: you decided about it meanwhile" in done.text


def test_a_file_you_confirm_while_it_is_being_linked_is_not_green_on_the_ais_album(lib, monkeypatch):
    from bdnex.ui import verdicts

    path, link = lib.add("Nains redwin.cbz", linked="253769", score=80), verdicts.rematch

    def slow(path, url, **kw):
        decide(lib, path, "same", "keep")
        return link(path, url, **kw)

    monkeypatch.setattr(verdicts, "rematch", slow)
    done, now = lib.run(choosing("redwin")), lib.state(path)
    assert now.colour == "red" and "checked" not in now.marks and "choose its album again" in now.review and "choose its album again" in done.text


# ---------------------------------------------------------------- what a model may write
@pytest.mark.parametrize("wrote, kept", [("half \ud83d a smile", "half  a smile"), ("two\u2028lines\u0085here\nand", "two lines here and"), ("\x1b[31mred", " [31mred"),
                                         ("turned \u202eround", "turned round"), ("L’Élève « 巍 » 😀", "L’Élève « 巍 » 😀")])
def test_what_a_model_writes_can_be_stored_shown_and_printed(wrote, kept):
    assert ai.plain({"why": wrote, "list": [wrote, 3, None]}) == {"why": kept, "list": [kept, 3, None]}
    reply = answer_of("claude", json.dumps({"why": wrote}))
    assert asking("claude", (200, reply))[0].ask("", {}, "x")["answer"] == {"why": kept}


def test_a_dry_run_keeps_any_text_and_reads_it_back(lib):
    path, answer = lib.add("Nains redwin.cbz"), {"why": "half \ud83d and\u2028two\u0085lines"}
    review_ai.Kept(lib.settings).add(path, "q", answer)
    kept = review_ai.Kept(lib.settings)
    assert kept.get(path, "q") == answer
    kept.drop(["another"])
    assert review_ai.Kept(lib.settings).get(path, "q") == answer


@pytest.mark.parametrize("before", [{}, {"linked": "253769", "score": 80}, {"linked": "253769", "score": 95}])
def test_an_answer_that_never_came_decides_nothing_and_the_file_is_asked_about_again(lib, before):
    path = lib.add("Nains redwin.cbz", **before)
    was = lib.state(path)
    done = lib.run(lambda how, texts: None, why="max_output_tokens", doubt_strong=True)
    assert "could not be looked at" in done.text and "gave no answer (max_output_tokens)" in done.text and lib.state(path) == was
    assert lib.run(choosing("redwin"), doubt_strong=True).asked  # not "asked already"
