"""Reading the cover of one file (bdnex.importer.cover_readers): what a model says is kept only when the words it read hold it."""
import types

import pytest

from bdnex.config import build_settings
from bdnex.importer import ai, cover_readers, ocr, registry
from bdnex.importer.source import SourceError
from library.test_editions import art, jpeg

PAGE = jpeg(art(4))


def answer(**fields):
    return {key: dict(zip(("value", "printed"), fields.get(key, ("", "")))) for key in cover_readers.FIELDS}


@pytest.mark.parametrize("key, value, printed, kept", [
    ("title", "Les retours d'Iznogoud", "LES RETOURS D'IZNOGOUD", True),
    ("title", "Le Grand Vizir", "LE VIZIR", False),               # a word more than what it read
    ("series", "Iznogoud", "", False),                             # no words at all: from memory
    ("writer", "Goscinny, René", "Scénario : René GOSCINNY", True),  # turned round for the library
    ("writer", "Goscinny, René", "GOSCINNY", False),                # the first name is from memory
    ("volume", "5", "Tome 5", True), ("volume", "5", "T05", True), ("volume", "5", "V", True), ("volume", "14", "XIV", True),
    ("volume", "5", "5,95 € 1965", True),                           # (the prompt is there for a price; a year is never a volume)
    ("volume", "196", "1965", False), ("volume", "5", "Tome 6", False), ("volume", "0", "0", False), ("volume", "cinq", "cinq", False),
])
def test_a_field_needs_the_words_it_was_read_from(key, value, printed, kept):
    assert (key in cover_readers.checked(answer(**{key: (value, printed)}), "")) is kept


def test_a_second_reading_is_said_and_an_empty_answer_is_empty():
    found = cover_readers.checked(answer(series=("Iznogoud", "IZNOGOUD"), title=("La Genèse d'Iznogoud", "La Genèse d'Iznogoud"), volume=("2", "2")), "1ZNOGOUD lznogoud geneze 2")
    assert (found["series"].agrees, found["title"].agrees, found["volume"].agrees) == (True, False, True)
    assert cover_readers.checked(answer(), "x") == {} == cover_readers.checked({"title": "not the form", "other": {"value": "a", "printed": "a"}}, "")


@pytest.fixture
def made(monkeypatch):
    """Settings with a key for OpenAI, and what was posted; the provider answers `reply`."""
    for variable in (ai.KEY_ENV, *ai.PROVIDER_KEY_ENV.values()):
        monkeypatch.delenv(variable, raising=False)
    world = types.SimpleNamespace(posted=[], reply=answer(series=("Iznogoud", "IZNOGOUD"), title=("Iznogoud", "IZNOGOUD"), publisher=("Dargaud", "")))

    def post(url, payload, headers=None, timeout=None):
        import json

        world.posted.append((url, payload))
        body = {"status": "completed", "output": [{"type": "message", "content": [{"type": "output_text", "text": json.dumps(world.reply)}]}],
                "usage": {"input_tokens": 1000, "output_tokens": 100}}
        return types.SimpleNamespace(status_code=getattr(world, "status", 200), json=lambda: body)

    monkeypatch.setattr(ai.Model, "__init__", _with(post, ai.Model.__init__))
    monkeypatch.setattr(ocr, "language_folder", lambda settings, download=True: "here")
    monkeypatch.setattr(ocr, "read", lambda page, folder: "Iznogoud")
    world.settings = lambda **options: build_settings({"config_version": 2, "ai": {"provider": "openai", "api_key": "sk-x", **options}})[0]
    return world


def _with(post, real):
    def init(self, *args, **kwargs):
        real(self, *args, **{"post": post, **kwargs})
    return init


def test_the_ai_gets_a_small_picture_and_the_name_only_when_it_is_let(made):
    reader = registry.load_cover_readers(made.settings())[0]["openai"]
    assert reader.sends == "OpenAI" and not reader.missing()
    found = reader.look(PAGE)
    assert found.words == "Iznogoud" and set(found.fields) == {"series", "title"} and found.fields["series"].agrees  # (the publisher had no words: dropped)
    assert found.cost == pytest.approx(ai.Model("openai", ai.SMALL["openai"], "").cost(1000, 100))
    parts = made.posted[0][1]["input"][0]["content"]
    assert [part["type"] for part in parts] == ["input_image"]
    reader.look(PAGE, "Iznogoud 5.cbz")
    parts = made.posted[1][1]["input"][0]["content"]
    assert [part["type"] for part in parts] == ["input_image", "input_text"] and "Iznogoud 5.cbz" in parts[1]["text"]


def test_claude_is_given_the_picture_and_the_name_too():
    _, _, payload = ai._claude_request("m", "k", "words", {}, (PAGE, "name.cbz"))
    assert [part["type"] for part in payload["messages"][0]["content"]] == ["image", "text"]


def test_what_is_missing_is_said_before_anything_is_sent(made, monkeypatch):
    readers = registry.load_cover_readers(made.settings())[0]
    assert list(readers) == ["ocr", "openai", "claude", "openai_find"] and readers["ocr"].sends == ""
    assert "ANTHROPIC_API_KEY" in readers["claude"].missing()  # the other provider: its own key, never the one of OpenAI
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-y")
    assert not readers["claude"].missing()
    titles = {name: reader.title for name, reader in registry.load_cover_readers(made.settings(model="gpt-big"))[0].items()}
    assert "gpt-big" in titles["openai"] and ai.SMALL["claude"] in titles["claude"]  # (the model of the configuration is its provider's)
    assert "ai.read_cover is off" in registry.load_cover_readers(made.settings(read_cover=False))[0]["openai"].missing()
    assert made.posted == []


def test_a_provider_that_is_busy_is_a_sentence_and_does_not_make_you_wait(made):
    import time

    made.status = 500
    start = time.monotonic()
    with pytest.raises(SourceError, match="does not answer"):
        registry.load_cover_readers(made.settings())[0]["openai"].look(PAGE)
    assert time.monotonic() - start < 5 and len(made.posted) == ai.TRIES


def test_this_computer_gives_words_and_no_details(made):
    found = registry.load_cover_readers(made.settings())[0]["ocr"].look(PAGE, "a.cbz")
    assert (found.words, found.fields, found.cost) == ("Iznogoud", {}, 0.0) and made.posted == []
