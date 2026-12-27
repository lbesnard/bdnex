"""A language model that looks at covers, as you do: which of these albums is this file? Is this the right album?

Two providers, Claude and OpenAI, asked through ``bdnex/net.py`` with one key each and nothing to install. A question is a few pictures (the file's
first page, the covers of the albums) and a few lines of text; the answer is a small JSON object whose form the provider enforces.

What the model may do is the table :data:`ACTIONS`: one switch each in the ``ai`` section of the configuration, so also on the Settings page. What it can
**never** do has no switch, because there is no code for it: confirm a file (green is yours), unlink one, change or delete a comic file, decide a duplicate.
What it links is cyan. The command is ``bdnex review --ai`` (``ui/review_ai.py``).
"""

from __future__ import annotations

import base64
import json
import logging
import math
import os
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

import requests

from bdnex import net

logger = logging.getLogger(__name__)

MATCHED, ASKED = "ai_matched", "ai_asked"  # the marks of a file: the model that chose its album; the model that was asked (so that it is not paid for twice)
ACTIONS = (  # (the switch in the `ai` section, what it lets the model do)
    ("find_missing", "find the album of a file that has none"),
    ("change_doubtful", "link a doubtful (red) file to another album, or say the album it has is right"),
    ("check_medium", "the same with a medium (orange) match, which turns red when it cannot confirm it"),
    ("search_again", "search the album list again with a title it reworded"),
    ("doubt_strong", "turn an auto matched (cyan) file red when its album looks wrong"),
)

KEY_ENV = "BDNEX_AI_API_KEY"
PROVIDER_KEY_ENV = {"claude": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}
SMALL = {"claude": "claude-haiku-5-5", "openai": "gpt-6-luna"}
PRICES = {  # dollars per million tokens (in, out), read on 2026-12-27: platform.claude.com/docs/en/about-claude/pricing, developers.openai.com/api/docs/pricing
    "claude-haiku-5-5": (0.10, 0.50), "claude-sonnet-5-6": (2.0, 10.0), "claude-opus-5-6": (4.0, 20.0),
    "gpt-6-luna": (0.10, 0.50), "gpt-6.1-terra": (1.0, 5.0), "gpt-6.2-sol": (2.0, 10.0), "gpt-6.3-astra": (8.0, 40.0)}
UNKNOWN_PRICE = (10.0, 50.0)  # a model that is not in the table counts as a dear one: the limit then stops too early, never too late

WIDTH = 600  # pixels of the pictures that are sent
CANDIDATES = 6  # albums to choose among
MAX_TOKENS = 4000  # of an answer, its thinking included
GUESSED_OUTPUT = 400  # tokens of an answer, for the estimates
TIMEOUT = 120
TRIES = 3

CHECK = """You check a library of French comics (bandes dessinées). The first picture is the first page of a file, the second the cover of the album \
the file is linked to. Is the file that album?
"same": the same album. A reprint may have another cover: say "same" then only if the title and volume you can read agree.
"different": another album, another volume of the series included. Volumes of a series share a layout: read the title and the number.
"unsure": you cannot tell. A person will look: a wrong "same" costs more than an "unsure"."""

CHOOSE = """You match the files of a library of French comics (bandes dessinées) with albums. The first picture is the first page of a file; the \
others are the covers of numbered candidate albums. Which one is the file?
Answer with its number only when the cover, or the title and volume you can read, says so. Volumes of a series share a layout: read the title and \
the number. Answer 0 when none of them is it or you cannot tell: a person will look, and a wrong album costs more than a 0.
With a 0 you may give in "search" the words to look the album up by: series, volume number, title, as printed on the file's page. Else leave it empty."""

PROMPTS = (("When it finds the album of a file, or corrects it", CHOOSE), ("When it checks an auto matched (cyan) file", CHECK))  # as the Settings page shows them

CHECK_SCHEMA = {"type": "object", "properties": {"answer": {"type": "string", "enum": ["same", "different", "unsure"]}},
                "required": ["answer"], "additionalProperties": False}
CHOOSE_SCHEMA = {"type": "object", "properties": {"choice": {"type": "integer"}, "search": {"type": "string"}},
                 "required": ["choice", "search"], "additionalProperties": False}


class AiError(RuntimeError):
    """The model cannot be asked at all (no key, a refused key, a wrong model, no answer after several tries): said to the person as it is."""


# ------------------------------------------------------------------------------------------------------------------ the question
@dataclass
class Choice:
    """An album the model may choose. ``picture``: its cover made small, ``b""`` when there is none."""

    id: str
    name: str
    picture: bytes
    url: str = ""
    volume: Optional[int] = None
    title_number: bool = False


def small(picture: Optional[bytes]) -> bytes:
    """The picture as it is sent: at most :data:`WIDTH` pixels wide, ``b""`` when it cannot be read."""
    from bdnex import pictures

    made = pictures.for_reading(picture, WIDTH) if picture else None
    return made[0] if made else b""


def check_content(name: str, page: bytes, says: str, cover: bytes) -> list:
    return [f"The file: {name}", page, f"The album: {says}", cover]


def choose_content(name: str, page: bytes, choices: list[Choice]) -> list:
    content: list = [f"The file: {name}", page]
    for number, choice in enumerate(choices, start=1):
        content += [f"Album {number}: {choice.name}" + ("" if choice.picture else " (its cover is not known)"), choice.picture]
    return content


def picked(answer: Optional[dict], choices: list) -> Any:
    """The choice an answer names, ``None`` for none (a number that is not in the list is none)."""
    number = (answer or {}).get("choice", 0)
    return choices[number - 1] if isinstance(number, int) and 1 <= number <= len(choices) else None


def tokens_of(content: list, instructions: str) -> int:
    """About how many tokens a question is: one per 28 x 28 pixels of a picture, one per 3 letters of text."""
    from bdnex.importer import covers

    total = 200 + len(instructions) // 3
    for part in content:
        if isinstance(part, str):
            total += len(part) // 3
        elif part:
            width, height = covers.image_size(part) or (WIDTH, WIDTH * 3 // 2)
            total += math.ceil(width / 28) * math.ceil(height / 28)
    return total


# ------------------------------------------------------------------------------------------------------------------- the models
def _media(picture: bytes) -> str:
    return "image/png" if picture.startswith(b"\x89PNG") else "image/gif" if picture.startswith(b"GIF8") else "image/jpeg"


def _claude_request(model: str, key: str, instructions: str, schema: dict, content: list) -> tuple[str, dict, dict]:
    parts = [{"type": "text", "text": p} if isinstance(p, str) else
             {"type": "image", "source": {"type": "base64", "media_type": _media(p), "data": base64.standard_b64encode(p).decode()}} for p in content if p]
    return "https://api.anthropic.com/v1/messages", {"x-api-key": key, "anthropic-version": "2023-06-01"}, {
        "model": model, "max_tokens": MAX_TOKENS, "system": instructions, "messages": [{"role": "user", "content": parts}],
        "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": schema}}}


def _claude_answer(reply: dict) -> tuple[Optional[str], str]:
    if reply.get("stop_reason") != "end_turn":  # a refusal, a cut answer, one that does not have the form
        return None, str(reply.get("stop_reason"))
    texts = [part["text"] for part in reply.get("content") or [] if part.get("type") == "text"]
    return (texts[-1], "") if texts else (None, "empty answer")


def _openai_request(model: str, key: str, instructions: str, schema: dict, content: list) -> tuple[str, dict, dict]:
    parts = [{"type": "input_text", "text": p} if isinstance(p, str) else
             {"type": "input_image", "detail": "high", "image_url": f"data:{_media(p)};base64,{base64.standard_b64encode(p).decode()}"} for p in content if p]
    return "https://api.openai.com/v1/responses", {"Authorization": f"Bearer {key}"}, {
        "model": model, "max_output_tokens": MAX_TOKENS, "instructions": instructions, "input": [{"role": "user", "content": parts}], "store": False,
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


def _message_of(response) -> str:
    try:
        said = response.json()["error"]["message"]
    except (ValueError, KeyError, TypeError):
        said = ""
    return str(said)[:300]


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

    def instructions(self, fixed: str) -> str:
        """What the model is told: the fixed words, then the person's hints. The answer's form and what is done with it are not in its hands."""
        hints = self.hints.strip()
        return f"{fixed}\n\nAdvice from the owner of this library, to help you decide (the answers you may give stay the ones above):\n{hints}" if hints else fixed

    @property
    def prices(self) -> tuple[float, float]:
        return PRICES.get(self.name, UNKNOWN_PRICE)

    def cost(self, tokens_in: int, tokens_out: int) -> float:
        return (tokens_in * self.prices[0] + tokens_out * self.prices[1]) / 1e6

    def ask(self, instructions: str, schema: dict, content: list) -> dict:
        """``{"answer": the object or None, "why": why there is none, "in": tokens, "out": tokens}``. Raises :class:`AiError` when it is no use to go on."""
        make, read = PROVIDERS[self.provider]
        url, headers, payload = make(self.name, self.key, self.instructions(instructions), schema, content)
        reply = self._send(url, headers, payload)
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
        return {"answer": answer, "why": why, **used}

    def _send(self, url: str, headers: dict, payload: dict) -> dict:
        said = ""
        for attempt in range(TRIES):
            if attempt:
                self.sleep(20.0 * attempt)
            try:
                response = self.post(url, payload, headers=headers, timeout=TIMEOUT)
            except requests.RequestException as err:
                said = str(err) or type(err).__name__
                continue
            if response.status_code == 200:
                try:
                    return response.json()
                except ValueError:
                    said = "the answer is not JSON"
                    continue
            said = f"{response.status_code} {_message_of(response)}".strip()
            if response.status_code in (401, 403):
                raise AiError(f"{self.provider} refused the API key ({said}).")
            if response.status_code not in (408, 409, 429) and response.status_code < 500:
                raise AiError(f"{self.provider} did not accept the question for {self.name} ({said}).")
        raise AiError(f"{self.provider} does not answer ({said}). What was decided is kept: run it again later.")


def model_for(settings, need_key: bool = True) -> Model:
    """The model the configuration names. Raises :class:`AiError` with what is missing. ``need_key=False``: for a preview, which asks nothing."""
    provider = settings.ai.provider
    if provider == "none":
        raise AiError("no AI is set: put `ai.provider: claude` or `openai` in your configuration (or on the Settings page).")
    key = key_of(settings, provider)
    if need_key and not key:
        raise AiError(f"no API key for {provider}: type it on the Settings page, or set {KEY_ENV} (or `ai.api_key` in your configuration file).")
    if need_key and _is_of_the_other(key, provider):
        raise AiError(f"the API key in {key_place(settings)} is not one of {provider}: nothing was sent. Change the key or `ai.provider`.")
    return Model(provider, settings.ai.model.strip() or SMALL[provider], key, hints=settings.ai.hints)


# ------------------------------------------------------------------------------------------------------------- what it is shown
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


def choices_for(library, source, settings, name: str, limit: int = CANDIDATES, seen: frozenset = frozenset(), download: bool = True) -> list[Choice]:
    """The albums the matcher finds for a file name (or a title the model reworded), less the ones already ``seen``, with their covers."""
    from bdnex.importer import matching

    found = [m for m in matching.find_matches(source, name, limit=limit + len(seen)) if m.candidate.source_id not in seen]
    return [Choice(m.candidate.source_id, m.candidate.name, small(cover_of(library, source, settings, m.candidate.source_id, m.candidate, download)),
                   m.candidate.url, m.candidate.volume, m.title_number) for m in found[:limit]]


def as_a_file(words: str) -> str:
    """Words to search as the matcher takes them, a file name: a `/` would make a folder of the first ones, and what follows the last dot is dropped."""
    return words.replace("/", " ").replace("\\", " ") + ".cbz"


def another_volume(path: str, choice: Choice) -> bool:
    """The file's name says another volume than the album's: covers of one series look alike, so the model's word is not enough against it."""
    from bdnex.importer import matching

    wanted = matching.volumes_for(path)
    return bool(wanted) and choice.volume is not None and choice.volume not in wanted and not choice.title_number


@dataclass
class Decision:
    choice: Optional[Choice]  # the album it says the file is (``None``: none, or it cannot tell)
    why: str = ""


def choose(model: Model, library, source, settings, path: str, page: bytes) -> Decision:
    """Which album is the file at ``path`` (``page``: its first page, made small)? One question, and a second one after a search of the model's own."""
    name = os.path.join(os.path.basename(os.path.dirname(path)), os.path.basename(path))
    choices = choices_for(library, source, settings, path)
    words = ""
    if choices:
        reply = model.ask(CHOOSE, CHOOSE_SCHEMA, choose_content(name, page, choices))
        chosen, words = picked(reply["answer"], choices), str((reply["answer"] or {}).get("search") or "").strip()
        if chosen is None and not words:
            return Decision(None, reply["why"] or "none of the albums found is it, or it cannot tell")
    else:
        chosen = None
    if chosen is None and words and settings.ai.search_again:
        more = choices_for(library, source, settings, as_a_file(words[:200]), seen=frozenset(c.id for c in choices))
        if more:
            reply = model.ask(CHOOSE, CHOOSE_SCHEMA, choose_content(name, page, more))
            chosen = picked(reply["answer"], more)
    if chosen is None:
        return Decision(None, f"not found, also as \u201c{words[:80]}\u201d" if words and settings.ai.search_again else "no album found")
    if another_volume(path, chosen):
        return Decision(None, f"it chose tome {chosen.volume} ({chosen.name}), the file's name says another")
    return Decision(chosen)
