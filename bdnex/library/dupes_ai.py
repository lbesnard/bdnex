"""The AI on the Duplicates page (``bdnex duplicates --ai``): which groups of copies can be settled without you, one kept and the others to the trash.

Most of it is rules, and the rules are bdnex's: the files are on one album, their first pages are alike (measured here, the model sees no picture), and the best score
is kept (``versions.scores``). That is the evidence that they are copies. The model does not confirm it (names prove little: asked to, it doubted every file without tags); it looks
for what contradicts it in the names and the tags. Whatever it finds is left for you, and so is a group whose covers differ, which may be a wrong match.

Asking changes nothing: the answers are kept beside the library (``<library>.ai-duplicates.jsonl``), you look at the list, and only then :func:`dupes.apply` does it. An
answer holds for the files as they were: once one of them changed, it is not one any more.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path
from typing import Any, Optional

from bdnex import versions
from bdnex.formatting import human_size
from bdnex.importer import ai, covers
from bdnex.library import dupes

logger = logging.getLogger(__name__)

SAME, LEFT = "same", "left"  # what is kept of a group: can be settled, or is yours
RULES = (  # what bdnex does by itself, shown beside the prompt
    "Only files linked to the same album, with the same cover (bdnex compares the pictures of the first pages). Different covers may be a wrong match: left for you.",
    "The best score is kept: sharpness, size, format, and a little the pages. When another file has over 10% more pages than the best one: left for you. A CBZ or CBR is preferred to a PDF, unless the PDF is at least 20% bigger.",
    "A damaged file is never the one kept when there is a good copy.",
    "The AI looks for what contradicts that in the names and the tags (another volume, title, edition or language): then the group is left for you.",
    "Nothing goes to the trash before you confirm the list, and the Trash page restores it.",
)
PROMPT = """You help to tidy a library of French comics (bandes dessinées). You are given files that bdnex found to be copies of one book: they are linked to the same album of \
Bédéthèque and the pictures of their covers agree. bdnex compares their numbers of pages itself. Your part is to look for what contradicts that, in their names and in what their own tags say.
"different": something says, or may well say, another series, another volume, another title, another edition (noir et blanc, édition spéciale, intégrale), another language, or only a \
part of the book. Quote it in "why".
"same": nothing does. What is missing contradicts nothing (no tags, a short name), and neither does another format, size, scanner's name, spelling or way to write the title.
"why" is one short sentence for the person who reads your answer, always in English, even when the names and titles are French (quote a title as it is written)."""
SCHEMA = {"type": "object", "properties": {"answer": {"type": "string", "enum": ["same", "different"]}, "why": {"type": "string", "description": "one short sentence, in English"}},
          "required": ["answer", "why"], "additionalProperties": False}


class Kept:
    """The answers, one JSON line each; the last one on a group counts."""

    def __init__(self, settings):
        self.path = Path(str(settings.library_path) + ".ai-duplicates.jsonl")
        self.all: dict[str, dict[str, Any]] = {}
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except OSError:
            lines = []
        for line in lines:
            try:
                entry = json.loads(line)
                self.all[entry["key"]] = entry
            except (ValueError, KeyError, TypeError):  # the last line of a run that was killed
                continue

    def add(self, entry: dict[str, Any]) -> None:
        self.all[entry["key"]] = entry
        with self.path.open("a", encoding="utf-8") as out:
            out.write(json.dumps(entry) + "\n")  # (plain ASCII: a file name can hold what a text file cannot)


class Group:
    """An open group and what the rules say of it. ``mine``: why it is left for a person (empty: it is not, as far as the library alone can tell)."""

    def __init__(self, library, settings, key: str, rows: list[dict[str, Any]]):
        self.key, self.rows = key, rows
        advice = dupes.suggest(library, settings, rows)
        self.best = next(row for row in rows if row["id"] == advice["file_id"])
        self.others = [row for row in rows if row is not self.best]
        self.reason, self.scores = advice["reason"], advice["scores"]
        self.answers = dupes.answers(library, settings, rows, self.best["id"])
        album = dupes.album_json(library, self.best.get("album_id"), {})
        self.title = dupes.album_label(album) if album else os.path.basename(self.best["path"])
        self.same_bytes = bool(self.best.get("md5")) and all(row.get("md5") == self.best["md5"] for row in rows)
        self.unread, self.fuller = dupes.not_counted(rows, self.best), dupes.fuller_than(rows, self.best)
        self.mine = ("the files are not on one album" if album is None or len({row.get("album_id") for row in rows}) > 1
                     else "a file is not on the disk" if not all(os.path.exists(row["path"]) for row in rows)
                     else self.unread or self.fuller if self.unread or self.fuller
                     else "not every copy may go to the trash (another edition, a source that is only copied from, or no good copy)" if set(self.answers.values()) != {"keep", "trash"}
                     else "")

    @property
    def state(self) -> str:
        """Changes with the files, their album or which one would be kept: an answer is good for this state only. (``pictures``: one given
        when close fingerprints were enough is not good any more.)"""
        files = []
        for row in self.rows:
            try:
                now = os.stat(row["path"])
                files.append([row["id"], row["path"], now.st_size, now.st_mtime_ns, row.get("album_id"), row.get("edition"), bool(row.get("corrupted"))])
            except OSError:
                files.append([row["id"], row["path"]])
        return hashlib.sha1(json.dumps(["pictures", self.best["id"], self.title, files]).encode()).hexdigest()

    def content(self) -> str:
        """The question: names (with their folder) and facts, no whole path. Not the pages: they were compared before (``mine``)."""
        lines = [f"The album: {self.title}"]
        for row in (self.best, *self.others):
            says = ", ".join(f"{key} {str((row.get('embedded') or {})[key])[:120]}" for key in dupes.SAYS if (row.get("embedded") or {}).get(key))
            facts = dupes.facts_of(row)
            told = [facts.format, human_size(facts.size), versions.quality_text(facts), "damaged" if facts.corrupted else ""]
            lines.append(f"{'Kept' if row is self.best else 'To the trash'}: {os.path.join(os.path.basename(os.path.dirname(row['path'])), os.path.basename(row['path']))}"
                         f" ({', '.join(part for part in told if part)})" + (f"; its tags: {says}" if says else ""))
        return "\n".join(lines)


def groups(library, settings) -> list[Group]:
    """The groups nobody decided yet, with two files or more."""
    marks = dupes.resolved_marks(library)
    found = []
    for group in dupes.raw_groups(library):
        key = dupes.key_of(group["files"])
        if key not in marks and len(group["files"]) > 1:
            found.append(Group(library, settings, key, [library.file_by_id(row["id"]) or row for row in group["files"]]))
    return found


def covers_differ(library, settings, group: Group) -> str:
    """Why the first pages are not the same cover (empty: they are). Always the pictures themselves, with the threshold a match needs, never the stored
    fingerprints: the volumes of a series drawn on one layout have nearly the same one. A page that cannot be read or compared is not the same."""
    def picture(row) -> Optional[bytes]:
        return covers.front_cover(row["path"], row["format"])

    page = picture(group.best)
    for row in group.others:
        name = os.path.basename(row["path"])
        against = picture(row) if page else None
        alike = ai.alike(page, against) if page and against else None
        if alike is None:
            return f"the cover of {name} could not be compared"
        if alike < settings.match.cover_vote_import_min:
            return f"the cover of {name} is not the same ({alike:.0f}% alike): perhaps a wrong match"
    return ""


def _asked_with(model: ai.Model) -> list[str]:
    return [model.provider, model.name, model.hints.strip()]


def _asked_how() -> str:
    """Changes with the words the model is told."""
    return hashlib.sha1(PROMPT.encode()).hexdigest()[:12]


def _is_answered(entry: Optional[dict], group: Group, model: Optional[ai.Model]) -> bool:
    """A yes stays good when the prompt is improved; what the model left for you is worth asking again with the new words."""
    return entry is not None and entry["state"] == group.state and (
        entry["by"] != "model" or model is None or (entry["with"] == _asked_with(model) and (entry["answer"] == SAME or entry.get("prompt") == _asked_how())))


def to_ask(found: list[Group], kept: Kept, model: Optional[ai.Model], again: bool = False) -> list[Group]:
    """The groups the rules do not leave to you already and that have no answer yet (from this model, with these hints)."""
    return [group for group in found if not group.mine and (again or not _is_answered(kept.all.get(group.key), group, model))]


def left_for_you(found: list[Group], kept: Kept, model: Optional[ai.Model]) -> dict[str, int]:
    """How many groups wait for a person and not for the model, by reason."""
    count = {"another file has over 10% more pages": 0, "the pages of a file are not known": 0, "different covers": 0, "the names or tags disagree": 0, "not all can go to the trash": 0}
    for group in found:
        entry = kept.all.get(group.key)
        if group.mine:
            count["the pages of a file are not known" if group.unread else "another file has over 10% more pages" if group.fuller else "not all can go to the trash"] += 1
        elif entry and entry["answer"] == LEFT and _is_answered(entry, group, model):
            count["the names or tags disagree" if entry["by"] == "model" else "different covers"] += 1
    return {why: number for why, number in count.items() if number}


def estimate(model: ai.Model, asked: list[Group]) -> float:
    return sum(model.cost(ai.tokens_of(group.content(), model.instructions(PROMPT)), ai.GUESSED_OUTPUT) for group in asked if not group.same_bytes)


def ask(library, settings, model: ai.Model, group: Group) -> dict[str, Any]:
    """The answer on one group, not kept yet: the rules first, and the model only when they agree."""
    entry = {"key": group.key, "state": group.state, "by": "rule", "with": _asked_with(model)}
    if group.same_bytes:
        return {**entry, "answer": SAME, "why": "the very same bytes"}
    if differ := covers_differ(library, settings, group):
        return {**entry, "answer": LEFT, "why": differ}
    reply = model.ask(PROMPT, SCHEMA, group.content())
    said = reply["answer"] or {}
    why = str(said.get("why") or reply["why"] or "")[:300]
    return {**entry, "by": "model", "prompt": _asked_how(), "answer": SAME if said.get("answer") == "same" else LEFT, "why": why or "the AI gave no clear answer"}


def ready(found: list[Group], kept: Kept) -> list[tuple[Group, dict[str, Any]]]:
    """The groups that can be settled as they are now, with the answer that says so."""
    return [(group, entry) for group in found if not group.mine and (entry := kept.all.get(group.key)) and entry["answer"] == SAME and _is_answered(entry, group, None)]


def apply(library, settings, group: Group) -> dict[str, Any]:
    """Keep the best and trash the others, as the list said."""
    return dupes.apply(library, settings, group.rows, {file_id: {"action": action} for file_id, action in group.answers.items()}, group.key)
