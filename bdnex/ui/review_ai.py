"""``bdnex review --ai``: a language model does the first look at the matches, within what the ``ai`` section allows (``importer/ai.py``).

It goes through the files you have not confirmed: the ones with no album, the red, the orange and, when allowed, the cyan. Whatever it links or keeps is
**cyan** ("AI matched"): only you make a file green. A file it cannot tell is left exactly as it was. An album that already has another file is not taken: that is a
duplicate, and duplicates are yours to decide. Each decision is written at once, so a run that is stopped goes on where it was; a file is not asked about twice.
"""

from __future__ import annotations

import logging
import os
import sys

from bdnex import stopping
from bdnex.describe import label
from bdnex.importer import ai, covers
from bdnex.library import Library, browse
from bdnex.library.query import QueryError
from bdnex.ui import color, context

logger = logging.getLogger(__name__)

SWITCH = {"no album": "find_missing", "doubtful": "change_doubtful", "medium match": "check_medium", "auto matched": "doubt_strong"}  # link -> the action it needs
TOKENS = {"choose": 5500, "check": 2000}  # about what a question is, for the preview (which reads no file)


def files_to_ask(library, settings, terms: list[str], again: bool = False) -> list[tuple[str, str]]:
    """``[(path, how it is linked)]`` of the files the model may look at: not confirmed by you, of a kind it is allowed, not asked about yet."""
    strong = settings.match.strong_threshold
    asked = {} if again else library.file_marks(ai.ASKED)
    checked = {path for path, value in library.file_marks("checked").items() if value != "unlink"}
    links = browse.links(library, strong)
    paths = [row["path"] for row in library.query(terms, files=True, light=True)]
    if all(":" not in term for term in terms):  # plain words: also the files without an album, which `query` finds only through a field (`path:`, `colour:red`)
        paths += [row["path"] for row in library.unmatched(terms)]
    order = {"no album": 0, "doubtful": 1, "medium match": 2, "auto matched": 3}
    found = [(path, links.get(path, "no album")) for path in dict.fromkeys(paths) if path not in checked and path not in asked]
    return sorted(((path, link) for path, link in found if link in SWITCH and getattr(settings.ai, SWITCH[link])), key=lambda f: (order[f[1]], f[0]))


def _estimate(model: ai.Model, files: list[tuple[str, str]]) -> float:
    return sum(model.cost(TOKENS["check" if link == "auto matched" else "choose"], ai.GUESSED_OUTPUT) for _, link in files)


def _mark(library, path: str, key: str, value: str) -> None:
    row = library.get_file(path)
    if row is None and os.path.exists(path):  # a file the import skipped has no record: without one it would be asked about, and paid for, each time
        library.add_unread_file(path)
        row = library.get_file(path)
    if row is not None:
        library.set_attr("file", row["id"], key, value)


def _look(model: ai.Model, library, source, settings, path: str, link: str) -> tuple[str, str]:
    """Ask about one file and apply the answer: ``(outcome, what to say)``."""
    from bdnex.ui.verdicts import rematch

    row = library.get_file(path) or {}
    page = ai.small(covers.front_cover(path, row.get("format") or os.path.splitext(path)[1].lstrip(".").lower()))
    if not page:
        return "unread", "its first page cannot be read"
    album = library.get_album(row["album_id"]) if row.get("album_id") is not None else None
    if link == "auto matched":
        cover = ai.small(ai.cover_of(library, source, settings, album["source_id"])) if album and album["source"] == source.name else b""
        if not cover:
            return "unread", "the cover of its album is not saved"
        says = ", ".join(str(v) for v in (label(album), album.get("publisher"), album.get("year")) if v)
        reply = model.ask(ai.CHECK, ai.CHECK_SCHEMA, ai.check_content(os.path.basename(path), page, says, cover))
        if (reply["answer"] or {}).get("answer") == "different":
            library.flag_review(path, f"the AI ({model.name}) says it is another album")
            return "doubted", f"does not look like {label(album)}"
        return "fine", ""
    decision = ai.choose(model, library, source, settings, path, page)
    if decision.choice is None:
        return "left", decision.why
    chosen = library.find_album(source.name, decision.choice.id)
    if album is not None and chosen == row["album_id"]:
        with stopping.finish_first(), library.change():
            library.clear_review(path)
            _mark(library, path, ai.MATCHED, model.name)
        return "kept", label(album)
    if chosen is not None and any(f["path"] != os.path.abspath(path) for f in library.files_for_album(chosen)):
        return "duplicate", f"{label(library.get_album(chosen))} already has a file: link it yourself if it is another copy"
    with stopping.finish_first():
        rematch(path, decision.choice.url)
        now = library.get_file(path) or {}
        linked = library.get_album(now["album_id"]) if now.get("album_id") is not None else None
        if linked is None or linked["source_id"] != decision.choice.id:  # the library says so, not the import's exit code
            return "refused", f"{decision.choice.name}: the import refused it"
        with library.change():
            library.clear_review(path)  # (the import may flag it for a cover that differs: the model saw that cover, and you will look at it in cyan)
            _mark(library, path, ai.MATCHED, model.name)
    return "linked", label(linked)


OUTCOMES = (("linked", "good", "linked to an album"), ("kept", "good", "kept on their album"), ("doubted", "bad", "turned red"), ("fine", "note", "cyan and look right"),
            ("left", "warn", "left as they were"), ("duplicate", "warn", "left: the album has another file"), ("refused", "warn", "could not be linked"),
            ("unread", "warn", "could not be looked at"))


def run_ai(args, settings, out=sys.stdout, model=None) -> int:
    if not context.has_library(settings, "nothing to review."):
        return 1
    on = color.enabled(out)
    try:
        model = model or ai.model_for(settings)
    except ai.AiError as err:
        print(f"The AI cannot be asked: {err}", file=sys.stderr)
        return 1
    from bdnex.importer.registry import create_source

    count = dict.fromkeys((name for name, _, _ in OUTCOMES), 0)
    with Library.for_settings(settings, readonly=args.pretend) as library:
        try:
            files = files_to_ask(library, settings, args.query, args.again)
        except QueryError as err:
            return context.bad_query(err)
        kinds = {link: sum(1 for _, other in files if other == link) for link in SWITCH}
        print(f"{color.role(str(len(files)), 'count', on)} file(s) for {model.name}"
              + (" (" + ", ".join(f"{number} {link}" for link, number in kinds.items() if number) + ")" if files else "")
              + f": about ${_estimate(model, files):.2f}, and it stops at ${settings.ai.max_cost:.2f} (`ai.max_cost`).", file=out)
        off = [f"{key} ({what})" for key, what in ai.ACTIONS if not getattr(settings.ai, key)]
        if off:
            print(color.role("Not allowed: " + "; ".join(off) + ".", "note", on), file=out)
        if args.pretend or not files:
            return 0
        print(f"The names and first pages of these files, and album covers, are sent to {model.provider}.", file=out)
        source = create_source(settings.source, library, settings)
        if not source.is_ready():
            print("The album list is not downloaded yet: run `bdnex init` first.", file=sys.stderr)
            return 1
        source.warm()
        stopped = ""
        try:
            for number, (path, link) in enumerate(files, start=1):
                if model.spent >= settings.ai.max_cost:
                    stopped = f"Stopped at ${settings.ai.max_cost:.2f} (`ai.max_cost`), {len(files) - number + 1} file(s) left: the next run goes on."
                    break
                outcome, said = _look(model, library, source, settings, path, link)
                count[outcome] += 1
                if outcome not in ("unread", "refused"):  # (nothing was decided for those: the next run may try again)
                    _mark(library, path, ai.ASKED, model.name)
                role, what = next((role, what) for name, role, what in OUTCOMES if name == outcome)
                print(f"[{number}/{len(files)}] {color.role(os.path.basename(path), 'path', on)}\n    {color.role(what, role, on)}" + (f": {said}" if said else ""),
                      file=out, flush=True)
        except ai.AiError as err:
            stopped = f"Stopped: {err}"
        except KeyboardInterrupt:
            stopped = "Interrupted: what was decided is kept, the next run goes on."
    print("\nDone: " + (", ".join(color.role(f"{count[name]} {what}", role, on) for name, role, what in OUTCOMES if count[name]) or "nothing")
          + f". ${model.spent:.2f} spent." + (" What it linked is cyan: confirm it on the Library page." if count["linked"] or count["kept"] else ""), file=out)
    if stopped:
        print(stopped, file=out)
    return 1 if stopped.startswith("Stopped:") else 0
