"""``bdnex review --ai``: a language model does the first look at the matches, within what the ``ai`` section allows (``importer/ai.py``).

It goes through the files you have not confirmed: the ones with no album, the red, the orange and, when allowed, the cyan. Whatever it links or keeps is
**cyan** ("AI matched"): only you make a file green. As after an automatic import, a file ends cyan or red: an orange match it cannot confirm turns red, and a file
that was red or has no album stays as it was. An album that already has another file is not taken: that is a
duplicate, and duplicates are yours to decide. Each decision is written at once, so a run that is stopped goes on where it was; a file is not asked about twice.

``--dry-run`` asks for real (so it costs) and says what it would do, with the library open read-only. Its answers are kept in a file of their own beside the library
(:class:`Kept`): the real run after it does what was shown, and pays for nothing twice.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sys
from pathlib import Path

from bdnex import stopping
from bdnex.describe import label
from bdnex.importer import ai, covers
from bdnex.library import Library, ai_history, browse, editions
from bdnex.library.query import QueryError
from bdnex.ui import color, context

logger = logging.getLogger(__name__)

SWITCH = {"no album": "find_missing", "doubtful": "change_doubtful", "medium match": "check_medium", "auto matched": "doubt_strong"}  # link -> the action it needs
KINDS = {"none": "no album", "red": "doubtful", "orange": "medium match", "cyan": "auto matched"}  # `--only`
TOKENS = {"choose": 3000, "check": 500, "picture": 2500}  # about what a question is, for the preview (which reads no file): a file often needs a second question
OFTEN = 1.8  # ... so a file costs this many times its first question: measured on 60 red files ($0.13 for 100 with gpt-6-luna and `read_picture`, where one question each would be $0.075)


def files_to_ask(library, settings, terms: list[str], again: bool = False, only: list[str] = ()) -> list[tuple[str, str]]:
    """``[(path, how it is linked)]`` of the files the model may look at: not confirmed by you, of a kind it is allowed, not asked about yet."""
    strong = settings.match.strong_threshold
    asked = {} if again else library.file_marks(ai.ASKED)
    checked = {path for path, value in library.file_marks("checked").items() if value != "unlink"}
    links = browse.links(library, strong)
    paths = [row["path"] for row in library.query(terms, files=True, light=True)]
    if all(":" not in term for term in terms):  # plain words: also the files without an album, which `query` finds only through a field (`path:`, `colour:red`)
        paths += [row["path"] for row in library.unmatched(terms)]
    # a file still in an import folder and not in the library is the import's: linked where it is, it would never be copied or moved into the collection
    paths = [path for path in paths if settings.source_for(path) is None or library.get_file(path) is not None]
    order = {"no album": 0, "doubtful": 1, "medium match": 2, "auto matched": 3}
    found = [(path, links.get(path, "no album")) for path in dict.fromkeys(paths) if path not in checked and path not in asked]
    wanted = {KINDS[kind] for kind in only or KINDS}
    return sorted(((path, link) for path, link in found if link in wanted and getattr(settings.ai, SWITCH[link])), key=lambda f: (order[f[1]], f[0]))


def _estimate(model: ai.Model, files: list[tuple[str, str]], pictures: bool = False) -> float:
    choose = TOKENS["choose"] + (TOKENS["picture"] if pictures else 0)
    return sum(model.cost(TOKENS["check"], ai.GUESSED_OUTPUT) if link == "auto matched" else OFTEN * model.cost(choose, ai.GUESSED_OUTPUT) for _, link in files)


def price_of_a_hundred(settings) -> float | None:
    """About what 100 files cost, in dollars (``None``: no provider is chosen)."""
    try:
        return _estimate(ai.model_for(settings, need_key=False), [("", "no album")] * 100, settings.ai.read_picture)
    except ai.AiError:
        return None


def count(library, settings, terms: list[str], again: bool = False) -> dict[str, dict]:
    """What a run on ``terms`` would look at, for the page: ``{kind: {"files", "answered", "cost"}}`` of the kinds the switches allow. ``answered``: by a dry run, so not paid for
    again; ``cost``: about what the others cost, in dollars (``None``: no provider is chosen). Nothing is sent and no comic is opened."""
    try:
        model = ai.model_for(settings, need_key=False)
    except ai.AiError:
        model = None
    kept, kinds = Kept(settings), {link: kind for kind, link in KINDS.items()}
    counts = {kind: {"files": 0, "answered": 0, "cost": 0.0 if model else None} for kind, link in KINDS.items() if getattr(settings.ai, SWITCH[link])}
    for path, link in files_to_ask(library, settings, terms, again):
        of = counts[kinds[link]]
        of["files"] += 1
        if model and not again and path in kept.all and kept.get(path, Kept.question(model, settings, path, link, library.get_file(path) or {})) is not None:
            of["answered"] += 1
        elif model:
            of["cost"] += _estimate(model, [(path, link)], settings.ai.read_picture)
    return counts


def _mark(library, path: str, key: str, value: str) -> None:
    row = library.get_file(path)
    if row is None and os.path.exists(path):  # a file the import skipped has no record: without one it would be asked about, and paid for, each time
        library.add_unread_file(path)
        row = library.get_file(path)
    if row is not None:
        library.set_attr("file", row["id"], key, value)


class Kept:
    """The answers of the dry runs, one JSON line each, in ``<library>.ai-answers.jsonl``. An answer holds only for the question it was given to: another model, other hints, another
    album or a changed file make it another question."""

    def __init__(self, settings):
        self.path = Path(str(settings.library_path) + ".ai-answers.jsonl")
        self.all: dict[str, dict] = {}
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except OSError:
            lines = []
        for line in lines:
            try:
                entry = json.loads(line)
                self.all[entry["path"]] = entry
            except (ValueError, KeyError, TypeError):  # the last line of a run that was killed
                continue

    @staticmethod
    def question(model: ai.Model, settings, path: str, link: str, row: dict) -> str:
        try:
            now = os.stat(path)
            file = [now.st_size, now.st_mtime_ns]
        except OSError:
            file = []
        return hashlib.sha1(json.dumps([model.provider, model.name, model.hints.strip(), [getattr(settings.ai, k) for k in (*ai.SEARCHES.values(), "open_pages", "read_ocr", "read_picture")], link, row.get("album_id"), file]).encode()).hexdigest()

    def get(self, path: str, question: str) -> dict | None:
        entry = self.all.get(path)
        return entry["answer"] if entry and entry.get("question") == question else None

    def add(self, path: str, question: str, answer: dict) -> None:
        self.all[path] = {"path": path, "question": question, "answer": answer}
        with self.path.open("a", encoding="utf-8") as out:
            out.write(json.dumps(self.all[path]) + "\n")

    def drop(self, paths: list[str]) -> None:
        """Forget what was used."""
        if [path for path in paths if self.all.pop(path, None)]:
            with self.path.open("w", encoding="utf-8") as out:
                out.writelines(json.dumps(entry) + "\n" for entry in self.all.values())


def _ask(model: ai.Model, finder: ai.Finder, path: str, link: str, row: dict) -> dict:
    """What the model says of one file; nothing is applied. ``unread``: it was not asked, ``wrong``: a cyan file's album is not it, ``choice``: the album it chose."""
    library, source, settings = finder.library, finder.source, finder.settings
    page = covers.front_cover(path, row.get("format") or os.path.splitext(path)[1].lstrip(".").lower())
    if not page:
        return {"unread": True, "why": "its first page cannot be read"}
    album = library.get_album(row["album_id"]) if row.get("album_id") is not None else None
    if link == "auto matched":
        if album is None:
            return {"unread": True, "why": "it has no album any more"}
        cover = ai.cover_of(library, source, settings, album["source_id"]) if album["source"] == source.name else None
        says = ", ".join(str(v) for v in (label(album), album.get("publisher"), album.get("year")) if v)
        alike = ai.alike(page, cover)
        reply = model.ask(ai.CHECK, ai.CHECK_SCHEMA, ai.check_content(_short(path), says, alike))
        if reply["answer"] is None:
            return {"unread": True, "why": f"the AI gave no answer ({reply['why'] or 'no reason given'})"}
        return {"wrong": reply["answer"].get("answer") == "different", "before": album["source_id"], "cover": alike and round(alike)}
    decision = ai.choose(model, finder, path, page)
    if decision.unanswered:
        return {"unread": True, "why": f"the AI gave no answer ({decision.why})"}
    chosen = decision.choice
    return {"why": decision.why, "choice": chosen and _seen(chosen), "before": album and album["source_id"], "searches": decision.searches, "read": decision.read,
            "albums": [_seen(c) for c in sorted(decision.shown, key=lambda c: (c is not chosen, (c.cover or 0) < settings.match.cover_vote_import_min, -c.score))[:ai_history.ALBUMS]], "looked_at": len(decision.shown)}


def _seen(choice: ai.Choice) -> dict:
    return {"id": choice.id, "name": choice.name, "url": choice.url, "score": choice.score, "cover": None if choice.cover is None else round(choice.cover),
            **({"edition": choice.edition} if choice.edition else {})}


def _short(path: str) -> str:
    """The name of a file with its folder's, as the model is given it."""
    return os.path.join(os.path.basename(os.path.dirname(path)), os.path.basename(path))


def _has_a_file(library, source, source_id: str, path: str) -> bool:
    """Whether the album has another file than ``path``: a duplicate is yours to decide."""
    known = library.find_album(source.name, source_id)
    return known is not None and any(f["path"] != os.path.abspath(path) for f in library.files_for_album(known))


def _confirmed(library, row: dict) -> bool:
    return library.attrs_of("file", row["id"]).get("checked", "unlink") != "unlink"


def _yours(library, path: str, listed: dict) -> bool:
    """Whether you decided about the file since it was ``listed`` (its row then): you confirmed it, gave it another album, took its album away or moved it. A run lasts, and the page
    does not wait for it, so this is asked before a question is paid for and again before its answer is used."""
    now = library.get_file(path)
    if now is None:
        return bool(listed)
    return _confirmed(library, now) or now.get("album_id") != listed.get("album_id")


def _apply(library, source, path: str, link: str, row: dict, answer: dict, name: str, taken: dict | None, settings) -> tuple[str, str]:
    """Do what the answer says: ``(outcome, what to say)``. ``taken``: a dry run, which only says it (and the albums it gave so far, ``{source id: file}``)."""
    from bdnex.ui.verdicts import rematch

    dry, enough = taken is not None, settings.match.cover_vote_import_min
    if answer.get("unread"):
        return "unread", answer["why"]
    album = library.get_album(row["album_id"]) if row.get("album_id") is not None else None
    if link == "auto matched":
        if not answer["wrong"]:
            return "fine", ""
        if not dry:
            library.flag_review(path, f"the AI ({name}) says it is another album")
        return "doubted", f"does not look like {label(album)}"
    choice, why = answer["choice"], answer["why"]
    if choice and ai.weak(choice["score"], choice["cover"]) and not (album is not None and album["source_id"] == choice["id"]):
        choice, why, hint = None, "neither its names nor its cover is sure", ai.suggestion(answer.get("albums") or [], enough) or choice
    else:
        hint = None if choice else ai.suggestion(answer.get("albums") or [], enough)

    def unsure(outcome: str, why: str) -> tuple[str, str]:
        if link != "medium match":
            return outcome, why
        if not dry:
            library.flag_review(path, f"the AI ({name}) did not confirm this album: {why}"[:300])
        return "doubted", f"{label(album)} is not confirmed: {why}"
    if not dry and (row_now := library.get_file(path)):
        library.remove_attr("file", row_now["id"], ai.SUGGESTS)  # (of an earlier run)
    if choice is None:
        if hint and not (album is not None and album["source_id"] == hint["id"]) and not _has_a_file(library, source, hint["id"], path):
            said = f"{hint['name']} ({hint['score']}% likely, cover " + ("not compared)" if hint["cover"] is None else f"{hint['cover']}% alike)")
            value = f"{hint['score']} {'-' if hint['cover'] is None else hint['cover']} {hint['url']}"
            if len(value) <= 200:
                if not dry:
                    unsure("suggested", why)  # (an orange match turns red)
                    _mark(library, path, ai.SUGGESTS, value)
                return "suggested", said
        return unsure("left", why)
    likely = f" ({choice['score']}% likely, cover {choice['cover']}% alike)"
    chosen = library.find_album(source.name, choice["id"])
    if album is not None and chosen == row["album_id"]:
        if not dry:
            with stopping.finish_first(), library.change():
                if not (row.get("review") or "").startswith(editions.UNCLEAR):  # (it says which album, not which edition: that question stays yours)
                    library.clear_review(path)
                _mark(library, path, ai.MATCHED, name)
        return "kept", label(album) + likely
    if _has_a_file(library, source, choice["id"], path):
        return unsure("duplicate", f"{label(library.get_album(chosen))} already has a file: link it yourself if it is another copy")
    before = f" (now {label(album)})" if album is not None else ""
    if dry:
        if choice["id"] in taken:
            return unsure("duplicate", f"{choice['name']} would already go to {os.path.basename(taken[choice['id']])}")
        taken[choice["id"]] = path
        return "linked", (label(library.get_album(chosen)) if chosen is not None else choice["name"]) + likely + before
    with stopping.finish_first():
        rematch(path, choice["url"])
        now = library.get_file(path) or {}
        linked = library.get_album(now["album_id"]) if now.get("album_id") is not None else None
        if linked is None or linked["source_id"] != choice["id"]:  # the library says so, not the import's exit code
            return "refused", f"{choice['name']}: the import refused it"
        if _confirmed(library, now):  # (you did, while the import was linking it: what you confirmed is not this album, so it is not green)
            library.remove_attr("file", now["id"], "checked")
            library.flag_review(path, f"you decided about this file while the AI ({name}) was linking it: choose its album again")
            return "yours", "it was being linked at that moment, so it is red: choose its album again"
        with library.change():
            library.clear_review(path)  # (the import may flag it for a cover that differs: the model saw that cover, and you will look at it in cyan)
            _mark(library, path, ai.MATCHED, name)
        if question := editions.still_open(library, settings, path):
            library.flag_review(path, question)
    return "linked", label(linked) + likely + before.replace("(now", "(it was")


OUTCOMES = (  # (name, colour, what was done, what a dry run says)
    ("linked", "good", "linked to an album", "would be linked to an album"), ("kept", "good", "kept on their album", "would be kept on their album"),
    ("doubted", "bad", "turned red", "would turn red"), ("fine", "note", "cyan and look right", "cyan and look right"),
    ("suggested", "warn", "left red, with a suggestion", "would be left red, with a suggestion"),
    ("left", "warn", "left as they were", "would be left as they are"), ("duplicate", "warn", "left: the album has another file", "would be left: the album has another file"),
    ("refused", "warn", "could not be linked", "could not be linked"), ("unread", "warn", "could not be looked at", "could not be looked at"),
    ("yours", "note", "left: you decided about it meanwhile", "left: you decided about it meanwhile"))


def export_to(settings, name: str, out=sys.stdout) -> int:
    """``--export``: the decisions of the AI and your verdict on each, in a new file."""
    if not context.has_library(settings, "nothing to export."):
        return 1
    made = ai_history.export(settings)
    try:
        with open(name, "x", encoding="utf-8") as file:  # (never over a file that is there)
            json.dump(made, file, ensure_ascii=False, indent=1)
    except OSError as err:
        print(f"{name} was not written: {err.strerror or err}", file=sys.stderr)
        return 1
    print(f"{len(made['files'])} file(s) in {name}: " + (", ".join(f"{number} {verdict}" for verdict, number in made["count"].items() if number) or "the AI looked at none yet")
          + ". It holds names of files and of albums; no path, no picture, no key.", file=out)
    return 0


def run_ai(args, settings, out=sys.stdout, model=None) -> int:
    if not context.has_library(settings, "nothing to review."):
        return 1
    on, dry = color.enabled(out), args.dry_run
    said_as = {name: (role, would if dry else done) for name, role, done, would in OUTCOMES}
    try:
        model = model or ai.model_for(settings, need_key=not (args.pretend or args.apply))
    except ai.AiError as err:
        print(f"The AI cannot be asked: {err}", file=sys.stderr)
        return 1
    from bdnex.importer.registry import create_source

    count = dict.fromkeys((name for name, *_ in OUTCOMES), 0)
    with Library.for_settings(settings, readonly=args.pretend or dry) as library:
        try:
            files = files_to_ask(library, settings, args.query, args.again, args.only)
        except QueryError as err:
            return context.bad_query(err)
        kept, questions, answers, listed = Kept(settings), {}, {}, {}
        for path, link in files:
            listed[path] = library.get_file(path) or {}
            questions[path] = Kept.question(model, settings, path, link, listed[path])
            answer = None if args.again else kept.get(path, questions[path])
            if answer is not None:
                answers[path] = answer
        if args.apply:  # (an answer whose file, album, model or hints changed since is not one any more: the next run asks again)
            files = [(path, link) for path, link in files if path in answers]
        waiting = [(path, link) for path, link in files if path not in answers]
        kinds = {link: sum(1 for _, other in files if other == link) for link in SWITCH}
        print(f"{color.role(str(len(files)), 'count', on)} file(s) for {model.name}"
              + (" (" + ", ".join(f"{number} {link}" for link, number in kinds.items() if number) + ")" if files else "")
              + f": about ${_estimate(model, waiting, settings.ai.read_picture):.2f}, and it stops at ${settings.ai.max_cost:.2f} (`ai.max_cost`).", file=out)
        if answers:
            print(f"{len(answers)} of them were answered in a dry run: they are not asked about, nor paid for, again.", file=out)
        off = [f"{key} ({what})" for key, what in ai.ACTIONS if not getattr(settings.ai, key)]
        if off:
            print(color.role("Not allowed: " + "; ".join(off) + ".", "note", on), file=out)
        if args.pretend or not files:
            return 0
        if dry:
            print("Dry run: the AI is asked for real, and no match is changed.", file=out)
        if waiting:
            print(f"The names of these files (with their folder) and of albums are sent to {model.provider}. " + ("The first page of a file that nothing else finds is sent too, made small (`ai.read_picture`)."
                  if settings.ai.read_picture else "No picture is."), file=out)
        source = create_source(settings.source, library, settings)
        if not source.is_ready():
            print("The album list is not downloaded yet: run `bdnex init` first.", file=sys.stderr)
            return 1
        source.warm()
        finder = ai.Finder(library, source, settings)
        stopped, used, taken = "", [], {} if dry else None
        try:
            for number, (path, link) in enumerate(files, start=1):
                answer = answers.get(path)
                if answer is None and model.spent >= settings.ai.max_cost:
                    stopped = f"Stopped at ${settings.ai.max_cost:.2f} (`ai.max_cost`), {len(files) - number + 1} file(s) left: the next run goes on."
                    break
                row, spent, asked_now, yours = library.get_file(path) or {}, model.spent, answer is None, _yours(library, path, listed[path])
                if answer is None and not yours:
                    answer = _ask(model, finder, path, link, row)
                    if dry and not answer.get("unread"):
                        kept.add(path, questions[path], answer)
                    yours = _yours(library, path, listed[path])
                outcome, said = ("yours", "") if yours else _apply(library, source, path, link, row, answer, model.name, taken, settings)
                count[outcome] += 1
                if not dry:
                    used.append(path)
                    if outcome not in ("unread", "refused", "yours"):  # (nothing was decided for those: the next run may try again)
                        _mark(library, path, ai.ASKED, model.name)
                if outcome not in ("unread", "yours"):
                    seen = library.get_file(path) or {}
                    ai_history.note(settings, seen.get("id"), _short(path), "dry" if dry else "real" if asked_now else "apply", outcome,
                                    {**answer, "added": seen.get("added"), "link": link, "model": model.name, "bdnex": ai_history.bdnex_version(), **({"cost": round(model.spent - spent, 6)} if asked_now else {})})
                role, what = said_as[outcome]
                print(f"[{number}/{len(files)}] {color.role(os.path.basename(path), 'path', on)}\n    {color.role(what, role, on)}" + (f": {said}" if said else ""),
                      file=out, flush=True)
        except ai.AiError as err:
            stopped = f"Stopped: {err}"
        except KeyboardInterrupt:
            stopped = "Interrupted: what was decided is kept, the next run goes on."
        kept.drop(used)
    summary = ", ".join(color.role(f"{count[name]} {said_as[name][1]}", said_as[name][0], on) for name in count if count[name]) or "nothing"
    print(f"\n{'Dry run' if dry else 'Done'}: {summary}. ${model.spent:.2f} spent."
          + (" No match was changed. The answers are kept: `bdnex review --ai --apply` (or the AI page) does this, without asking or paying again." if dry else
             " What it linked is cyan: confirm it on the Library page." if count["linked"] or count["kept"] else ""), file=out)
    if count["suggested"] and not dry:
        print("The suggestions wait for you on the file's card: in the Library, the filter Other: AI suggestion.", file=out)
    if stopped:
        print(stopped, file=out)
    return 1 if stopped.startswith("Stopped:") else 0
