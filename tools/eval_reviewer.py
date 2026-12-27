"""Measure who could do your review of the matches: each step on its own, on files you confirmed.

    BDNEX_CONFIG=my.yaml uv run python tools/eval_reviewer.py all ~/reviewer-test            # everything below; without an API key, the free steps only

It ends with one file, ``~/reviewer-test/send-me.json``: the report and the answers behind it. **It holds the names of the files tested (with their folder's name) and of
albums**; no path of your disk, no picture, no key. Nothing is written to the library and no comic file is changed. Keep the folder out of the repository.

The files you confirmed (the ``checked`` mark) are the answer key. Each is matched again from the name it **arrived** with, its own tags ignored (bdnex may have written the
answer in them). What is measured:

  covers    free. How often the cover comparison says yes to the right album, and to wrong ones (another volume, another series, the matcher's own mistakes).
  searches  free. Is the right album among the 10 first of the matcher, else among those of the other searches (the series alone, the one-shots)?
  OCR       free. The words read on the first page: do they find the right album?
  check     paid. The matcher is sure (cyan): is this album the file's? By the names, and how alike the covers are.
  choose    paid. The matcher is not sure (red, orange): the search of ``review --ai``, by the names only. In one case out of two the right album is taken out: the good
            answer is then "none".
  picture   paid. The model reads a small picture of the first page: does what it read find the right album?
  whole     paid. The files that ``choose`` left, with OCR and the picture allowed.

  red       paid. Apart from the rest: the search of ``review --ai`` on red files nobody confirmed, always the same ones (20 of the automatic import's folder, 20 from
            elsewhere: ``--red 20 20``), written as a table with links for you to judge (``red-run-N.md``). Run it again after a change: it says what changed, and only
            pays for questions that are new. Nothing is linked.

One step at a time: ``prepare`` (free; requests the covers not saved yet, with the usual pauses, never a page of the site; ``--no-download`` leaves those out), ``ask`` (paid: it
says about how much and asks first; needs a key: the one of ``ai.api_key``, or ``ANTHROPIC_API_KEY`` / ``OPENAI_API_KEY``; run again, it goes on where it stopped) and ``report``. ``ask`` sends the provider names of files and
albums, and for ``picture`` and ``whole`` a small first page (``--no-pictures`` leaves these two out).
"""
import argparse
import contextlib
import hashlib
import io
import json
import math
import os
import random
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from eval_matching import arrived_as  # noqa: E402

from bdnex import pictures  # noqa: E402
from bdnex.importer import ai  # noqa: E402

WIDTH = ai.WIDTH  # pixels of the kept pictures
CANDIDATES = 6  # albums of the first list
PAGES = 100  # first pages the model reads
RULE = 45.0  # similarity from which the cover alone confirms a match the title is sure of

# ---------------------------------------------------------------------------------------------------------------- the rules
def rule_check(cover, threshold: float = RULE) -> str:
    """``same`` when the covers are alike enough; else the rule has nothing to say (a reprint has another cover)."""
    return "same" if cover is not None and cover >= threshold else ""


def rule_choose(candidates: list, enough: float, lead: float) -> str:
    """The id of the candidate whose cover wins, as the cover vote of an import does; ``""`` when none does. A cover that could not be compared
    could be the right one: nobody wins then."""
    if not candidates or any(c["cover"] is None for c in candidates):
        return ""
    ranked = sorted(candidates, key=lambda c: -c["cover"])
    second = ranked[1]["cover"] if len(ranked) > 1 else 0.0
    return ranked[0]["id"] if ranked[0]["cover"] >= enough and ranked[0]["cover"] - second >= lead else ""


# -------------------------------------------------------------------------------------------------------------------- prepare
class Pictures:
    """The small copies of the pictures, in the test's own folder."""

    def __init__(self, work: Path, settings, source, download: bool):
        self.folder, self.settings, self.source, self.download = work / "pictures", settings, source, download
        self.folder.mkdir(parents=True, exist_ok=True)

    def keep(self, name: str, data: bytes) -> str:
        small = pictures.for_reading(data, WIDTH)
        made = small[0] if small else b""
        if not made:
            return ""
        name += ".png" if made.startswith(b"\x89PNG") else ".gif" if made.startswith(b"GIF8") else ".jpg"
        (self.folder / name).write_bytes(made)
        return name

    def album(self, library, source_id: str, candidate=None) -> str:
        """The name of the kept cover of an album: from the library's covers, else requested (``""``: there is none)."""
        kept = next(self.folder.glob(f"album-{source_id}.*"), None)
        if kept is not None:
            return kept.name
        data = ai.cover_of(library, self.source, self.settings, source_id, candidate, self.download)
        return self.keep(f"album-{source_id}", data) if data else ""

    def alike(self, first: str, second: str):
        """How alike two kept pictures are (0-100), ``None`` when that cannot be told."""
        from bdnex.importer import covers

        try:
            return round(covers.sift_similarity((self.folder / first).read_bytes(), (self.folder / second).read_bytes()), 1)
        except (covers.CoverError, OSError):
            return None


def candidates_of(library, source, shots: Pictures, name: str, page: str, without: str = "", limit: int = CANDIDATES):
    """The candidates of a file name with their covers, ``without`` one album (``cover``: ``None`` when it could not be compared)."""
    from bdnex.importer import matching

    found = []
    for match in [m for m in matching.find_matches(source, name, limit=limit + 1) if m.candidate.source_id != without][:limit]:
        candidate = match.candidate
        picture = shots.album(library, candidate.source_id, candidate)
        found.append({"id": candidate.source_id, "name": candidate.name, "picture": picture, "cover": shots.alike(page, picture) if picture else None})
    return found


def open_source(settings, library):
    from bdnex.importer.registry import create_source

    source = create_source(settings.source, library, settings)
    if not source.is_ready():
        sys.exit("The album list is not downloaded yet: run `bdnex init` first.")
    source.use_embedded = False  # the file's tags may hold the answer
    source.warm()
    return source


def said_of(album: dict) -> str:
    parts = [album.get("series"), f"volume {album['volume']}" if album.get("volume") is not None else "", album.get("title"),
             album.get("publisher"), album.get("year")]
    return ", ".join(str(part) for part in parts if part)


def place_of(found: list, right: str):
    """Where the right album is among what a search found (1 is first), ``None`` when it is not among the first ones shown."""
    ids = list(dict.fromkeys(candidate.source_id for candidate, _ in found))[:ai.CANDIDATES]
    return ids.index(right) + 1 if right in ids else None


def searched(finder: ai.Finder, name: str, right: str, page: bytes, language) -> dict:
    """The free searches of one file: where the right album is, in each."""
    from bdnex.importer import ocr

    start = time.monotonic()
    read = ocr.read(page, language) if language else ""
    return {"matcher": place_of(finder.matched(name), right), "again": place_of(finder.again(name, None), right), "read": read,
            "ocr": place_of(finder.printed("", 0, read), right) if read else None, "ocr_seconds": round(time.monotonic() - start, 1) if language else None}


def confirmed_files(library, source_name: str) -> list:
    """``[(path, album id, album)]`` of the files a person confirmed, for the albums of this source whose cover may be known."""
    marks = library.file_marks("checked")
    out = []
    for row in library.query([], files=True, light=True):
        if row["id"] is not None and (marks.get(row["path"]) == "keep" or (marks.get(row["path"]) or "").startswith("other:")):
            album = library.get_album(row["id"])
            if album and album["source"] == source_name:
                out.append((row["path"], row["id"], album))
    return out


def prepare(work: Path, files: int, download: bool, settings=None) -> dict:
    from bdnex.importer import covers, matching, ocr
    from bdnex.importer.session_vote import LEAD
    from bdnex.library import Library
    from bdnex.ui import context

    settings = settings or context.settings()
    if (work / "test.json").exists():
        sys.exit(f"{work} already holds a test: use another folder (its answers belong to its questions).")
    rng = random.Random(7)
    out = {"files": [], "check": [], "choose": [], "left_out": {}, "vote": [settings.match.cover_vote_import_min, LEAD]}

    def leave_out(why: str) -> None:
        out["left_out"][why] = out["left_out"].get(why, 0) + 1

    with Library.for_settings(settings, readonly=True) as library:
        source = open_source(settings, library)
        shots = Pictures(work, settings, source, download)
        finder, language = ai.Finder(library, source, settings, pages=False), ocr.language_folder(settings)
        known = confirmed_files(library, settings.source)
        by_series, albums = {}, {}
        for album in library.query([]):
            full = library.get_album(album["id"])
            if full["source"] == settings.source:
                albums[full["id"]] = full
                if full.get("series"):
                    by_series.setdefault(full["series"], []).append(full["id"])
        print(f"{len(known)} files you confirmed, {min(files, len(known))} taken at random", file=sys.stderr)
        ids = sorted(albums)
        for number, (path, album_id, album) in enumerate(rng.sample(known, min(files, len(known))), start=1):
            if number % 25 == 0:
                print(f"  {number}/{min(files, len(known))}", file=sys.stderr, flush=True)
            file = library.get_file(path)
            right = album["source_id"]
            local = covers.front_cover(path, file["format"])
            page = shots.keep(f"file-{number}", local) if local else ""
            if not page:
                leave_out("the first page of the file could not be read")
                continue
            if not shots.album(library, right):
                leave_out("the cover of its album is not saved")
                continue
            name = arrived_as(path, file.get("original_name"))
            found = matching.find_matches(source, name, limit=CANDIDATES)
            entry = {"file": number, "path": path, "name": os.path.join(os.path.basename(os.path.dirname(name)), os.path.basename(name)), "page": page}
            out["files"].append({"key": f"file-{number}", "name": entry["name"], "page": page, "right": right, "says": said_of(album), "volume": album.get("volume"),
                                 **searched(finder, name, right, local, language)})
            sure = bool(found) and found[0].score >= settings.match.strong_threshold and not found[0].doubt
            if sure:
                pairs = [("right", album)]
                near = sorted((i for i in by_series.get(album.get("series"), []) if i != album_id and albums[i].get("volume") != album.get("volume")),
                              key=lambda i: (abs((albums[i].get("volume") or 0) - (album.get("volume") or 0)), i))
                other = [i for i in rng.sample(ids, min(20, len(ids))) if albums[i].get("series") != album.get("series") and i != album_id]
                pairs += [(kind, albums[some[0]]) for kind, some in (("neighbour", near), ("other", other)) if some]
                first = found[0].candidate
                if first.source_id != right:  # what the import would really have linked, and you corrected
                    mistaken = library.find_album(settings.source, first.source_id)
                    pairs.append(("mistake", library.get_album(mistaken) if mistaken is not None
                                  else {"source_id": first.source_id, "title": first.name, "candidate": first}))
                for kind, linked in pairs:
                    picture = shots.album(library, linked["source_id"], linked.get("candidate"))
                    if picture:
                        out["check"].append({**entry, "key": f"check-{number}-{kind}", "kind": kind, "album": linked["source_id"],
                                             "says": said_of(linked), "picture": picture, "cover": shots.alike(page, picture)})
                continue
            absent = len(out["choose"]) % 2 == 1
            choices = candidates_of(library, source, shots, name, page, without=right if absent else "")
            out["choose"].append({**entry, "key": f"choose-{number}", "right": "" if absent else right, "without": right if absent else "",
                                  "candidates": choices})
    (work / "test.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


# ------------------------------------------------------------------------------------------------------------------------ ask
def check_content(item: dict) -> str:
    return ai.check_content(item["name"], item["says"], item["cover"])


class Answers:
    """The answers of one model, written as they come: a run that is stopped goes on where it was."""

    def __init__(self, path: Path):
        self.path = path
        self.all = {}
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                try:
                    entry = json.loads(line)
                except ValueError:  # the last line of a run that was killed
                    continue
                self.all[entry["key"]] = entry

    def add(self, entry: dict) -> None:
        self.all[entry["key"]] = entry
        with self.path.open("a", encoding="utf-8") as out:
            out.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def spent(self, model: ai.Model) -> float:
        return sum(model.cost(e["in"], e["out"]) for e in self.all.values())


def to_ask(test: dict, rule: float) -> tuple[list, list]:
    """What the rules leave: ``(check items, choose items)``."""
    return ([i for i in test["check"] if not rule_check(i["cover"], rule)],
            [i for i in test["choose"] if i["candidates"] and not rule_choose(i["candidates"], *test["vote"])])


def run_all(model: ai.Model, answers: Answers, questions: list, workers: int, max_cost: float) -> bool:
    """Ask ``[(key, instructions, schema, make the content)]``; ``False`` when the cost limit stopped it."""
    waiting = [q for q in questions if q[0] not in answers.all]
    for start in range(0, len(waiting), workers):  # a few at a time, so that the limit is looked at between them
        if answers.spent(model) >= max_cost:
            print(f"Stopped at the limit of ${max_cost:.2f} (--max-cost).", file=sys.stderr)
            return False
        with ThreadPoolExecutor(max_workers=workers) as pool:
            asked = {pool.submit(model.ask, how, schema, make()): key for key, how, schema, make in waiting[start:start + workers]}
            for done in as_completed(asked):
                answers.add({"key": asked[done], **done.result()})
        if start // workers % 10 == 9:
            print(f"  {start + workers}/{len(waiting)}, ${answers.spent(model):.2f} spent", file=sys.stderr, flush=True)
    return True


class Counting:
    """A model whose tokens are counted, for a file that takes several questions."""

    def __init__(self, model: ai.Model):
        self.model, self.used = model, {"in": 0, "out": 0}

    def ask(self, *question) -> dict:
        reply = self.model.ask(*question)
        for way in self.used:
            self.used[way] += reply[way]
        return reply


def choose_all(model: ai.Model, answers: Answers, items: list, folder: Path, settings, max_cost: float, pictures: bool = False) -> bool:
    """Find the album of each file as ``review --ai`` does (without ever reading a page of the site), by the names only, or (``pictures``) with OCR and the reading of the page
    allowed; ``False`` when the cost limit stopped it."""
    from bdnex.library import Library

    settings = settings.model_copy(deep=True)
    settings.ai.read_ocr = settings.ai.read_picture = pictures
    after = "-whole" if pictures else ""
    waiting = [i for i in items if i["key"] + after not in answers.all]
    if not waiting:
        return True
    with Library.for_settings(settings, readonly=True) as library:
        source = open_source(settings, library)
        finder = ai.Finder(library, source, settings, pages=False)
        for number, item in enumerate(waiting, start=1):
            if answers.spent(model) >= max_cost:
                print(f"Stopped at the limit of ${max_cost:.2f} (--max-cost).", file=sys.stderr)
                return False
            finder.without, counting = item["without"], Counting(model)
            decision = ai.choose(counting, finder, item["name"], (folder / item["page"]).read_bytes())
            answers.add({"key": item["key"] + after, "choice": decision.choice.id if decision.choice else "", "why": "", "said": decision.why, **counting.used})
            if number % 10 == 0:
                print(f"  {number}/{len(waiting)} files searched, ${answers.spent(model):.2f} spent", file=sys.stderr, flush=True)
    return True


def read_all(model: ai.Model, answers: Answers, files: list, folder: Path, settings, max_cost: float) -> bool:
    """Have the model read the first pages, and look for the right album with what it read."""
    from bdnex.library import Library

    waiting = [i for i in files if i["key"] not in answers.all]
    if not waiting:
        return True
    with Library.for_settings(settings, readonly=True) as library:
        finder = ai.Finder(library, open_source(settings, library), settings, pages=False)
        for item in waiting:
            if answers.spent(model) >= max_cost:
                print(f"Stopped at the limit of ${max_cost:.2f} (--max-cost).", file=sys.stderr)
                return False
            counting = Counting(model)
            read = ai.read_picture(counting, (folder / item["page"]).read_bytes())
            answers.add({"key": item["key"], "read": read, "found": place_of(finder.printed(**read), item["right"]) if read else None, "why": "", **counting.used})
    return True


def provider_of(name: str) -> str:
    return "claude" if name.startswith("claude") else "openai"


def model_named(name: str, settings) -> ai.Model:
    provider = provider_of(name)
    key = ai.key_of(settings, provider)  # (the variable of the provider, or the key of `ai.api_key`)
    if not key:
        sys.exit(f"No API key: set {ai.PROVIDER_KEY_ENV[provider]}.")
    return ai.Model(provider, name, key, hints=settings.ai.hints)


def label_of(name: str, hints: str) -> str:
    """The answers of a model that was given hints (`ai.hints`) are kept apart from its others: the report then shows what the hints change."""
    return f"{name}+hints-{hashlib.sha1(hints.strip().encode()).hexdigest()[:6]}" if hints.strip() else name


def ask(work: Path, name: str, max_cost: float, rule: float, workers: int, yes: bool, model=None, settings=None, pictures: bool = True) -> None:
    from bdnex.ui import context
    from bdnex.ui.review_ai import TOKENS

    test = json.loads((work / "test.json").read_text(encoding="utf-8"))
    folder = work / "pictures"
    settings = settings or context.settings()
    model = model or model_named(name, settings)
    name = label_of(name, model.hints)
    answers = Answers(work / f"answers-{name}.jsonl")
    checks, chooses = to_ask(test, rule)
    questions = [(i["key"], ai.CHECK, ai.CHECK_SCHEMA, lambda i=i: check_content(i)) for i in checks]
    pages = test["files"][:PAGES] if pictures else []
    waiting, files, unread = [q for q in questions if q[0] not in answers.all], *([i for i in some if i["key"] not in answers.all] for some in (chooses, pages))
    guess = sum(model.cost(ai.tokens_of(make(), model.instructions(how)), ai.GUESSED_OUTPUT) for _, how, _, make in waiting)
    guess += len(files) * model.cost(TOKENS["choose"], ai.GUESSED_OUTPUT) * (2 if pictures else 1) + len(unread) * model.cost(TOKENS["picture"], ai.GUESSED_OUTPUT)
    print(f"{len(waiting)} matches to check, {len(files)} files to find the album of and {len(unread)} first pages to read, for {name}: about ${guess:.2f}. "
          f"It stops at ${max_cost:.2f}. The names of the files and of albums are sent to {model.provider}, " + ("and the first pages, made small." if pictures else "no picture."))
    if not yes and input("Ask them? [y/N] ").strip().lower() not in ("y", "yes"):
        return
    if not run_all(model, answers, questions, workers, max_cost) or not choose_all(model, answers, chooses, folder, settings, max_cost) or not pictures:
        return
    left = [i for i in chooses if not answers.all[i["key"]]["choice"]]
    if read_all(model, answers, pages, folder, settings, max_cost):
        choose_all(model, answers, left, folder, settings, max_cost, pictures=True)


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


# --------------------------------------------------------------------------------------------------------------------- report
def at_most(wrong: int, total: int) -> float:
    """The highest error rate that ``wrong`` out of ``total`` is still compatible with (95 %, Wilson, one-sided): 0 of 100 is not 0 %."""
    if not total:
        return 1.0
    z, p = 1.645, wrong / total
    return min(1.0, (p + z * z / (2 * total) + z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total))) / (1 + z * z / total))


def decide_check(test: dict, answers: dict, rule: float) -> list:
    """``[(item, who decided: rule | model | "", what)]``; an item nobody was asked about yet has ``None`` for what."""
    out = []
    for item in test["check"]:
        if rule_check(item["cover"], rule):
            out.append((item, "rule", "same"))
        elif item["key"] in answers:
            out.append((item, "model", (answers[item["key"]]["answer"] or {}).get("answer", "unsure")))
        else:
            out.append((item, "", None))
    return out


def decide_choose(test: dict, answers: dict) -> list:
    """``[(item, who decided: rule | model | search | "", the album id or "")]``; ``None`` for a question not asked yet."""
    out = []
    for item in test["choose"]:
        won = rule_choose(item["candidates"], *test["vote"])
        if won or not item["candidates"]:
            out.append((item, "rule" if won else "", won))
        elif item["key"] not in answers:
            out.append((item, "", None))
        else:
            choice = answers[item["key"]]["choice"]
            who = "model" if any(c["id"] == choice for c in item["candidates"]) else "search"  # (found by a search of its own)
            out.append((item, who if choice else "", choice))
    return out


def rate(count: int, total: int) -> str:
    return f"{count}/{total} ({count / total:.0%})" if total else "0/0"


def report_check(decided: list, with_model: bool) -> list:
    """Print the cyan test; return the wrong answers."""
    mistakes = []
    for kind, what in (("right", "the right album"), ("neighbour", "another volume of its series"), ("other", "an album of another series"),
                       ("mistake", "what the matcher really got wrong")):
        rows = [(i, who, said) for i, who, said in decided if i["kind"] == kind and (said is not None or not with_model)]
        if not rows:
            continue
        ruled = sum(who == "rule" for _, who, _ in rows)
        same = sum(who == "model" and said == "same" for _, who, said in rows)
        different = sum(said == "different" for _, _, said in rows)
        line = f"  {what:<34} rules confirm {rate(ruled, len(rows))}"
        if with_model:
            line += f", the model {rate(same, len(rows))}, flags {rate(different, len(rows))}, leaves to you {rate(len(rows) - ruled - same - different, len(rows))}"
        if kind != "right":
            line += f"; wrongly confirmed: at most {at_most(ruled + same, len(rows)):.1%} (95 %)"
            mistakes += [f"confirmed by the {who}: {i['name']}  as  {i['says']}" for i, who, said in rows if said == "same"]
        else:
            mistakes += [f"flagged by the model though right: {i['name']}  as  {i['says']}" for i, _, said in rows if said == "different"]
        print(line)
    return mistakes


def report_choose(decided: list, with_model: bool) -> list:
    """Print the red test; return the wrong answers."""
    mistakes = []
    rows = [(i, who, choice) for i, who, choice in decided if choice is not None or not with_model]
    for absent, what in ((False, "the right album can be found"), (True, "the right album was taken out of the lists (the good answer is none)")):
        group = [(i, who, choice or "") for i, who, choice in rows if bool(i["without"]) == absent]
        if not group:
            continue
        print(f"  {what}: {len(group)} files" + ("" if absent else f", in the first list for {sum(any(c['id'] == i['right'] for c in i['candidates']) for i, _, _ in group)}"))
        for who, label in (("rule", "rules"), ("model", "model"), ("search", "model, after a search of its own")):
            if who != "rule" and not with_model:
                continue
            good = sum(w == who and choice == i["right"] for i, w, choice in group if choice)
            bad = sum(w == who and choice != i["right"] for i, w, choice in group if choice)
            print(f"    {label:<34} right {rate(good, len(group))}, wrong {rate(bad, len(group))}")
        wrong = sum(bool(choice) and choice != i["right"] for i, _, choice in group)
        print(f"    left to you {rate(sum(not choice for _, _, choice in group), len(group))}; wrong: at most {at_most(wrong, len(group)):.1%} (95 %)")
        mistakes += [f"chosen by the {who}: {i['name']}  as album {choice}" + (f", it is {i['right']}" if i["right"] else ", its album was not in the list")
                     for i, who, choice in group if choice and choice != i["right"]]
    return mistakes


def report_searches(files: list) -> None:
    """The free searches: in how many files each one shows the right album."""
    total = len(files)
    first = [f for f in files if f["matcher"]]
    more = [f for f in files if not f["matcher"] and f["again"]]
    read = [f for f in files if f["ocr_seconds"] is not None]
    print(f"\nIs the right album among the {ai.CANDIDATES} shown ({total} files)?")
    print(f"  the matcher                        {rate(len(first), total)}, first of the list {rate(sum(f['matcher'] == 1 for f in files), total)}")
    print(f"  else the series or one-shot search {rate(len(more), total - len(first))} of the others")
    if read:
        print(f"  OCR alone, without the name        {rate(sum(bool(f['ocr']) for f in read), len(read))}; it read something on {rate(sum(bool(f['read']) for f in read), len(read))}, "
              f"{sum(f['ocr_seconds'] for f in read) / len(read):.1f} s a file")
        lost = [f for f in read if not f["matcher"] and not f["again"]]
        print(f"  OCR, when the names found nothing  {rate(sum(bool(f['ocr']) for f in lost), len(lost))}")
    else:
        print("  OCR was not measured (its language file could not be downloaded).")


def report_pictures(files: list, replies: dict) -> None:
    asked = [(f, replies[f["key"]]) for f in files if f["key"] in replies]
    if not asked:
        return
    numbered = [(f, r) for f, r in asked if f["volume"] is not None and (r["read"] or {}).get("volume")]
    print(f"The model reads the first page ({len(asked)} files): something read on {rate(sum(bool(r['read']) for _, r in asked), len(asked))}, "
          f"the right album found with it alone {rate(sum(bool(r['found']) for _, r in asked), len(asked))}, "
          f"volume right {rate(sum(f['volume'] == r['read']['volume'] for f, r in numbered), len(numbered))} of those it read")


def report_whole(test: dict, replies: dict) -> None:
    done = [(i, replies[i["key"] + "-whole"]["choice"]) for i in test["choose"] if i["key"] + "-whole" in replies]
    if done:
        print(f"The files the names left ({len(done)}), with OCR and the picture: right {rate(sum(bool(c) and c == i['right'] for i, c in done), len(done))}, "
              f"wrong {rate(sum(bool(c) and c != i['right'] for i, c in done), len(done))}")


def upload_file(work: Path, text: str) -> Path:
    """One file with the report and what is behind it. No path of the disk and no picture is in it; the names of the files and of albums are."""
    private = ("path", "page", "picture")
    test = {what: [{k: v for k, v in item.items() if k not in private} for item in rows] if isinstance(rows, list) and rows and isinstance(rows[0], dict) else rows
            for what, rows in _read(work / "test.json").items()}
    for item in test["choose"]:
        item["candidates"] = [{k: v for k, v in c.items() if k not in private} for c in item["candidates"]]
    answers = {path.name[len("answers-"):-len(".jsonl")]: list(Answers(path).all.values()) for path in sorted(work.glob("answers-*.jsonl"))}
    return write_checked(work / "send-me.json", json.dumps(
        {"holds": "names of the tested files (with their folder's name) and of albums; no path, no picture, no key", "report": text, "test": test, "answers": answers}, ensure_ascii=False, indent=1))


def write_checked(out: Path, made: str) -> Path:
    """Write a result, unless an API key is in it: nothing puts one there, and this is the last look before the file leaves."""
    keys = [os.environ.get(name) for name in (ai.KEY_ENV, *ai.PROVIDER_KEY_ENV.values())]
    if any(key and key in made for key in keys):
        sys.exit("An API key is in the result: no file was written.")
    out.write_text(made, encoding="utf-8")
    return out


# ------------------------------------------------------------------------------------------------------------------------ red
class Remembered:
    """A model whose answers are kept by question: the same words (instructions, hints, names) are never paid for twice, whatever changed around them. So after a change of
    the code or of a prompt, the same files are run again and only the questions that are new cost something."""

    def __init__(self, model: ai.Model, path: Path):
        self.model, self.answers, self.paid, self.free = model, Answers(path), 0, 0

    @property
    def spent(self) -> float:
        return self.model.spent

    def ask(self, instructions: str, schema: dict, content) -> dict:
        said = [self.model.provider, self.model.name, self.model.instructions(instructions), schema, hashlib.sha256(content if isinstance(content, bytes) else content.encode()).hexdigest()]
        key = hashlib.sha256(json.dumps(said, sort_keys=True).encode()).hexdigest()
        if key in self.answers.all:
            self.free += 1
            return self.answers.all[key]["reply"]
        reply = self.model.ask(instructions, schema, content)
        self.paid += 1
        if reply["answer"] is not None:  # (a refusal or a cut answer may come out better the next time)
            self.answers.add({"key": key, "reply": reply})
        return reply


def keep_covers(source, folder: Path) -> None:
    """Keep every cover the site gives in ``folder``: the same files are run again and again, and a picture is asked of the site once."""
    folder.mkdir(parents=True, exist_ok=True)
    fetch = source.fetch_cover

    def kept(url: str) -> bytes:
        path = folder / hashlib.sha1(url.encode()).hexdigest()
        if not path.exists():
            data = fetch(url)
            part = path.with_suffix(".part")
            part.write_bytes(data)
            part.replace(path)
        return path.read_bytes()

    source.fetch_cover = kept


def red_sample(work: Path, library, settings, wanted: tuple[int, int], folder: str = "") -> list:
    """The red files of the test, ``[{"path", "where"}]``: chosen once at random, then always the same ones. ``wanted``: how many in the folder of the automatic import
    (``import.unsorted``, or ``folder``), and how many elsewhere."""
    from bdnex.importer import unsorted
    from bdnex.ui.review_ai import files_to_ask

    kept = work / "red-files.json"
    if kept.exists():
        return _read(kept)
    inbox = Path(folder).expanduser() if folder else unsorted.folder(settings)
    everything = settings.model_copy(deep=True)
    everything.ai.find_missing = everything.ai.change_doubtful = True
    red = [path for path, _ in files_to_ask(library, everything, [], again=True, only=["none", "red"]) if os.path.exists(path)]
    groups = {"auto import": [p for p in red if inbox and Path(p).is_relative_to(inbox)]}
    groups["elsewhere"] = [p for p in red if p not in set(groups["auto import"])]
    rng, out = random.Random(7), []
    for (where, paths), number in zip(groups.items(), wanted):
        print(f"{where}: {len(paths)} red files, {min(number, len(paths))} taken")
        out += [{"path": path, "where": where} for path in rng.sample(sorted(paths), min(number, len(paths)))]
    if not out:
        return out  # (nothing to keep: the next run looks again)
    work.mkdir(parents=True, exist_ok=True)
    kept.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def red(work: Path, name: str, max_cost: float, wanted: tuple[int, int], folder: str, yes: bool, pictures: bool = True, model=None, settings=None) -> None:
    """Search the album of the same red files again, and write what was found for a person to judge: nobody confirmed these, so there is no score. Nothing is linked."""
    from bdnex.describe import label
    from bdnex.importer import covers
    from bdnex.library import Library
    from bdnex.ui import context
    from bdnex.ui.review_ai import TOKENS

    settings = (settings or context.settings()).model_copy(deep=True)
    settings.ai.read_picture = pictures
    model = model or model_named(name, settings)
    with Library.for_settings(settings, readonly=True) as library:
        files = red_sample(work, library, settings, wanted, folder)
        asked = Remembered(model, work / f"red-answers-{model.name}.jsonl")
        most = len(files) * model.cost(TOKENS["choose"] + (TOKENS["picture"] if pictures else 0), ai.GUESSED_OUTPUT * 3)
        print(f"{len(files)} files for {model.name}: about ${most:.2f} at most, less what was already answered. It stops at ${max_cost:.2f}. "
              f"The names of the files and of albums are sent to {model.provider}" + (", and a small first page when nothing else finds the album." if pictures else ", no picture."))
        if not files or (not yes and input("Ask? [y/N] ").strip().lower() not in ("y", "yes")):
            return
        source = open_source(settings, library)
        keep_covers(source, work / "covers")
        finder, rows = ai.Finder(library, source, settings, pages=False), []
        for number, item in enumerate(files, start=1):
            if asked.spent >= max_cost:
                print(f"Stopped at the limit of ${max_cost:.2f} (--max-cost), {len(files) - number + 1} files left: run it again, what was answered is kept.", file=sys.stderr)
                break
            path, file = item["path"], library.get_file(item["path"]) or {}
            album = library.get_album(file["album_id"]) if file.get("album_id") is not None else None
            page = covers.front_cover(path, file.get("format") or os.path.splitext(path)[1].lstrip(".").lower()) if os.path.exists(path) else None
            row = {"file": os.path.join(os.path.basename(os.path.dirname(path)), os.path.basename(path)), "where": item["where"], "why_red": file.get("review") or "",
                   "before": {"album": label(album), "url": album.get("url")} if album else None}
            try:
                decision = ai.choose(asked, finder, path, page) if page else ai.Decision(None, "its first page cannot be read")
            except ai.AiError as err:
                print(f"Stopped: {err}", file=sys.stderr)
                break
            shown = sorted(decision.shown, key=lambda c: (c is not decision.choice, -c.score))
            seen, chosen = [_seen(c) for c in shown], _seen(decision.choice) if decision.choice else None
            weak = chosen and ai.weak(chosen["likely"], chosen["cover"])
            hint = None if chosen and not weak else ai.suggestion([{**a, "score": a["likely"]} for a in seen], settings.match.cover_vote_import_min) or chosen
            rows.append({**row, "proposed": None if hint else chosen, "suggested": hint, "why": decision.why, "read": decision.read, "searches": decision.searches,
                         "albums": seen[:5], "looked_at": len(shown)})
            print(f"[{number}/{len(files)}] {row['file']}\n    " + (f"{decision.choice.name}, {decision.choice.score}% likely, cover {decision.choice.cover:.0f}%" if decision.choice and not hint else f"suggested: {hint['album']}, {hint['likely']}% likely, cover {hint['cover']}%" if hint else decision.why), flush=True)
    if not rows:
        return
    previous = sorted(work.glob("red-run-*.json"), key=lambda p: int(p.stem.rsplit("-", 1)[1]))
    number = int(previous[-1].stem.rsplit("-", 1)[1]) + 1 if previous else 1
    text = red_table(rows, _read(previous[-1])["files"] if previous else [], number)
    write_checked(work / f"red-run-{number}.json", json.dumps({"model": model.name, "prompts": {"choose": ai.choose_words(settings), "read": ai.READ}, "files": rows}, ensure_ascii=False, indent=1))
    out = write_checked(work / f"red-run-{number}.md", text)
    print(f"\n{sum(bool(r['proposed']) for r in rows)} of {len(rows)} have a proposal, {sum(bool(r['suggested']) for r in rows)} a suggestion. {asked.paid} questions paid (${asked.spent:.3f}), {asked.free} answered before. To judge: {out}")


def _seen(choice: ai.Choice) -> dict:
    return {"id": choice.id, "album": choice.name, "url": choice.url, "likely": choice.score, "cover": None if choice.cover is None else round(choice.cover), "edition": choice.edition}


def red_table(rows: list, before: list, number: int) -> str:
    """The run as a table to read, with links, and what changed since the run before."""
    def cell(text) -> str:
        return str(text or "").replace("|", "\\|").replace("\n", " ")

    def link(album) -> str:
        return f"[{cell(album['album'])}]({album['url']})" if album and album.get("url") else cell((album or {}).get("album"))

    def scores(album) -> str:
        return f"{album['likely']}% likely, cover " + ("not compared" if album["cover"] is None else f"{album['cover']}%" + (f" (edition {album['edition']})" if album.get("edition") else ""))

    old = {r["file"]: (r["proposed"] or {}).get("id") for r in before}
    lines = [f"# Red files, run {number}", "", f"{sum(bool(r['proposed']) for r in rows)} of {len(rows)} files have a proposal. Nothing was linked.",
             "Nobody confirmed these files: say which proposals are right.", ""]
    for where in dict.fromkeys(r["where"] for r in rows):
        lines += [f"## {where}", "", "| # | File | Old match | Proposed | Scores | Else | Since the last run |", "|---|---|---|---|---|---|---|"]
        for at, r in ((at, r) for at, r in enumerate(rows, start=1) if r["where"] == where):
            new = (r["proposed"] or {}).get("id")
            change = "" if r["file"] not in old or old[r["file"]] == new else "new" if not old[r["file"]] else "lost" if not new else "another album"
            others = "; ".join(f"{link(a)} ({scores(a)})" for a in r["albums"] if a["id"] != new and a["likely"])
            lines.append(f"| {at} | {cell(r['file'])} | {link(r['before']) or 'none'} | {link(r['proposed']) or ('suggested: ' + link(r['suggested']) if r.get('suggested') else 'none')} | {scores(r['proposed']) if r['proposed'] else ''} | {others or cell('' if new else r['why'])} | {change} |")
        lines.append("")
    return "\n".join(lines)


def report(work: Path, rule: float) -> None:
    said = io.StringIO()
    with contextlib.redirect_stdout(said):
        _report(work, rule)
    print(said.getvalue(), end="")
    print(f"\nTo share the result, send {upload_file(work, said.getvalue())} (it holds names of files and albums; no path, no picture, no key).")


def _report(work: Path, rule: float) -> None:
    test = _read(work / "test.json")
    if not test:
        sys.exit(f"{work} holds no test: run `prepare` first.")
    if test["left_out"]:
        print("Left out: " + "; ".join(f"{count} ({why})" for why, count in test["left_out"].items()))
    print(f"\nHow much the cover rule confirms, by threshold (now {rule:.0f}):")
    for threshold in (30, 35, 40, 45, 50, 60):
        shares = [(kind, [i for i in test["check"] if i["kind"] == kind]) for kind in ("right", "neighbour", "other", "mistake")]
        print(f"  {threshold}  " + ", ".join(f"{kind} {rate(sum(rule_check(i['cover'], threshold) == 'same' for i in rows), len(rows))}" for kind, rows in shares if rows))
    if test.get("files"):
        report_searches(test["files"])
    seen = sorted(path.name[len("answers-"):-len(".jsonl")] for path in work.glob("answers-*.jsonl"))
    for name in seen or [""]:
        answers = Answers(work / f"answers-{name}.jsonl") if name else None
        replies = answers.all if answers else {}
        print(f"\n=== Rules{f', then {name}' if name else ' alone (no model was asked yet)'}")
        checked = decide_check(test, replies, rule)
        chosen = decide_choose(test, replies)
        missing = sum(said is None for _, _, said in [*checked, *chosen])
        if name and missing:
            print(f"  {missing} questions were not asked yet and are not counted: run `ask` again.")
        print("The matcher is sure (cyan): is it the right album?")
        mistakes = report_check(checked, bool(name))
        print("The matcher is not sure (red, orange): which album is it?")
        mistakes += report_choose(chosen, bool(name))
        report_pictures(test.get("files", []), replies)
        report_whole(test, replies)
        if name and replies:
            model_in, model_out = ai.PRICES.get(name.split("+")[0], ai.UNKNOWN_PRICE)
            spent = {test_name: [(e["in"] * model_in + e["out"] * model_out) / 1e6 for key, e in replies.items() if key.startswith(test_name)]
                     for test_name in ("check", "choose", "file")}
            print(f"Cost: ${sum(map(sum, spent.values())):.2f} for {len(replies)} questions" + "".join(
                f"; per 1,000 {what} questions ${1000 * sum(costs) / len(costs):.2f}" for what, costs in (("cyan", spent["check"]), ("red", spent["choose"]), ("picture", spent["file"])) if costs))
            unanswered = {}
            for entry in replies.values():
                if entry["why"]:
                    unanswered[entry["why"]] = unanswered.get(entry["why"], 0) + 1
            if unanswered:
                print("No usable answer (left to you): " + ", ".join(f"{count} {why}" for why, count in unanswered.items()))
        if mistakes:
            print(f"Wrong answers to look at ({len(mistakes)}; the one you confirmed may be the wrong one):")
            for line in mistakes[:40]:
                print(f"  {line}")
    print("\nThe wrong albums of the first test are put there on purpose, so their share says nothing about your library: what counts is how many are "
          "wrongly confirmed. bdnex also looks at the volume, which these cover rules do not.")


def outside_the_repository(folder: str) -> Path:
    work = Path(folder).expanduser().resolve()
    if work.is_relative_to(Path(__file__).resolve().parent.parent):
        sys.exit("Choose a folder outside the repository: it will hold your file names and covers.")
    return work


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("step", choices=("all", "prepare", "ask", "report", "red"))
    ap.add_argument("folder", help="the test's own folder, outside the repository")
    ap.add_argument("--files", type=int, default=300, help="prepare: how many confirmed files (default 300)")
    ap.add_argument("--no-download", action="store_true", help="prepare: request no cover; files with a candidate whose cover is not saved are left out")
    ap.add_argument("--model", default=ai.SMALL["claude"], help="ask: which model, by its exact name: " + ", ".join(ai.PRICES) + " (default %(default)s)")
    ap.add_argument("--max-cost", type=float, default=5.0, help="ask: stop when this many dollars were spent on this model (default 5)")
    ap.add_argument("--workers", type=int, default=4, help="ask: questions at the same time (default 4)")
    ap.add_argument("--no-pictures", action="store_true", help="ask: send no first page (the picture and whole steps are left out)")
    ap.add_argument("--red", type=int, nargs=2, default=(20, 20), metavar=("AUTO", "OTHERS"), help="red, the first time: how many files of the automatic import's folder, and from elsewhere")
    ap.add_argument("--import-folder", default="", help="red, the first time: the automatic import's folder, when it is not `import.unsorted`")
    ap.add_argument("--rule", type=float, default=RULE, help=f"ask, report: cover similarity that confirms a sure match (default {RULE:.0f})")
    ap.add_argument("-y", "--yes", action="store_true", help="ask: do not ask before spending")
    args = ap.parse_args()
    from bdnex.ui import context

    where = outside_the_repository(args.folder)
    if args.step == "prepare" or args.step == "all" and not (where / "test.json").exists():
        made = prepare(where, args.files, not args.no_download)
        print(f"{len(made['check'])} pairs to check, {len(made['choose'])} files to choose an album for, in {where}")
    if args.step == "red":
        red(where, args.model, args.max_cost, tuple(args.red), args.import_folder, args.yes, pictures=not args.no_pictures)
    if args.step == "ask" or args.step == "all" and ai.key_of(context.settings(), provider_of(args.model)):
        try:
            ask(where, args.model, args.max_cost, args.rule, args.workers, args.yes, pictures=not args.no_pictures)
        except ai.AiError as err:
            print(f"Stopped: {err}", file=sys.stderr)
    elif args.step == "all":
        print("No API key is set: only the free steps are measured.")
    if args.step in ("all", "report"):
        report(where, args.rule)
