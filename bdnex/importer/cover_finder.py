"""Find which book a cover is, on the web: a model of OpenAI looks at the picture, searches, and fills the edit form from the pages it found.

:mod:`~bdnex.importer.cover_readers` copies what is printed; this one knows more than the cover says, so each detail must name the page it was read on. :func:`checked` drops
the ones whose page the search did not return: a model can write an address as easily as a date. Nothing here links or writes: the person decides.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

from bdnex.importer import ai
from bdnex.importer.source import Hit, Printed, Reading, SourceError
from bdnex.library.edits import INT_FIELDS, LONGEST, LONGEST_OTHER

MODEL = "gpt-6.1-terra"
SEARCH_PRICE = 0.01  # dollars a search, read on 2027-01-02: developers.openai.com/api/docs/pricing (the pages it reads are counted in the tokens)
SEARCHES = 4  # at most, for one cover
MAX_TOKENS = 8000
USUAL = (18000, 900, 1.5)  # tokens in, tokens out and searches of one cover, measured on 13: for the price that is said before
PEOPLE = ("writer", "artist", "inker", "colorist", "letterer", "coverartist")
FIELDS = ("series", "volume", "alternate_number", "title", *PEOPLE, "publisher", "collection", "cycle", "isbn", "year", "month", "day", "pages", "language", "genres", "summary")

FIND = """The picture is the front cover of a comic, most often a French one (bande dessinée). Find which book it is, then give its details for a library.

1. Look at the cover: the title, the names, the publisher, the number, and also the characters and the style of the drawing. What you recognise is an idea to search for, not an answer.
2. Search the web for that book. Good places: bedetheque.com, bdtheque.com, catalogue.bnf.fr, comicvine.gamespot.com, bdgest.com, the publisher's site, a bookshop. Search again with \
other words when the first pages are of another book.
3. Check that a page is of this very album: the title and the names agree with the cover, and the volume too. Another volume of the series, or an intégrale for a single volume, is another book.

"match": "sure" when a page agrees with all that is printed on the cover, "likely" when something could not be checked, "none" when you did not find the book. With "none", leave \
everything else empty: that is a good answer.
"why": one short sentence, in English: what on the cover agrees with the page.
"pages": the addresses of the pages that are about this very album, the best first.
"fields": for each detail, "value", and "source", the address of the page where you read it. Leave both empty when no page you opened or found says it. Never fill a detail from memory, \
never work one out from another, and when two pages disagree take the one of the edition whose cover this is.
- "series": its name; empty for a book on its own. "volume": the number in the series, in digits. "alternate_number": only for a book with no number ("Hors-série", "Intégrale 2").
- "title": the album's own title, without the series and the number.
- "writer", "artist", "inker", "colorist", "letterer", "coverartist": written "Last, First"; several are separated by ";". A pen name of \
one word stays alone ("Morris"), with no first name added.
- "publisher", "collection", "cycle" (the story arc). "isbn": of this edition. "year", "month", "day": when this edition came out, in digits. "pages": how many, in digits.
- "language": of this edition, two letters ("fr"). "genres": separated by ";", in French.
- "summary": what the story is about, in two or three sentences of your own, in French, from what the page says."""
WITH_NAME = """
The name of the file is given too. It may help the search, and it may be wrong: the cover decides."""

_FIELD = {"type": "object", "properties": {"value": {"type": "string"}, "source": {"type": "string"}}, "required": ["value", "source"], "additionalProperties": False}
SCHEMA = {"type": "object", "properties": {
    "match": {"type": "string", "enum": ["sure", "likely", "none"]}, "why": {"type": "string"}, "pages": {"type": "array", "items": {"type": "string"}},
    "fields": {"type": "object", "properties": {key: _FIELD for key in FIELDS}, "required": list(FIELDS), "additionalProperties": False}},
    "required": ["match", "why", "pages", "fields"], "additionalProperties": False}


def same_page(address: str) -> str:
    """An address in one form, to compare two: no scheme, no ``www.``, none of what a search adds after it."""
    try:
        parts = urlsplit(address.strip())
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return ""
    query = "&".join(part for part in parts.query.split("&") if part and not part.startswith("utm_"))
    return parts.netloc.lower().removeprefix("www.") + parts.path.rstrip("/") + (f"?{query}" if query else "")


def pages_seen(reply: dict) -> dict[str, str]:
    """The pages the search really returned or opened: ``{its one form: its address}``. From the tool's own record, never from what the model wrote."""
    seen: dict[str, str] = {}
    for item in reply.get("output") or []:
        if item.get("type") == "web_search_call":
            action = item.get("action") or {}
            for page in [*(action.get("sources") or []), action]:
                if isinstance(page, dict) and (key := same_page(str(page.get("url") or ""))):
                    seen.setdefault(key, str(page["url"]))
    return seen


def page_of(address: str, seen: dict[str, str]) -> str:
    """The page of the search that ``address`` is (``""``: none, so it is made up). A model often leaves out what follows the ``?``: that is the page when only one has that path."""
    key = same_page(address)
    if key in seen:
        return seen[key]
    alike = [found for known, found in seen.items() if key and known.partition("?")[0] == key]
    return alike[0] if len(alike) == 1 else ""


def searches_of(reply: dict) -> int:
    return sum(item.get("type") == "web_search_call" and (item.get("action") or {}).get("type", "search") == "search" for item in reply.get("output") or [])


def is_isbn(value: str) -> bool:
    code = re.sub(r"[\s-]", "", value).upper()
    if re.fullmatch(r"\d{13}", code):
        return sum(int(digit) * (3 if place % 2 else 1) for place, digit in enumerate(code)) % 10 == 0
    return bool(re.fullmatch(r"\d{9}[\dX]", code)) and sum((10 - place) * (10 if digit == "X" else int(digit)) for place, digit in enumerate(code)) % 11 == 0


def fits(key: str, value: str) -> bool:
    """Can the edit form take it?"""
    if key in INT_FIELDS:
        low, high = INT_FIELDS[key]
        return value.isascii() and value.isdigit() and max(low, 1) <= int(value) <= high
    if key == "isbn":
        return is_isbn(value)
    if key == "language":
        return bool(re.fullmatch(r"[a-z]{2}", value))
    return len(value) <= LONGEST.get(key, LONGEST_OTHER)


def checked(answer: dict[str, Any], seen: dict[str, str]) -> dict[str, Printed]:
    """The details whose page is one the search returned, and that the form can take."""
    given = answer.get("fields") if isinstance(answer.get("fields"), dict) else {}
    out = {}
    for key in FIELDS:
        said = given.get(key) if isinstance(given.get(key), dict) else {}
        value, source = (" ".join(str(said.get(part) or "").split()) for part in ("value", "source"))
        source = page_of(source, seen)
        if value and source and fits(key, value):
            out[key] = Printed(str(int(value)) if key in INT_FIELDS else value, source=source)
    return out


class Finder:
    name, sends = "openai_find", "OpenAI"

    def __init__(self, settings):
        self.settings = settings
        self.model_name = settings.ai.find_model or MODEL
        self.title = f"OpenAI: find the book on the web ({self.model_name})"
        self.help = "Recognises the cover, searches the web, and fills in the details with the page each one comes from. " \
                    f"About ${self.usual_cost():.2f} for one book, and 10 to 20 seconds (two minutes at most)."

    def usual_cost(self) -> float:
        tokens_in, tokens_out, searches = USUAL
        return ai.Model("openai", self.model_name, "").cost(tokens_in, tokens_out) + SEARCH_PRICE * searches

    def _model(self):
        model = ai.model_for(self.settings, provider="openai")
        model.name, model.hints, model.tries = self.model_name, "", 1  # (the hints are about file names; a question asked twice is paid twice, and somebody is waiting)
        return model

    def missing(self) -> str:
        if not self.settings.ai.find_cover:
            return "ai.find_cover is off (the AI page)"
        try:
            self._model()
        except ai.AiError as err:
            return str(err).rstrip(".")
        return ""

    def look(self, page: bytes, name: str = "") -> Reading:
        from bdnex import pictures

        small = pictures.for_reading(page, ai.WIDTH)
        if small is None:
            raise SourceError("The first page of this file is not a picture that can be read.")
        model = self._model()
        more = {"tools": [{"type": "web_search", "user_location": {"type": "approximate", "country": "FR"}}], "tool_choice": "auto", "max_tool_calls": SEARCHES,
                "include": ["web_search_call.action.sources"], "max_output_tokens": MAX_TOKENS}
        try:
            said = model.ask(FIND + (WITH_NAME if name else ""), SCHEMA, (small[0], f"The name of the file: {name}") if name else small[0], more)
        except ai.AiError as err:
            if "timed out" in str(err):
                raise SourceError(f"OpenAI searched for {ai.TIMEOUT} seconds and gave no answer (it may be charged all the same). Try again, or search by words.") from err
            raise SourceError(str(err)) from err
        cost = model.spent + SEARCH_PRICE * searches_of(said["reply"])
        if said["answer"] is None:
            raise SourceError(f"OpenAI gave no answer ({said['why']}). It cost about ${cost:.3f}.")
        answer = said["answer"]
        if answer.get("match") not in ("sure", "likely"):
            return Reading(note="The book was not found on the web.", cost=cost)
        seen = pages_seen(said["reply"])
        fields = checked(answer, seen)
        addresses = [page for address in answer.get("pages") or [] if (page := page_of(str(address), seen))]
        words = " ".join(dict.fromkeys(fields[key].value for key in ("series", "volume", "title") if key in fields))
        sure = "Found" if answer["match"] == "sure" else "Perhaps this one, to check"
        why = re.sub(r"\s*\(?\[[^\]]*\]\([^)]*\)\)?", "", str(answer.get("why") or ""))  # (a link it adds to its sentence)
        return Reading(words, fields, [Hit(address, words or address) for address in dict.fromkeys(addresses)], cost,
                       f"{sure}: {why[:300]}")


def create_openai_find(settings) -> Finder:
    return Finder(settings)
