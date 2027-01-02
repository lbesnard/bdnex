"""A language model that reads names, as you do when a match fails: which of these albums could this file be, and what else to search?

Two providers, Claude and OpenAI, asked through ``bdnex/net.py`` with one key each and nothing to install. A question is a few lines of text (the name of the file, the
names of the albums); the answer is a small JSON object whose form the provider enforces. The covers are compared here, by bdnex itself (``covers.sift_similarity``),
and a file is linked only when that comparison agrees. No picture is sent, unless ``ai.read_picture`` is on: then the first page of a file that nothing else found, made small, to
have its title read. The other one is the cover of the file a person asks about, by a button (``importer/cover_readers.py``).

What the model may do is the table :data:`ACTIONS`: one switch each in the ``ai`` section of the configuration, so also on the Settings page. What it can
**never** do has no switch, because there is no code for it: confirm a file (green is yours), unlink one, change or delete a comic file.
What it links is cyan. The command is ``bdnex review --ai`` (``ui/review_ai.py``). It is also asked whether copies are one book, for a list you confirm (``library/dupes_ai.py``).
"""

from __future__ import annotations

import base64
import itertools
import json
import logging
import os
import re
import time
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

import requests

from bdnex import net

logger = logging.getLogger(__name__)

SUGGESTS = "ai_suggests"  # the mark of a file it linked to nothing, with the likeliest album: "SCORE COVER ADDRESS" (it goes when the file gets an album, or when you confirm it)
MATCHED, ASKED = "ai_matched", "ai_asked"  # the marks of a file: the model that chose its album; the model that was asked (so that it is not paid for twice)
ACTIONS = (  # (the switch in the `ai` section, what it lets the model do)
    ("find_missing", "find the album of a file that has none"),
    ("change_doubtful", "link a doubtful (red) file to another album, or say the album it has is right"),
    ("check_medium", "correct or confirm a medium (orange) match, which turns red when it cannot"),
    ("doubt_strong", "turn an auto matched (cyan) file red when its album looks wrong"),
    ("search_again", "search the album list again with a simpler title"),
    ("search_series", "search by the name of the series alone, then find the file among its albums"),
    ("search_oneshot", "search the one-shots alone, by title"),
    ("open_pages", "have bdnex open an album's page on Bédéthèque when the cover of a likely album is missing"),
    ("read_ocr", "read the title on the first page, on this computer (OCR), when the names find nothing"),
    ("read_picture", "as a last resort, look at a small picture of the first page to read its title: the only picture that is sent without you asking"),
    ("read_cover", "when you press the button for one file: read the title and the details printed on its cover"),
    ("find_cover", "when you press the button for one file: find the book of its cover on the web, and its details (OpenAI only)"),
)
SEARCHES = {"any": "search_again", "series": "search_series", "oneshot": "search_oneshot"}  # how the list is searched again -> the switch it needs

KEY_ENV = "BDNEX_AI_API_KEY"
PROVIDER_KEY_ENV = {"claude": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}
SMALL = {"claude": "claude-haiku-5-5", "openai": "gpt-6-luna"}
PRICES = {  # dollars per million tokens (in, out), read on 2026-12-27: platform.claude.com/docs/en/about-claude/pricing, developers.openai.com/api/docs/pricing
    "claude-haiku-5-5": (0.10, 0.50), "claude-sonnet-5-6": (2.0, 10.0), "claude-opus-5-6": (4.0, 20.0),
    "gpt-6-luna": (0.10, 0.50), "gpt-6.1-terra": (1.0, 5.0), "gpt-6.2-sol": (2.0, 10.0), "gpt-6.3-astra": (8.0, 40.0)}
UNKNOWN_PRICE = (10.0, 50.0)  # a model that is not in the table counts as a dear one: the limit then stops too early, never too late

CANDIDATES = 10  # albums shown in one question
QUESTIONS = 3  # at most, by the names: the matcher's albums, then two searches, so 30 albums
WIDTH = 800  # pixels of the page that is sent to be read: a volume number is lost under that
LIKELY, COMPARED = 30, 5  # the albums whose cover is compared with the file's: from this score, and at most so many a question
SURE, SURE_COVER = 90, 30.0  # an album the model is this sure of needs a cover only this alike (`match.cover_vote_import_min`, 40, for the others). Measured on 300 confirmed files: the right
# cover is between 30 and 40 for one in ten, and no cover of another volume (143) or of another series (179) was above 27
WEAK_COVER = 50.0  # under SURE by its names *and* under this by its cover: suggested, not linked (another collection of the same book has nearly the same cover)
MAX_TOKENS = 4000  # of an answer, its thinking included
GUESSED_OUTPUT = 400  # tokens of an answer, for the estimates
TIMEOUT = 120
TRIES = 3

CHECK = """You check a library of French comics (bandes dessinées). You are given the name of a file, with its folder, the Bédéthèque album it is linked to, and \
how alike their covers are, as bdnex measured it: from 0 to 100, the right album is most often above 40 and another one near 0. You see no picture. Is the file that album?
"same": the names agree (series, volume, title).
"different": the name of the file says another series, another volume or another title. A low cover alone does not: a reprint has another cover.
"unsure": you cannot tell. A person will look."""

CHOOSE = """You match the files of a library of French comics (bandes dessinées) with their album on Bédéthèque (bedetheque.com), the only source used here. You \
are given the name of a file, with its folder, and numbered albums of the Bédéthèque list. You see no picture: bdnex compares the covers of the albums you find \
likeliest with the first page of the file, and links the file only when a cover agrees.
In "scores", give each album a score from 0 to 100: how likely it is that the file is this album, from the series, the volume number, the title, the authors and the \
year. 30 or more means that its cover is worth comparing. The name of a file may also hold a publisher, a scanner's name or an abbreviation of the series.
Albums already compared are listed with how alike the covers are, from 0 to 100: the right album is most often above 40, another one near 0.
The edition of a book in another language than the file's name is another album: under 30, and search again for the one in the language of the name.
Judge only the albums you are shown: never name one from memory or from another site."""

SEARCH = """When no album is likely, or the covers did not agree, have the Bédéthèque list searched again: the words in "search", the way in "kind". Do not repeat a \
search already made."""
WAYS = {
    "any": """- "any": a simpler title. Leave out the authors, the publisher, the year, the edition and what the scanner added.""",
    "series": """- "series": the file is a volume of a series. Only the name of the series in "search", without the album's own title, and the number of the volume in \
"volume" (0 when you cannot tell).""",
    "oneshot": """- "oneshot": the file is a book on its own (its name may say OS or one shot). Only its title in "search".""",
}
NO_SEARCH = """Leave "search" empty and "volume" at 0."""

READ = """The picture is the first page of a French comic (bande dessinée). Read what is printed on it: the name of the series, the volume number and the title of the \
album. Copy only what you can read, in its own spelling. Leave a text empty, or the volume at 0, when it is not printed or not readable: never guess from the drawing or from memory."""

READ_SCHEMA = {"type": "object", "properties": {"series": {"type": "string"}, "volume": {"type": "integer"}, "title": {"type": "string"}},
               "required": ["series", "volume", "title"], "additionalProperties": False}
CHECK_SCHEMA = {"type": "object", "properties": {"answer": {"type": "string", "enum": ["same", "different", "unsure"]}},
                "required": ["answer"], "additionalProperties": False}
CHOOSE_SCHEMA = {"type": "object", "properties": {
    "scores": {"type": "array", "items": {"type": "object", "properties": {"album": {"type": "integer"}, "score": {"type": "integer"}},
                                          "required": ["album", "score"], "additionalProperties": False}},
    "search": {"type": "string"}, "kind": {"type": "string", "enum": list(SEARCHES)}, "volume": {"type": "integer"}},
    "required": ["scores", "search", "kind", "volume"], "additionalProperties": False}


def ways_allowed(settings) -> list[str]:
    return [way for way, switch in SEARCHES.items() if getattr(settings.ai, switch)]


def choose_words(settings) -> str:
    """The instructions to find an album: the fixed ones, and a line for each kind of search that is allowed."""
    ways = [WAYS[way] for way in ways_allowed(settings)]
    return "\n".join([CHOOSE, SEARCH, *ways, 'Else leave "search" empty.'] if ways else [CHOOSE, NO_SEARCH])


def prompts(settings) -> dict[str, str]:
    """The words sent for each action, as they are now (the hints included), for the page: a search is a part of the first ones."""
    from bdnex.importer import cover_finder, cover_readers

    model = Model("", "", "", hints=settings.ai.hints)
    find, check = model.instructions(choose_words(settings)), model.instructions(CHECK)
    out = dict.fromkeys(("find_missing", "change_doubtful", "check_medium"), find) | {"doubt_strong": check, "open_pages": "(nothing is sent to the AI for this: bdnex opens the page and compares the cover by itself)",
                                                                                                                "read_ocr": "(nothing more is sent than the words read, "
                                                                                                                            "with the next question)", "read_picture": model.instructions(READ), "read_cover": model.instructions(cover_readers.READ + cover_readers.WITH_NAME),
           "find_cover": cover_finder.FIND + cover_finder.WITH_NAME}
    return out | {switch: f"(added to the words that find an album, when this is on)\n\n{SEARCH}\n{WAYS[way]}" for way, switch in SEARCHES.items()}


class AiError(RuntimeError):
    """The model cannot be asked at all (no key, a refused key, a wrong model, no answer after several tries): said to the person as it is."""


# ------------------------------------------------------------------------------------------------------------------ the question
@dataclass
class Choice:
    """An album the model may find likely."""

    id: str
    name: str
    url: str = ""
    volume: Optional[int] = None
    title_number: bool = False
    candidate: Any = field(default=None, repr=False)
    score: int = 0  # how likely the model finds it (0-100)
    cover: Optional[float] = None  # how alike its cover and the file's first page are, once compared (the best of its editions, when these were looked at)
    edition: str = ""  # the edition whose cover that is, when it is not the album's own cover


def check_content(name: str, says: str, cover: Optional[float]) -> str:
    return f"The file: {name}\nThe album: {says}\nTheir covers: " + ("not compared" if cover is None else f"{cover:.0f} out of 100 alike")


def choose_content(name: str, choices: list[Choice], before: list[Choice] = (), searches: list[str] = (), read: str = "") -> str:
    lines = [f"The file: {name}"]
    lines += [f"Read on its first page (some letters may be wrong, and not all of it is the title): {read}"] if read else []
    compared = [f"- {c.name}: {c.cover:.0f}" for c in before if c.cover is not None]
    lines += ["Covers already compared:", *compared] if compared else []
    lines += ["Searches already made: " + "; ".join(searches)] if searches else []
    lines += ["The albums:", *(f"{number}. {choice.name}" for number, choice in enumerate(choices, start=1))] if choices else ["No album was found: search with other words."]
    return "\n".join(lines)


def _number(value) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def give_scores(answer: dict, choices: list[Choice]) -> None:
    """Put the scores of an answer on the albums it was shown (a number that is not in the list is no album, an album it does not name stays at 0)."""
    for said in answer.get("scores") or []:
        number = _number(said.get("album")) if isinstance(said, dict) else 0
        if 1 <= number <= len(choices):
            choices[number - 1].score = max(0, min(100, _number(said.get("score"))))


def tokens_of(content: str, instructions: str) -> int:
    """About how many tokens a question is: one per 3 letters, and the form of the answer."""
    return 200 + (len(content) + len(instructions)) // 3


# ------------------------------------------------------------------------------------------------------------------- the models
def _media(picture: bytes) -> str:
    return "image/png" if picture.startswith(b"\x89PNG") else "image/gif" if picture.startswith(b"GIF8") else "image/jpeg"


Question = str | bytes | tuple[bytes, str]  # a text, a picture, or a picture and a text


def _claude_request(model: str, key: str, instructions: str, schema: dict, content: Question) -> tuple[str, dict, dict]:
    picture, text = content if isinstance(content, tuple) else (content, "")
    if isinstance(picture, bytes):
        content = [{"type": "image", "source": {"type": "base64", "media_type": _media(picture), "data": base64.standard_b64encode(picture).decode()}}]
        content += [{"type": "text", "text": text}] if text else []
    return "https://api.anthropic.com/v1/messages", {"x-api-key": key, "anthropic-version": "2023-06-01"}, {
        "model": model, "max_tokens": MAX_TOKENS, "system": instructions, "messages": [{"role": "user", "content": content}],
        "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": schema}}}


def _claude_answer(reply: dict) -> tuple[Optional[str], str]:
    if reply.get("stop_reason") != "end_turn":  # a refusal, a cut answer, one that does not have the form
        return None, str(reply.get("stop_reason"))
    texts = [part["text"] for part in reply.get("content") or [] if part.get("type") == "text"]
    return (texts[-1], "") if texts else (None, "empty answer")


def _openai_request(model: str, key: str, instructions: str, schema: dict, content: Question) -> tuple[str, dict, dict]:
    picture, text = content if isinstance(content, tuple) else (content, "")
    if isinstance(picture, bytes):
        address = f"data:{_media(picture)};base64,{base64.standard_b64encode(picture).decode()}"
        parts = [{"type": "input_image", "detail": "high", "image_url": address}, *([{"type": "input_text", "text": text}] if text else [])]
        content = [{"role": "user", "content": parts}]
    return "https://api.openai.com/v1/responses", {"Authorization": f"Bearer {key}"}, {
        "model": model, "max_output_tokens": MAX_TOKENS, "instructions": instructions, "input": content, "store": False,
        "reasoning": {"effort": "low"}, "text": {"format": {"type": "json_schema", "name": "answer", "strict": True, "schema": schema}}}


def _openai_answer(reply: dict) -> tuple[Optional[str], str]:
    if reply.get("status") != "completed":
        return None, str((reply.get("incomplete_details") or {}).get("reason") or reply.get("status"))
    parts = [part for item in reply.get("output") or [] if item.get("type") == "message" for part in item.get("content") or []]
    if any(part.get("type") == "refusal" for part in parts):
        return None, "refusal"
    texts = [part["text"] for part in parts if part.get("type") == "output_text"]
    return (texts[-1], "") if texts else (None, "empty answer")


PROVIDERS = {"claude": (_claude_request, _claude_answer), "openai": (_openai_request, _openai_answer)}


def _key_and_place(settings, provider: str) -> tuple[str, str]:
    """The key of ``provider`` and where it is: bdnex's own variable, the configuration (when it is this provider's), then the provider's usual variable."""
    places = [(os.environ.get(PROVIDER_KEY_ENV[provider]), f"the variable {PROVIDER_KEY_ENV[provider]}")]
    if settings is not None and settings.ai.provider == provider:
        places = [(os.environ.get(KEY_ENV), f"the variable {KEY_ENV}"), (settings.ai.api_key, "your configuration file"), *places]
    return next(((key.strip(), place) for key, place in places if key and key.strip()), ("", ""))


def key_of(settings, provider: str) -> str:
    return _key_and_place(settings, provider)[0]


def key_place(settings) -> str:
    """Where the key in use is (``""``: there is none), for the Settings page: never the key itself."""
    return _key_and_place(settings, settings.ai.provider)[1] if settings.ai.provider != "none" else ""


def _is_of_the_other(key: str, provider: str) -> bool:
    """A key of Anthropic about to be sent to OpenAI, or the reverse (the provider was changed and not the key): it would only give the key away."""
    return key.startswith("sk-ant-") if provider == "openai" else key.startswith("sk-") and not key.startswith("sk-ant-")


def _message_of(response, key: str) -> str:
    """What the provider says is wrong. It may quote the key back (OpenAI does, in part), and this goes in logs and tasks: no key is left in it."""
    try:
        said = response.json()["error"]["message"]
    except (ValueError, KeyError, TypeError):
        said = ""
    said = str(said).replace(key, "<key>") if key else str(said)
    return re.sub(r"\bsk-[^\s\"',;]+", "<key>", said)[:300]


@dataclass
class Model:
    """One model, and what was spent on it."""

    provider: str
    name: str
    key: str = field(repr=False)
    post: Callable = net.post_json
    sleep: Callable[[float], None] = time.sleep
    spent: float = 0.0
    hints: str = ""  # the person's own advice (`ai.hints`)
    tries: int = TRIES

    def instructions(self, fixed: str) -> str:
        """What the model is told: the fixed words, then the person's hints. The answer's form and what is done with it are not in its hands."""
        hints = self.hints.strip()
        return f"{fixed}\n\nAdvice from the owner of this library, to help you decide (the answers you may give stay the ones above):\n{hints}" if hints else fixed

    @property
    def prices(self) -> tuple[float, float]:
        return PRICES.get(self.name, UNKNOWN_PRICE)

    def cost(self, tokens_in: int, tokens_out: int) -> float:
        return (tokens_in * self.prices[0] + tokens_out * self.prices[1]) / 1e6

    def ask(self, instructions: str, schema: dict, content: Question, more: Optional[dict] = None) -> dict:
        """``content``: the text of the question, a picture, or both. ``{"answer": the object or None, "why": why there is none, "in": tokens, "out": tokens}``. ``more``: what is added to the question (a tool); then ``"reply"`` is all that came back. Raises :class:`AiError` when it is no use to go on."""
        make, read = PROVIDERS[self.provider]
        url, headers, payload = make(self.name, self.key, self.instructions(instructions), schema, content)
        reply = self._send(url, headers, payload | (more or {}))
        usage = reply.get("usage") or {}
        used = {"in": int(usage.get("input_tokens") or 0), "out": int(usage.get("output_tokens") or 0)}
        self.spent += self.cost(used["in"], used["out"])
        text, why = read(reply)
        try:
            answer = json.loads(text) if text is not None else None
        except ValueError:
            answer, why = None, "unreadable answer"
        if answer is not None and not isinstance(answer, dict):
            answer, why = None, "unreadable answer"
        return {"answer": plain(answer), "why": plain(why), **used, **({"reply": reply} if more else {})}

    def _send(self, url: str, headers: dict, payload: dict) -> dict:
        said = ""
        for attempt in range(self.tries):
            if attempt:
                self.sleep(20.0 * attempt)
            try:
                response = self.post(url, payload, headers=headers, timeout=TIMEOUT)
            except requests.RequestException as err:
                said = (str(err) or type(err).__name__).replace(self.key or "\0", "<key>")
                continue
            if response.status_code == 200:
                try:
                    return response.json()
                except ValueError:
                    said = "the answer is not JSON"
                    continue
            said = f"{response.status_code} {_message_of(response, self.key)}".strip()
            if response.status_code in (401, 403):
                raise AiError(f"{self.provider} refused the API key ({said}).")
            if response.status_code not in (408, 409, 429) and response.status_code < 500:
                raise AiError(f"{self.provider} did not accept the question for {self.name} ({said}).")
        raise AiError(f"{self.provider} does not answer ({said}). What was decided is kept: run it again later.")


def plain(said: Any) -> Any:
    """What a model said (a text, or an object that holds some), fit to be stored, shown and printed: a model can write anything. Half a character (which no file can
    hold) and a mark that hides or turns the text round go, and a line end or a terminal's control code is a space."""
    if isinstance(said, dict):
        return {key: plain(value) for key, value in said.items()}
    if isinstance(said, list):
        return [plain(value) for value in said]
    if not isinstance(said, str):
        return said
    kinds = ((c, unicodedata.category(c)) for c in said)
    return "".join(" " if kind in ("Cc", "Zl", "Zp") else c for c, kind in kinds if kind not in ("Cs", "Cf"))


def model_for(settings, need_key: bool = True, provider: str = "") -> Model:
    """The model the configuration names. Raises :class:`AiError` with what is missing. ``need_key=False``: for a preview, which asks nothing. ``provider``: this one,
    chosen for one question (when it is not the one of the configuration: its small model, and the key of its usual variable)."""
    chosen = provider in ("", settings.ai.provider)
    provider = provider or settings.ai.provider
    if provider == "none":
        raise AiError("no AI is set: put `ai.provider: claude` or `openai` in your configuration (or on the Settings page).")
    key = key_of(settings, provider)
    if need_key and not key and not chosen:
        raise AiError(f"no API key for {provider}: choose it on the AI page, or set {PROVIDER_KEY_ENV[provider]}.")
    if need_key and not key:
        raise AiError(f"no API key for {provider}: type it on the Settings page, or set {KEY_ENV} (or `ai.api_key` in your configuration file).")
    if need_key and _is_of_the_other(key, provider):
        raise AiError(f"the API key in {key_place(settings)} is not one of {provider}: nothing was sent. Change the key or `ai.provider`.")
    return Model(provider, chosen and settings.ai.model.strip() or SMALL[provider], key, hints=settings.ai.hints)


# ------------------------------------------------------------------------------------------------------- the albums and their covers
def cover_of(library, source, settings, source_id: str, candidate=None, download: bool = True) -> Optional[bytes]:
    """The cover of an album: the saved one, else requested (a plain cover request at the address known or guessed; the page is never read for it)."""
    from bdnex.importer import candidates, covers

    known = library.find_album(source.name, source_id)
    album = library.get_album(known) if known is not None else None
    data = candidates.saved_cover(source, settings, source_id, album)
    fetch = getattr(source, "fetch_cover", None)
    if data is not None or not download or candidate is None or fetch is None:
        return data
    try:
        data = fetch((album or {}).get("cover_url") or source.guess_cover_url(candidate))
        covers.check_cover_image(data)
        return data
    except (covers.CoverError, *source.fetch_errors) as err:
        logger.debug(f"no cover for {source_id} ({err})")
        return None


def as_a_file(words: str) -> str:
    """Words to search as the matcher takes them, a file name: a `/` would make a folder of the first ones, and what follows the last dot is dropped."""
    return words.replace("/", " ").replace("\\", " ") + ".cbz"


def another_volume(path: str, choice: Choice) -> bool:
    """The file's name says another volume than the album's: covers of one series look alike, so neither the model's word nor the cover is enough against it.
    A number of four figures or more (``scan_0042``) is a scanner's count, not a volume."""
    from bdnex.importer import matching

    wanted = matching.volumes_for(path)
    if not wanted or choice.volume is None or choice.volume in wanted or choice.title_number:
        return False
    numbers = re.findall(r"\d+", matching.query_from_filename(path))
    return matching.explicit_volume(path) is not None or any(len(number) < 4 for number in numbers)


@dataclass
class Wanted:
    """A search the model asks for."""

    way: str  # a key of SEARCHES
    words: str
    volume: int = 0


def wanted_search(answer: dict, settings) -> Optional[Wanted]:
    words, way = str(answer.get("search") or "").strip()[:200], answer.get("kind") or "any"
    return Wanted(way, words, _number(answer.get("volume"))) if words and way in ways_allowed(settings) else None


ONE_SHOT = re.compile(r"\b(?:os|one[ ]?shot)\b", re.I)


class Finder:
    """Where the albums a model chooses among come from: the matcher first, then what a person does when it fails: the series alone, the one-shots alone, a
    simpler title. All of it is in the album list. ``pages``: a page of the site may be read when that is not enough (a series' albums, the cover of a likely album)."""

    def __init__(self, library, source, settings, pages: bool = True, without: str = ""):
        self.library, self.source, self.settings, self.pages, self.without = library, source, settings, pages, without
        self._albums = None
        self._language: Any = False  # the folder of the OCR language file: not looked for yet

    @property
    def albums(self):
        if self._albums is None and hasattr(self.source, "catalogue"):
            from bdnex.importer.album_search import AlbumList

            self._albums = AlbumList(self.source)
        return self._albums

    def choices(self, found: list, seen: set) -> list[Choice]:
        """The first albums of ``found`` (``(candidate, its number is in its title)``) that were not shown yet."""
        fresh = {c.source_id: (c, number) for c, number in reversed(found) if c.source_id not in seen and c.source_id != self.without}
        order = [i for i in dict.fromkeys(c.source_id for c, _ in found) if i in fresh][:CANDIDATES]
        return [Choice(i, self.name_of(c), c.url, c.volume, number, c) for i, (c, number) in ((i, fresh[i]) for i in order)]

    def name_of(self, candidate) -> str:
        """An album as the model reads it: ``Nains, tome 1: Redwin de la Forge (2015, Soleil)``; the year and the publisher only when its page was read."""
        info = self.source.partial_info(candidate)
        name = f"{info.series.name}, tome {info.volume}: {info.title}" if info.series is not None else f"{info.title} (no volume number)"
        facts = getattr(self.source, "facts_of", lambda c: None)(candidate) or {}
        more = ", ".join(str(facts[key]) for key in ("year", "publisher") if facts.get(key))
        return name + (f" ({more})" if more else "")

    def matched(self, path: str) -> list:
        from bdnex.importer import matching

        return [(m.candidate, m.title_number) for m in matching.find_matches(self.source, path, limit=CANDIDATES + 1)]

    def again(self, path: str, wanted: Optional[Wanted]) -> list:
        """What the search the model asks for finds, and what the file's own name does as a series or as a one-shot: the best of each first."""
        from bdnex.importer import matching

        allowed, volumes = ways_allowed(self.settings), matching.volumes_for(path)
        lists = []
        if wanted:
            volumes = volumes or ([wanted.volume] if wanted.volume > 0 else [])
            lists.append(self.series(wanted.words, path, volumes) if wanted.way == "series" else self.oneshots(wanted.words) if wanted.way == "oneshot"
                         else self.matched(as_a_file(wanted.words)))
        if "series" in allowed:
            lists += [self.series(name, path, volumes) for name in series_names(path)]
        title = matching.query_from_filename(path)
        if "oneshot" in allowed and (ONE_SHOT.search(title) or not volumes):
            lists.append(self.oneshots(ONE_SHOT.sub(" ", title)))
        return [one for row in itertools.zip_longest(*lists) for one in row if one is not None]

    def printed(self, series: str, volume: int, title: str) -> list:
        """What the words printed on the page find: the volume of the series, the album of that name, the one-shot of that title."""
        words = " ".join(part for part in (series, str(volume) if volume > 0 else "", title) if part)
        lists = [self.series(series, as_a_file(words), [volume] if volume > 0 else []) if series else [], self.matched(as_a_file(words)), self.oneshots(title or series)]
        return [one for row in itertools.zip_longest(*lists) for one in row if one is not None]

    def ocr(self, page: bytes) -> str:
        from bdnex.importer import ocr

        if self._language is False:
            self._language = ocr.language_folder(self.settings)
        return ocr.read(page, self._language) if self._language else ""

    def series(self, name: str, path: str, volumes: list[int]) -> list:
        """The albums of the series called ``name`` (the two nearest names): the volumes asked for when there are, else those whose name is nearest the file's."""
        from rapidfuzz import fuzz

        from bdnex.importer import matching
        from bdnex.importer.source import display_name
        from bdnex.library.query import fold

        if self.albums is None or not hasattr(self.source, "albums_in"):
            return []
        out = []
        for series, _ in self.albums.search_series(name, 2)[0]:
            try:
                albums = self.source.albums_in(series, pages=self.pages)
            except (*self.source.fetch_errors, OSError) as err:
                logger.debug(f"the albums of {series.url} are not known ({err})")
                continue
            title = fold(matching.query_from_filename(path))
            albums = sorted(albums, key=lambda c: -fuzz.token_set_ratio(title, fold(display_name(c))))
            out.append([c for c in albums if c.volume in volumes] or albums)
        return [(c, False) for row in itertools.zip_longest(*out) for c in row if c is not None]

    def oneshots(self, title: str) -> list:
        """The albums that are in no series whose name looks like ``title``."""
        if self.albums is None:
            return []
        return [(c, False) for c, _ in self.albums.search(" ".join(title.split()), 60)[0] if self.source.partial_info(c).series is None]

    def cover(self, choice: Choice) -> Optional[bytes]:
        """The cover of a likely album. Its guessed address is wrong for one album in five: the album's page says the real one."""
        data = cover_of(self.library, self.source, self.settings, choice.id, choice.candidate)
        if data is not None or not (self.pages and self.settings.ai.open_pages and hasattr(self.source, "cover_url_of")):
            return data
        from bdnex.importer import covers

        try:
            url = self.source.cover_url_of(choice.candidate)
            data = self.source.fetch_cover(url) if url else None
            covers.check_cover_image(data)
            return data
        except (covers.CoverError, *self.source.fetch_errors) as err:
            logger.debug(f"no cover on the page of {choice.url} ({err})")
            return None

    def compare(self, choice: Choice, page: bytes) -> None:
        """Put on ``choice`` how alike its cover and the file's first page are, by bdnex's own comparison (``None`` stays: it could not be told)."""
        choice.cover = alike(page, self.cover(choice))

    def compare_editions(self, choice: Choice, page: bytes, enough: float) -> bool:
        """A reprint often has another cover than the one the site shows for the album: go through the covers of its editions, in the site's order, until one is the file's
        (``enough`` or more), as the import's cover vote does. The best goes on ``choice``. The album's page is read for them only when pages may be opened."""
        from bdnex.importer import covers
        from bdnex.library import editions

        if choice.candidate is None:
            return False
        album = editions.record_of(self.library, self.source.name, choice.candidate)
        if editions.unknown(self.library, album):
            if not (self.pages and self.settings.ai.open_pages and hasattr(self.source, "cover_url_of")):
                return False
            try:
                self.source.cover_url_of(choice.candidate)  # (it reads the page, and keeps it)
            except self.source.fetch_errors as err:
                logger.debug(f"the editions of {choice.url} are not known ({err})")
                return False
        listed = editions.editions_of(self.library, album)
        for edition in listed if len(listed) > 1 else []:
            kept = editions.cover_file(self.settings, album, edition)
            try:
                data = kept.read_bytes() if kept else self.source.fetch_cover(edition["cover_url"]) if edition.get("cover_url") else b""
                if data:
                    covers.check_cover_image(data)
            except (covers.CoverError, OSError, *self.source.fetch_errors) as err:
                logger.debug(f"no cover for the edition {edition.get('id')} of {choice.url} ({err})")
                continue
            score = alike(page, data)
            if score is not None and score > (choice.cover if choice.cover is not None else -1.0):
                choice.cover, choice.edition = score, editions.name(edition)
            if score is not None and score >= enough:
                return True
        return False


def alike(page: bytes, cover: Optional[bytes]) -> Optional[float]:
    from bdnex.importer import covers

    if not cover:
        return None
    try:
        return covers.sift_similarity(page, cover)
    except covers.CoverUnavailable:
        raise AiError("covers cannot be compared here (OpenCV does not load), and nothing is linked without that.") from None
    except covers.CoverError as err:
        logger.debug(f"cover not compared ({err})")
        return None


def series_names(path: str) -> list[str]:
    """What may be the name of the series in a file's name, its own title left out: the words before the volume, those before the first ` - `, the folder."""
    from bdnex.importer import matching

    stem = os.path.splitext(os.path.basename(path))[0]
    lead = " ".join(itertools.takewhile(lambda word: not re.fullmatch(r"\d{1,3}", word), matching.query_from_filename(path).split()))
    parts = re.split(r"\s+-\s+|_-_", stem, maxsplit=1)
    folder = os.path.basename(os.path.dirname(path))
    names = [lead, matching.query_from_filename(parts[0] + ".x") if len(parts) > 1 else "", matching.query_from_filename(folder + ".x") if folder else ""]
    return list(dict.fromkeys(name for name in (" ".join(ONE_SHOT.sub(" ", n).split()) for n in names) if len(name) >= 2))


@dataclass
class Decision:
    choice: Optional[Choice]  # the album it says the file is (``None``: none, or it cannot tell)
    why: str = ""
    shown: list[Choice] = field(default_factory=list)  # the albums looked at, with their scores
    searches: list[str] = field(default_factory=list)
    read: str = ""  # what was read on the page
    unanswered: bool = False  # no answer came (refused, or cut short): nothing is known of the file


def winner(shown: list[Choice], enough: float) -> Optional[Choice]:
    """The album whose cover is the file's, by the rule of the import's own cover vote: alike enough, and clearly more than any other. An album that could not be compared
    and is likelier by its name could be the right one: nobody wins then. An album the model is sure of (:data:`SURE`) needs a little less, and the same lead."""
    from bdnex.importer.session_vote import LEAD

    ranked = sorted((c for c in shown if c.cover is not None), key=lambda c: -c.cover)
    if ranked and ranked[0].score >= SURE:
        enough = min(enough, SURE_COVER)
    if not ranked or ranked[0].cover < enough or (len(ranked) > 1 and ranked[0].cover - ranked[1].cover < LEAD):
        return None
    return None if any(c.cover is None and c.score >= LIKELY and c.score > ranked[0].score for c in shown) else ranked[0]


def weak(score: int, cover: Optional[float]) -> bool:
    """The album won by its cover, but neither its names nor its cover is sure."""
    return score < SURE and (cover or 0.0) < WEAK_COVER


def suggestion(albums: list[dict], enough: float) -> Optional[dict]:
    """The album to suggest for a file that none was linked to, of the ones looked at (``{"score", "cover", ...}``): sure by its names though its cover does not agree (a reprint, a
    scan with its spine), or by its cover though something else spoke against it. A sure name goes first: two volumes of
    a series can have covers alike at 45%. Never linked by itself: of ten such albums, about half are the right one."""
    likely = [a for a in albums if a["score"] >= SURE or (a["cover"] or 0.0) >= enough]
    return max(likely, key=lambda a: (a["score"] >= SURE, (a["cover"] or 0.0) >= enough, a["score"], a["cover"] or 0.0)) if likely else None


def read_picture(model: Model, page: bytes) -> dict:
    """What the model reads on the first page, made small: ``{"series", "volume", "title"}``, ``{}`` when there is nothing."""
    from bdnex import pictures

    small = pictures.for_reading(page, WIDTH)
    answer = (model.ask(READ, READ_SCHEMA, small[0])["answer"] if small else None) or {}
    read = {"series": str(answer.get("series") or "").strip()[:100], "volume": max(0, _number(answer.get("volume"))), "title": str(answer.get("title") or "").strip()[:100]}
    return read if read["series"] or read["title"] else {}


class _Hunt:
    """The search for the album of one file: what was shown, compared and searched so far."""

    def __init__(self, model: Model, finder: Finder, path: str, page: bytes):
        self.model, self.finder, self.path, self.page = model, finder, path, page
        self.name = os.path.join(os.path.basename(os.path.dirname(path)), os.path.basename(path))
        self.shown: list[Choice] = []
        self.searches: list[str] = []
        self.wanted: Optional[Wanted] = None
        self.read = ""  # what was read on the page

    def fresh(self, found: list) -> list[Choice]:
        return self.finder.choices(found, {c.id for c in self.shown})

    def again(self) -> list[Choice]:
        """The albums of the search that was asked for, and of the file's own name."""
        if self.wanted:
            self.searches.append(self.wanted.words)
        return self.fresh(self.finder.again(self.path, self.wanted))

    def ask(self, batch: list[Choice]) -> Optional[Decision]:
        """One question about the albums of ``batch``, then the covers of the likely ones. ``None``: go on."""
        settings = self.finder.settings
        reply = self.model.ask(choose_words(settings), CHOOSE_SCHEMA, choose_content(self.name, batch, self.shown, self.searches, self.read))
        if reply["answer"] is None:
            return Decision(None, reply["why"] or "no answer", unanswered=True)
        give_scores(reply["answer"], batch)
        for choice in batch:
            if another_volume(self.path, choice):  # the file's name says another: covers of one series look alike, so it is not even compared
                choice.score = 0
        self.shown += batch
        likely, enough = sorted((c for c in batch if c.score >= LIKELY), key=lambda c: -c.score)[:COMPARED], settings.match.cover_vote_import_min
        for choice in likely:
            self.finder.compare(choice, self.page)
        if not any((c.cover or 0.0) >= enough for c in self.shown):  # no album's own cover is the file's, but a reprint's may be
            any(self.finder.compare_editions(choice, self.page, enough) for choice in likely)  # (it stops at the first that is)
        found = winner(self.shown, enough)
        self.wanted = wanted_search(reply["answer"], settings)
        return Decision(found) if found else None

    def last_look(self) -> Optional[Decision]:
        """No likely album has the file's cover: compare those of the next ones too. How likely the model finds an album changes from one run to the next (35, then 5 for the right
        one), and comparing is free. Not the ones at 0, which it ruled out, or which are another volume than the file's name says."""
        rest = sorted((c for c in self.shown if 0 < c.score < LIKELY and c.cover is None), key=lambda c: -c.score)[:COMPARED]
        for choice in rest:
            self.finder.compare(choice, self.page)
        found = winner(self.shown, self.finder.settings.match.cover_vote_import_min) if rest else None
        return Decision(found) if found else None

    def nothing(self) -> Decision:
        likely = ", ".join(f"{c.name} {c.score}% likely, cover " + ("not compared" if c.cover is None else f"{c.cover:.0f}% alike")
                           for c in sorted(self.shown, key=lambda c: (-c.score, -(c.cover or 0)))[:3] if c.score)
        return Decision(None, (f"no cover agrees among the {len(self.shown)} albums looked at" if self.shown else "no album found") + (f"; the likeliest: {likely}" if likely else "")
                        + ("; also searched " + ", ".join(f"\u201c{words[:60]}\u201d" for words in self.searches) if self.searches else ""))


def choose(model: Model, finder: Finder, path: str, page: bytes) -> Decision:
    """Which album is the file at ``path`` (``page``: its first page)? The model says which of the matcher's albums are likely by their names, their covers are compared one by one,
    and while none is the file's the list is searched again; when the names find nothing, with the words read on the page: here (OCR), then by the model, each when it is allowed."""
    hunt = _Hunt(model, finder, path, page)
    decision = _hunt(hunt)
    decision.shown, decision.searches, decision.read = hunt.shown, hunt.searches, hunt.read
    return decision


def _hunt(hunt: _Hunt) -> Decision:
    model, finder, path, page, settings = hunt.model, hunt.finder, hunt.path, hunt.page, hunt.finder.settings
    for question in range(QUESTIONS):
        batch = (hunt.fresh(finder.matched(path)) if not question else []) or hunt.again()
        if not batch and (question or not ways_allowed(settings)):  # (nothing for its name: it is still asked what to search, once)
            break
        done = hunt.ask(batch)
        if done:
            return done
        if question and hunt.wanted is None:
            break
    done = hunt.last_look()
    if done:
        return done
    for allowed, reader in ((settings.ai.read_ocr, lambda: {"title": finder.ocr(page)}), (settings.ai.read_picture, lambda: read_picture(model, page))):
        read = {"series": "", "volume": 0, "title": "", **reader()} if allowed else {}
        words = " ".join(str(part) for part in read.values() if part)
        if not words or words == hunt.read:
            continue
        hunt.read, hunt.wanted = words, None
        batch = hunt.fresh(finder.printed(**read))
        if not batch and not ways_allowed(settings):
            continue
        done = hunt.ask(batch)
        if not done and hunt.wanted:  # (what was read, put right by the model: `LESNAINS` is `Les Nains`)
            batch = hunt.again()
            done = hunt.ask(batch) if batch else None
        if done:
            return done
    return hunt.nothing()
