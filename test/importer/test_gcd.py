"""The Grand Comics Database (bdnex.importer.gcd) over answers in the form of its API (made-up books)."""
import json
from types import SimpleNamespace

import pytest

from bdnex import net
from bdnex.config import build_settings
from bdnex.importer import registry
from bdnex.importer.source import SourceError

HOME = "https://www.comics.org"
SERIES = {"id": 8, "name": "Hero", "year_began": 1984, "language": "fr", "publisher": {"id": 1, "name": "Dupond"}, "issue_count": 3}


def issue(number, id=None, variant_of=None, **more):
    return {"id": id or int(number), "series": {"id": 8, "name": "Hero"}, "number": str(number), "descriptor": f"{number}", "variant_name": "", "title": "", "key_date": "1984-05-00",
            "on_sale_date": "", "page_count": None, "indicia_publisher": None, "isbn": "", "variant_of": variant_of, "cover_url": "", "stories": [], **more}


def story(kind, **more):
    return {"type": {"name": kind}, "script": [], "pencils": [], "inks": [], "colors": [], "letters": [], "synopsis": "", **more}


@pytest.fixture
def gcd(monkeypatch, tmp_path):
    settings = build_settings({"config_version": 2, "library": str(tmp_path / "lib.sqlite"), "plugins": {"gcd": {"token": "SECRET"}}})[0]
    sources, problems = registry.load_address_sources(settings)
    assert not problems
    source = sources["gcd"]
    source.asked, source.sent, source.says = [], [], {}

    def get(url, headers=None, **_):
        assert url.startswith(HOME + "/api/v2/")  # the token goes nowhere else
        source.asked.append(url.removeprefix(HOME + "/api/v2/"))
        source.sent.append(headers)
        said = source.says.get(source.asked[-1], 429)
        return SimpleNamespace(status_code=said if isinstance(said, int) else 200, content=json.dumps(said).encode())
    monkeypatch.setattr(net, "get", get)
    return source


def listed(*issues, next=None):
    return {"results": list(issues), "next": next}


def test_a_search_finds_series_and_leaves_the_volume_out(gcd):
    gcd.says["series/?search=Hero&page_size=20"] = listed(SERIES, {**SERIES, "id": 9, "publisher": None})
    hits = gcd.search("Hero  T02")
    assert [(hit.address, hit.label, hit.detail, hit.series) for hit in hits] == [
        (HOME + "/series/8/", "Hero", "Dupond · 1984 · fr · 3 issue(s)", True), (HOME + "/series/9/", "Hero", "1984 · fr · 3 issue(s)", True)]
    assert gcd.sent[0]["Accept"] == "application/json" and gcd.sent[0]["Authorization"] == "Token SECRET"  # (without the first, a web page)
    assert gcd.search("#2") == [] and len(gcd.asked) == 1  # no word: nothing to ask


@pytest.mark.parametrize("words, asked", [("Hero vol. 3", "Hero"), ("Hero #12", "Hero"), ("Tintin", "Tintin"), ("Batman 66", "Batman+66")])
def test_only_a_marked_volume_is_left_out_of_the_words(gcd, words, asked):
    gcd.says[f"series/?search={asked}&page_size=20"] = listed()
    assert gcd.search(words) == []


def test_each_file_gets_the_first_printing_of_its_number_on_any_page_of_the_list(gcd):
    more = HOME + "/api/v2/issues/?page=2&series=8"
    gcd.says["issues/?series=8&page_size=200"] = listed(issue("1"), issue("2", id=20, variant_of=21), next=more)
    gcd.says["issues/?page=2&series=8"] = listed(issue("02", id=21), issue("3", id=31), issue("3", id=32), issue("4A", id=4))
    plan = gcd.propose(HOME + "/series/8/", ["Hero T01.cbz", "Hero T02.cbz", "Hero T03.cbz", "Hero T04.cbz"])
    assert {path: offer.id for path, offer in plan.rows.items()} == {"Hero T01.cbz": HOME + "/issue/1/", "Hero T02.cbz": HOME + "/issue/21/"}  # two are number 3: the person chooses
    assert len(plan.choices) == 6


def test_a_list_cut_short_gives_no_plan(gcd):
    gcd.says["issues/?series=8&page_size=200"] = listed(issue("1"), next=HOME + "/api/v2/issues/?page=2&series=8")
    with pytest.raises(SourceError, match="asked too much"):
        gcd.propose(HOME + "/series/8/", ["Hero T01.cbz"])


def test_an_issue_has_the_credits_of_its_story_and_not_of_its_preface(gcd):
    gcd.says["series/8/"] = SERIES
    gcd.says["issues/12/"] = issue("2", id=12, title="Le départ", isbn="2-205-04965-8", page_count="48.000", cover_url="https://files1.comics.org/a.jpg", stories=[
        story("cover", pencils=["Anne Cover"]), story("foreword, introduction, preface, afterword", script=["Paul Preface"]),
        story("comic story", script=["Jean Dupont [as JD]", "Luc Peut-être ?", "e. e. cummings"], pencils=["Anne Le Gall"], letters=["typeset", "?"], synopsis="A trip.")])
    album = gcd.album(HOME + "/issue/12/", "a.cbz")
    assert (album.source, album.source_id, album.series.source_id, album.series.name, album.volume, album.title) == ("gcd", "12", "8", "Hero", 2, "Le départ")
    assert album.credits == {"Writer": ["Jean Dupont", "e. e. cummings"], "Penciller": ["Anne Le Gall"], "CoverArtist": ["Anne Cover"]}
    assert (album.year, album.month, album.day, album.pages, album.language, album.publisher) == (1984, None, None, 48, "fr", "Dupond")  # (the month of `key_date` is for sorting)
    assert (album.summary, album.isbn, album.cover_url) == ("A trip.", "2-205-04965-8", "https://files1.comics.org/a.jpg")
    assert album.extra["licence"] == "CC BY-SA 4.0" and album.url == HOME + "/issue/12/"
    assert gcd.album(HOME + "/issue/12/", "a.cbz") == album and len(gcd.asked) == 2  # kept


@pytest.mark.parametrize("number, count, title, series, volume, other", [
    ("[nn]", 1, "Hero", None, None, None), ("[nn]", 3, "Hero", "Hero", None, None), ("2A", 3, "#2A", "Hero", None, "2A"), ("1", 1, "#1", "Hero", 1, None)])
def test_a_book_without_a_title_or_a_number(gcd, number, count, title, series, volume, other):
    gcd.says["series/8/"] = {**SERIES, "issue_count": count}
    gcd.says["issues/12/"] = issue(number, id=12, on_sale_date="1984-05-00", indicia_publisher={"name": "Other"})
    album = gcd.album(HOME + "/issue/12/", "a.cbz")
    assert (album.title, album.series and album.series.name, album.volume, album.alternate_number) == (title, series, volume, other)
    assert (album.year, album.month, album.day, album.publisher, album.cover_url) == (1984, 5, None, "Other", None)


@pytest.mark.parametrize("on_sale, date", [("????-05-01", (None, None, None)), ("1984-??-01", (1984, None, None)), ("1984-05-01", (1984, 5, 1)), ("1984", (1984, None, None))])
def test_an_unknown_part_of_a_date_does_not_move_the_others(gcd, on_sale, date):
    gcd.says.update({"series/8/": SERIES, "issues/12/": issue("2", id=12, on_sale_date=on_sale)})
    album = gcd.album(HOME + "/issue/12/", "a.cbz")
    assert (album.year, album.month, album.day) == date


def test_another_printing_has_the_authors_of_the_first_and_its_own_cover(gcd):
    gcd.says.update({"series/8/": SERIES, "issues/12/": issue("2", id=12, variant_of=11, variant_name="Deluxe", stories=[story("cover", pencils=["Anne Cover"])]),
                     "issues/11/": issue("2", id=11, cover_url="https://files1.comics.org/11.jpg?verify=a", stories=[story("cover", pencils=["Other"]), story("comic story", script=["手塚治虫"])])})
    album = gcd.album(HOME + "/issue/12/", "a.cbz")
    assert (album.source_id, album.extra["printing"]) == ("12", "Deluxe") and album.credits == {"Writer": ["手塚治虫"], "CoverArtist": ["Anne Cover"]}
    shared, own = (gcd.says.update({f"issues/{n}/": issue("2", id=n, variant_of=11, cover_url=url)}) or gcd.album(f"{HOME}/issue/{n}/", "a.cbz").credits
                   for n, url in ((13, "https://files1.comics.org/11.jpg?verify=b"), (14, "https://files1.comics.org/14.jpg?verify=c")))
    gcd.says.update({"issues/15/": issue("2", id=15, variant_of=11)})  # no cover at all
    assert "CoverArtist" not in gcd.album(HOME + "/issue/15/", "a.cbz").credits
    assert shared == {"Writer": ["手塚治虫"], "CoverArtist": ["Other"]} and own == {"Writer": ["手塚治虫"]}  # (who drew its own cover is not said)


def test_the_token_goes_to_the_site_only(gcd):
    gcd.says["issues/?series=8&page_size=200"] = listed(issue("1"), next="https://www.comics.org.example/api/v2/issues/?page=2")
    with pytest.raises(SourceError):
        gcd.books(HOME + "/series/8/")


@pytest.mark.parametrize("text, address", [("http://comics.org/issue/0012/cover/4/", "/issue/12/"), ("https://www.comics.org/api/v2/issues/12/?format=json", "/issue/12/"),
                                           ("https://www.comics.org/series/8/#top", "/series/8/")])
def test_every_form_of_an_address_is_one_page(gcd, text, address):
    assert gcd.claims(text) and gcd.canonical(text) == HOME + address
    assert not gcd.claims("https://comics.org.example/issue/12/")
