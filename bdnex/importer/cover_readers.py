"""Who can look at the cover of one file, when the person asks for it: this computer (OCR), the AI, or a plugin (:class:`~bdnex.importer.source.CoverReader`).

An AI only *reads*: it says what is printed, and the words it read it from. :func:`checked` drops what those words do not say, and compares the rest with what this
computer reads on the same page. Nothing here searches, links or writes: the words go in the search box, the details in the edit form, and the person decides.
"""

from __future__ import annotations

import re
from typing import Any

from bdnex.importer import ai
from bdnex.importer.source import Printed, Reading, SourceError
from bdnex.library.query import fold

NAMES = ("writer", "artist", "people")
TEXTS = ("series", "title", "publisher", "collection", *NAMES)
FIELDS = ("series", "volume", "title", *NAMES, "publisher", "collection")  # `people`: names whose part the cover does not say
LONGEST = 200

READ = """The picture is the cover of a French comic (bande dessinée). Copy what is printed on it. For each field give "printed", the exact words on the cover it comes \
from, and "value", the field itself, made only of those words:
- "series": the name of the series. "title": the title of this album. When only one of the two is printed, give it as "title".
- "volume": the number of the album in its series, in digits. Not a year, a price or the number of a collection.
- "writer", "artist": the names of the people, only when the cover says who wrote and who drew. "people": the names printed without saying it. A name is written "Last, First"; \
several are separated by ";".
- "publisher", "collection": only when the name or its logo can be read.
Leave both texts empty when something is not printed or not readable. An empty field is a good answer. Never complete one from memory, from the drawing or from the name \
of the file, even when you know this book."""
WITH_NAME = """ The name of the file is given too: it only helps to read letters that are not clear."""
_FIELD = {"type": "object", "properties": {"value": {"type": "string"}, "printed": {"type": "string"}}, "required": ["value", "printed"], "additionalProperties": False}
SCHEMA = {"type": "object", "properties": {key: _FIELD for key in FIELDS}, "required": list(FIELDS), "additionalProperties": False}

ROMAN = re.compile(r"(?=[ivxl])(?:xl|l?x{0,3})(?:ix|iv|v?i{0,3})")


def _words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", fold(text))


def _roman(word: str) -> int:
    values = [{"i": 1, "v": 5, "x": 10, "l": 50}[letter] for letter in word]
    return sum(-value if value < max(values[i:]) else value for i, value in enumerate(values))


def _numbers(words: list[str]) -> set[int]:
    found = {int(number[1]) for number in (re.fullmatch(r"[a-z]{0,4}0*(\d{1,3})", word) for word in words) if number}  # (5, T05, tome5: never a year)
    return found | {_roman(word) for word in words if ROMAN.fullmatch(word)}


def says(key: str, value: str, printed: str) -> bool:
    """Do the words ``printed`` hold the whole ``value``?"""
    words = _words(printed)
    if key == "volume":
        return value.isdigit() and 0 < int(value) < 1000 and int(value) in _numbers(words)
    return bool(_words(value)) and set(_words(value)) <= set(words)


def checked(answer: dict[str, Any], seen: str) -> dict[str, Printed]:
    """The fields of a model's answer that its own ``printed`` words hold. ``seen``: what this computer read on the page, to say which ones it read too."""
    from rapidfuzz import fuzz

    here = _words(seen)
    out = {}
    for key in FIELDS:
        given = answer.get(key) if isinstance(answer.get(key), dict) else {}
        value, printed = (" ".join(str(given.get(part) or "").split())[:LONGEST] for part in ("value", "printed"))
        if not value or not says(key, value, printed):
            continue
        if key == "volume":
            agrees = int(value) in _numbers(here)
        else:
            agrees = all(any(word == other or len(word) > 3 and fuzz.ratio(word, other) >= 85 for other in here) for word in _words(value))
        out[key] = Printed(str(int(value)) if key == "volume" else value, printed, agrees)
    return out


class Ocr:
    name, title = "ocr", "This computer (OCR): free, nothing is sent"
    help = "Reads the letters on the first page. Drawn letters are often missed: correct the words before you search."
    sends = ""

    def __init__(self, settings):
        self.settings = settings

    def missing(self) -> str:
        from bdnex.importer import covers

        try:
            covers._opencv()
        except Exception:
            return "OpenCV is not installed"
        return ""

    def look(self, page: bytes, name: str = "") -> Reading:
        from bdnex.importer import ocr

        folder = ocr.language_folder(self.settings)
        if folder is None:
            raise SourceError("The language file that reads titles could not be downloaded. Try again later.")
        return Reading(ocr.read(page, folder))


class Model:
    """The AI of one provider, with the model and the key of the ``ai`` section (the provider's small model and usual variable, for the one that is not chosen there)."""

    def __init__(self, settings, provider: str, title: str):
        self.settings, self.name, self.sends = settings, provider, title
        model = self._model(need_key=False)
        self.title = f"{title} ({model.name})"
        self.help = f"Reads the cover better than this computer, and the details printed on it. About ${model.cost(3000, 700):.3f} each time."

    def _model(self, need_key: bool = True):
        return ai.model_for(self.settings, need_key=need_key, provider=self.name)

    def missing(self) -> str:
        if not self.settings.ai.read_cover:
            return "ai.read_cover is off (the AI page)"
        try:
            self._model()
        except ai.AiError as err:
            return str(err).rstrip(".")
        return ""

    def look(self, page: bytes, name: str = "") -> Reading:
        from bdnex import pictures
        from bdnex.importer import ocr

        small = pictures.for_reading(page, ai.WIDTH)
        if small is None:
            raise SourceError("The first page of this file is not a picture that can be read.")
        model = self._model()
        model.sleep = lambda seconds: None  # (somebody is waiting: a provider that is busy is said at once after its tries)
        try:
            reply = model.ask(READ + (WITH_NAME if name else ""), SCHEMA, (small[0], f"The name of the file: {name}") if name else small[0])
        except ai.AiError as err:
            raise SourceError(str(err)) from err
        if reply["answer"] is None:
            raise SourceError(f"{self.sends} gave no answer ({reply['why']}).")
        folder = ocr.language_folder(self.settings, download=self.settings.ai.read_ocr)
        fields = checked(reply["answer"], ocr.read(page, folder) if folder else "")
        words = " ".join(dict.fromkeys(fields[key].value for key in ("series", "title") if key in fields))
        return Reading(words, fields, cost=model.spent)


def create_ocr(settings) -> Ocr:
    return Ocr(settings)


def create_openai(settings) -> Model:
    return Model(settings, "openai", "OpenAI")


def create_claude(settings) -> Model:
    return Model(settings, "claude", "Claude")
