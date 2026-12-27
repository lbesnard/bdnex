"""Measure who could do your review of the matches: the cover rules alone, then a language model (Claude or OpenAI) on what the rules leave.

The files you confirmed (the ``checked`` mark) are the answer key. Each is matched again from the name it **arrived** with, its own tags ignored
(bdnex may have written the answer in them), and lands in one of two tests:

  check   the matcher is sure (what the web page shows in cyan): is this album the file's? Asked of the right album, and of albums that are
          wrong for sure: the nearest other volume of the series, an album of another series, and the matcher's own mistakes.
          Rule: the covers are alike enough (``--rule``, 45 by default).
  choose  the matcher is not sure (red, orange): which of its candidates is it? In one case out of two the right album is taken out of the list:
          the good answer is then "none of them". The model may ask for one other search, with a title it reworded.
          Rule: the cover vote of an import (``match.cover_vote_import_min``, 15 points ahead of the next).

Three steps; only the second one costs money, and it says how much and asks first:

    BDNEX_CONFIG=my.yaml uv run python tools/eval_reviewer.py prepare ~/reviewer-test [--files 300]
    BDNEX_CONFIG=my.yaml uv run python tools/eval_reviewer.py ask ~/reviewer-test --model claude-haiku-5-5 [--max-cost 5]
    uv run python tools/eval_reviewer.py report ~/reviewer-test

``prepare`` requests the covers of the candidates that are not saved yet (plain cover requests, with the usual pauses; never a page);
``--no-download`` leaves those files out instead. ``ask`` sends the provider the file names, the first page of each file and the album covers, made
smaller: never a whole comic. It needs an API key (``ANTHROPIC_API_KEY`` or ``OPENAI_API_KEY``). Run again, it goes on where it stopped. The questions
are those of ``bdnex review --ai`` (``bdnex/importer/ai.py``).

Nothing is written to the library and no comic file is changed. The folder holds your file names and covers: keep it out of the repository.
"""
import argparse
import hashlib
import json
import math
import os
import random
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from eval_matching import arrived_as  # noqa: E402

from bdnex.importer import ai  # noqa: E402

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
        made = ai.small(data)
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


def candidates_of(library, source, shots: Pictures, name: str, page: str, without: str = "", limit: int = ai.CANDIDATES):
    """The candidates of a file name with their covers, ``without`` one album; ``None`` when a cover is missing: the right album always has
    one, so a candidate shown without would be known to be wrong."""
    from bdnex.importer import matching

    found = []
    for match in [m for m in matching.find_matches(source, name, limit=limit + 1) if m.candidate.source_id != without][:limit]:
        candidate = match.candidate
        picture = shots.album(library, candidate.source_id, candidate)
        if not picture:
            return None
        found.append({"id": candidate.source_id, "name": candidate.name, "picture": picture, "cover": shots.alike(page, picture)})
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
    from bdnex.importer import covers, matching
    from bdnex.importer.session_vote import LEAD
    from bdnex.library import Library
    from bdnex.ui import context

    settings = settings or context.settings()
    if (work / "test.json").exists():
        sys.exit(f"{work} already holds a test: use another folder (its answers belong to its questions).")
    rng = random.Random(7)
    out = {"check": [], "choose": [], "left_out": {}, "vote": [settings.match.cover_vote_import_min, LEAD]}

    def leave_out(why: str) -> None:
        out["left_out"][why] = out["left_out"].get(why, 0) + 1

    with Library.for_settings(settings, readonly=True) as library:
        source = open_source(settings, library)
        shots = Pictures(work, settings, source, download)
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
            found = matching.find_matches(source, name, limit=ai.CANDIDATES)
            entry = {"file": number, "path": path, "name": os.path.join(os.path.basename(os.path.dirname(name)), os.path.basename(name)), "page": page}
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
            if choices is None:
                leave_out("a candidate's cover is missing")
                continue
            out["choose"].append({**entry, "key": f"choose-{number}", "right": "" if absent else right, "without": right if absent else "",
                                  "candidates": choices})
    (work / "test.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


# ------------------------------------------------------------------------------------------------------------------------ ask
def check_content(folder: Path, item: dict) -> list:
    return ai.check_content(item["name"], (folder / item["page"]).read_bytes(), item["says"], (folder / item["picture"]).read_bytes())


def choose_content(folder: Path, item: dict, candidates: list) -> list:
    return ai.choose_content(item["name"], (folder / item["page"]).read_bytes(),
                             [ai.Choice(c["id"], c["name"], (folder / c["picture"]).read_bytes()) for c in candidates])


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


def picked(answer, candidates: list) -> str:
    """The id of the album a "choose" answer names, ``""`` for none."""
    choice = ai.picked(answer, candidates)
    return choice["id"] if choice else ""


def searched_again(library, source, shots: Pictures, item: dict, words: str) -> list:
    """The candidates of the title the model reworded, less the ones it already saw."""
    seen = {c["id"] for c in item["candidates"]}
    found = candidates_of(library, source, shots, ai.as_a_file(words), item["page"], without=item["without"])
    return [c for c in found or [] if c["id"] not in seen]


def model_named(name: str, hints: str = "") -> ai.Model:
    provider = "claude" if name.startswith("claude") else "openai"
    key = ai.key_of(None, provider)
    if not key:
        sys.exit(f"No API key: set {ai.PROVIDER_KEY_ENV[provider]}.")
    return ai.Model(provider, name, key, hints=hints)


def label_of(name: str, hints: str) -> str:
    """The answers of a model that was given hints (`ai.hints`) are kept apart from its others: the report then shows what the hints change."""
    return f"{name}+hints-{hashlib.sha1(hints.strip().encode()).hexdigest()[:6]}" if hints.strip() else name


def ask(work: Path, name: str, max_cost: float, rule: float, workers: int, yes: bool, model=None, settings=None) -> None:
    from bdnex.library import Library
    from bdnex.ui import context

    test = json.loads((work / "test.json").read_text(encoding="utf-8"))
    folder = work / "pictures"
    settings = settings or context.settings()
    model = model or model_named(name, settings.ai.hints)
    name = label_of(name, model.hints)
    answers = Answers(work / f"answers-{name}.jsonl")
    checks, chooses = to_ask(test, rule)
    questions = [(i["key"], ai.CHECK, ai.CHECK_SCHEMA, lambda i=i: check_content(folder, i)) for i in checks]
    questions += [(i["key"], ai.CHOOSE, ai.CHOOSE_SCHEMA, lambda i=i: choose_content(folder, i, i["candidates"])) for i in chooses]
    waiting = [q for q in questions if q[0] not in answers.all]
    guess = sum(model.cost(ai.tokens_of(make(), model.instructions(how)), ai.GUESSED_OUTPUT) for _, how, _, make in waiting)
    print(f"{len(waiting)} questions for {name}: about ${guess:.2f}, and up to about ${2 * guess:.2f} with the second searches. "
          f"It stops at ${max_cost:.2f}. The file names and the covers are sent to {model.provider}.")
    if not yes and input("Ask them? [y/N] ").strip().lower() not in ("y", "yes"):
        return
    if not run_all(model, answers, questions, workers, max_cost):
        return
    again = [i for i in chooses if i["key"] + "-again" not in answers.all and not picked(answers.all[i["key"]]["answer"], i["candidates"])
             and ((answers.all[i["key"]]["answer"] or {}).get("search") or "").strip()]
    if not again:
        return
    print(f"{len(again)} files searched again with the title the model gave", file=sys.stderr)
    second = []
    with Library.for_settings(settings, readonly=True) as library:
        source = open_source(settings, library)
        shots = Pictures(work, settings, source, download=True)
        for item in again:
            found = searched_again(library, source, shots, item, answers.all[item["key"]]["answer"]["search"])
            if found:
                second.append((item, found))
    lists = {item["key"]: found for item, found in second}
    (work / f"again-{name}.json").write_text(json.dumps({**_read(work / f"again-{name}.json"), **lists}, ensure_ascii=False), encoding="utf-8")
    run_all(model, answers, [(i["key"] + "-again", ai.CHOOSE, ai.CHOOSE_SCHEMA, lambda i=i, found=found: choose_content(folder, i, found))
                             for i, found in second], workers, max_cost)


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


def decide_choose(test: dict, answers: dict, again: dict) -> list:
    """``[(item, who decided: rule | model | search | "", the album id or "")]``; ``None`` for a question not asked yet."""
    out = []
    for item in test["choose"]:
        won = rule_choose(item["candidates"], *test["vote"])
        if won or not item["candidates"]:
            out.append((item, "rule" if won else "", won))
        elif item["key"] not in answers:
            out.append((item, "", None))
        else:
            choice, who = picked(answers[item["key"]]["answer"], item["candidates"]), "model"
            if not choice and item["key"] + "-again" in answers:
                choice, who = picked(answers[item["key"] + "-again"]["answer"], again.get(item["key"], [])), "search"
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


def report(work: Path, rule: float) -> None:
    test = _read(work / "test.json")
    if not test:
        sys.exit(f"{work} holds no test: run `prepare` first.")
    if test["left_out"]:
        print("Left out: " + "; ".join(f"{count} ({why})" for why, count in test["left_out"].items()))
    print(f"\nHow much the cover rule confirms, by threshold (now {rule:.0f}):")
    for threshold in (30, 35, 40, 45, 50, 60):
        shares = [(kind, [i for i in test["check"] if i["kind"] == kind]) for kind in ("right", "neighbour", "other", "mistake")]
        print(f"  {threshold}  " + ", ".join(f"{kind} {rate(sum(rule_check(i['cover'], threshold) == 'same' for i in rows), len(rows))}" for kind, rows in shares if rows))
    seen = sorted(path.name[len("answers-"):-len(".jsonl")] for path in work.glob("answers-*.jsonl"))
    for name in seen or [""]:
        answers = Answers(work / f"answers-{name}.jsonl") if name else None
        replies = answers.all if answers else {}
        print(f"\n=== Rules{f', then {name}' if name else ' alone (no model was asked yet)'}")
        checked = decide_check(test, replies, rule)
        chosen = decide_choose(test, replies, _read(work / f"again-{name}.json"))
        missing = sum(said is None for _, _, said in [*checked, *chosen])
        if name and missing:
            print(f"  {missing} questions were not asked yet and are not counted: run `ask` again.")
        print("The matcher is sure (cyan): is it the right album?")
        mistakes = report_check(checked, bool(name))
        print("The matcher is not sure (red, orange): which album is it?")
        mistakes += report_choose(chosen, bool(name))
        if name and replies:
            model_in, model_out = ai.PRICES.get(name.split("+")[0], ai.UNKNOWN_PRICE)
            spent = {test_name: [(e["in"] * model_in + e["out"] * model_out) / 1e6 for key, e in replies.items() if key.startswith(test_name)]
                     for test_name in ("check", "choose")}
            print(f"Cost: ${sum(map(sum, spent.values())):.2f} for {len(replies)} questions" + "".join(
                f"; per 1,000 {what} questions ${1000 * sum(costs) / len(costs):.2f}" for what, costs in (("cyan", spent["check"]), ("red", spent["choose"])) if costs))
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
    ap.add_argument("step", choices=("prepare", "ask", "report"))
    ap.add_argument("folder", help="the test's own folder, outside the repository")
    ap.add_argument("--files", type=int, default=300, help="prepare: how many confirmed files (default 300)")
    ap.add_argument("--no-download", action="store_true", help="prepare: request no cover; files with a candidate whose cover is not saved are left out")
    ap.add_argument("--model", default=ai.SMALL["claude"], help="ask: which model, by its exact name: " + ", ".join(ai.PRICES) + " (default %(default)s)")
    ap.add_argument("--max-cost", type=float, default=5.0, help="ask: stop when this many dollars were spent on this model (default 5)")
    ap.add_argument("--workers", type=int, default=4, help="ask: questions at the same time (default 4)")
    ap.add_argument("--rule", type=float, default=RULE, help=f"ask, report: cover similarity that confirms a sure match (default {RULE:.0f})")
    ap.add_argument("-y", "--yes", action="store_true", help="ask: do not ask before spending")
    args = ap.parse_args()
    where = outside_the_repository(args.folder)
    if args.step == "prepare":
        made = prepare(where, args.files, not args.no_download)
        print(f"{len(made['check'])} pairs to check, {len(made['choose'])} files to choose an album for, in {where}")
    elif args.step == "ask":
        ask(where, args.model, args.max_cost, args.rule, args.workers, args.yes)
    else:
        report(where, args.rule)
