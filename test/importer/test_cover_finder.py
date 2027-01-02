"""Finding the book of a cover on the web (bdnex.importer.cover_finder): a detail is kept only with a page the search returned."""
import json
import types

import pytest
import requests

from bdnex.config import build_settings
from bdnex.importer import ai, cover_finder, registry
from bdnex.importer.source import SourceError
from library.test_editions import art, jpeg

PAGE = jpeg(art(4))
SITE = "https://www.bedetheque.com/BD-Iznogoud-Tome-5-1.html"


def said(match="sure", pages=(SITE,), **fields):
    return {"match": match, "why": "the title agrees", "pages": list(pages),
            "fields": {key: dict(zip(("value", "source"), fields.get(key, ("", "")))) for key in cover_finder.FIELDS}}


def call(*addresses, kind="search"):
    return {"type": "web_search_call", "action": {"type": kind, "sources": [{"type": "url", "url": address} for address in addresses]}}


@pytest.fixture
def world(monkeypatch):
    for variable in (ai.KEY_ENV, *ai.PROVIDER_KEY_ENV.values()):
        monkeypatch.delenv(variable, raising=False)
    made = types.SimpleNamespace(posted=[], status=200, answer=said(), calls=[call(SITE)], ended="completed")

    def post(url, payload, headers=None, timeout=None):
        made.posted.append((url, payload))
        if made.status == "slow":
            raise requests.ReadTimeout("HTTPSConnectionPool(host='api.openai.com', port=443): Read timed out.")
        body = {"status": made.ended, "output": [*made.calls, {"type": "message", "content": [{"type": "output_text", "text": json.dumps(made.answer)}]}],
                "usage": {"input_tokens": 10000, "output_tokens": 1000}}
        return types.SimpleNamespace(status_code=made.status, json=lambda: body)

    real = ai.Model.__init__
    monkeypatch.setattr(ai.Model, "__init__", lambda self, *args, **kwargs: real(self, *args, **{"post": post, **kwargs}))
    made.reader = lambda **options: registry.load_cover_readers(build_settings({"config_version": 2, "ai": {"provider": "openai", "api_key": "sk-x", **options}})[0])[0]["openai_find"]
    return made


def test_a_detail_needs_a_page_the_search_returned(world):
    world.answer = said(title=("Un conte de fées pour Iznogoud", SITE + "?utm_source=openai"), publisher=("Dargaud", "https://invented.test/1"), writer=("Goscinny, René", ""),
                        year=("1976", "http://bedetheque.com/BD-Iznogoud-Tome-5-1.html/"), pages=[SITE, "https://invented.test/1", SITE])
    found = world.reader().look(PAGE)
    assert {key: f.value for key, f in found.fields.items()} == {"title": "Un conte de fées pour Iznogoud", "year": "1976"}
    assert found.fields["year"].source == SITE and [hit.address for hit in found.hits] == [SITE]
    assert found.note == "Found: the title agrees"


def test_an_address_cut_at_its_question_mark_is_the_one_page_that_has_it():
    seen = {cover_finder.same_page(address): address for address in ("https://shop.test/a?ref=1", "https://list.test/x.php?id=1", "https://list.test/x.php?id=2")}
    assert cover_finder.page_of("http://www.shop.test/a", seen) == "https://shop.test/a?ref=1"
    assert cover_finder.page_of("https://list.test/x.php?id=2&utm_source=openai", seen) == "https://list.test/x.php?id=2"
    for made_up in ("https://list.test/x.php", "https://list.test/x.php?id=3", "https://shop.test/a-9782", "https://shop.test", "javascript:alert(1)", "", "https://["):  # (two pages have the first)
        assert cover_finder.page_of(made_up, seen) == ""


def test_a_page_it_opened_counts_and_the_price_has_the_searches(world):
    world.calls = [call(), {"type": "web_search_call", "action": {"type": "open_page", "url": SITE}}, call()]
    world.answer = said(match="likely", title=("A", SITE)) | {"why": "it agrees ([x.test](https://x.test/?a=1))"}
    found = world.reader().look(PAGE)
    assert found.fields["title"].value == "A" and found.note == "Perhaps this one, to check: it agrees"
    assert found.cost == pytest.approx(ai.Model("openai", cover_finder.MODEL, "").cost(10000, 1000) + 2 * cover_finder.SEARCH_PRICE)


def test_a_book_that_is_not_found_gives_nothing_whatever_else_is_said(world):
    world.answer = said(match="none", title=("A", SITE))
    found = world.reader().look(PAGE)
    assert (found.words, found.fields, found.hits) == ("", {}, []) and "not found" in found.note and found.cost


@pytest.mark.parametrize("key, value, kept", [
    ("volume", "5", True), ("volume", "0", False), ("volume", "T5", False), ("year", "1976", True), ("month", "13", False), ("day", "31", True), ("language", "fr", True),
    ("language", "French", False), ("isbn", "978-2-205-00879-2", False), ("isbn", "978-2-07-036822-8", True), ("isbn", "207036822X", True), ("isbn", "2070368221", False),
    ("title", "x" * 1001, False), ("summary", "x" * 1001, True)])
def test_a_value_the_form_would_refuse_is_dropped(key, value, kept):
    assert (key in cover_finder.checked(said(**{key: (value, SITE)}), {cover_finder.same_page(SITE): SITE})) is kept


def test_what_is_sent(world):
    world.reader(model="gpt-small", hints="my hint").look(PAGE, "Iznogoud 5.cbz")
    (_, sent), = world.posted
    assert sent["model"] == cover_finder.MODEL and "my hint" not in sent["instructions"] and sent["store"] is False  # (`ai.model` and the hints are for the names of files)
    assert sent["tools"][0]["type"] == "web_search" and sent["max_tool_calls"] == cover_finder.SEARCHES and sent["include"] == ["web_search_call.action.sources"]
    assert [part["type"] for part in sent["input"][0]["content"]] == ["input_image", "input_text"]
    world.reader(find_model="gpt-big").look(PAGE)
    assert world.posted[1][1]["model"] == "gpt-big" and len(world.posted[1][1]["input"][0]["content"]) == 1


def test_it_is_asked_once_and_what_goes_wrong_is_a_sentence(world):
    world.status = 500
    with pytest.raises(SourceError, match="does not answer"):
        world.reader().look(PAGE)
    assert len(world.posted) == 1  # a question asked twice is paid twice
    world.status, world.ended = 200, "incomplete"
    with pytest.raises(SourceError, match=r"no answer .*cost about \$0\.0"):
        world.reader().look(PAGE)
    world.status = "slow"
    with pytest.raises(SourceError, match="seconds and gave no answer"):
        world.reader().look(PAGE)
    with pytest.raises(SourceError, match="not a picture"):
        world.reader().look(b"no")
    assert len(world.posted) == 3


def test_it_can_be_turned_off(world):
    assert "ai.find_cover is off" in world.reader(find_cover=False).missing() and not world.reader().missing()
    assert "no API key" in world.reader(api_key=None).missing() and world.posted == []


def test_the_price_of_one_book_is_said_before(world):
    assert "About $0.04 for one book" in world.reader().help and "About $0.06 for one book" in world.reader(find_model="gpt-6.2-sol").help
