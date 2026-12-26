"""Measure the matcher on a library whose files are already linked: how often does it give the album the file has?

A library that has been through an import links each file to an album. Some of those links are confirmed by something
the name matching does not use (the year, an author, the file's own tags: ``confirm.assess`` says ``confirmed``).
Those files are the answer key. The matcher is run again on them, and the report says, per score, how often its first
choice is the album the file has, and what each safeguard (a margin to the second choice, a veto when the page
contradicts the file) would keep and drop. Nothing is written to the library; no file is read (the tags come from the
library).

    BDNEX_CONFIG=my.yaml uv run python tools/eval_matching.py run results.json [--sample N] [--checked]
    uv run python tools/eval_matching.py report results.json
    uv run python tools/eval_matching.py compare before.json after.json

``--checked``: the answer key is what *you* confirmed by hand (``bdnex review``: the ``checked`` mark, `unlink` aside), not what the
year or the tags agree with. ``compare`` is the guard for a change of the matcher: run before and after on the same files, then it
lists the files that got worse (right first choice lost, or its score down by more than 3 points) and the ones that got better.
The matcher is given the name each file **arrived** with (``files.original_name``): after a ``move`` the current name is made from the
album, which would give the answer away. ``--part 2/6`` runs one slice of the files, to run several at once and join the results.
``report`` ends with every file whose name says another volume than its album, so you can correct those links.
Keep the results files out of the repository: they hold your file names.
"""
import argparse
import json
import os
import random
import re
import sys


def arrived_as(path: str, original_name: str | None) -> str:
    """The path the matcher is given. A renamed file loses its folder too: bdnex named that after the album."""
    if not original_name or original_name == os.path.basename(path):
        return path
    return original_name


def run(out_path: str, sample: int | None, checked: bool = False, part: str = "") -> None:
    from bdnex.importer import confirm, matching
    from bdnex.importer.registry import create_source
    from bdnex.library import Library
    from bdnex.ui import context

    settings = context.settings()
    from bdnex.importer.registry import offline_settings

    offline = offline_settings(settings)
    with Library.for_settings(settings, readonly=True) as library:
        source = create_source(settings.source, library, offline)
        source.warm()
        files = [f for f in library.query([], files=True) if f["id"] is not None]
        if checked:  # you confirmed the link yourself: that is the answer key
            files = [f for f in files if library.attrs_of("file", library.get_file(f["path"])["id"]).get("checked") not in (None, "unlink")]
        if sample:
            random.seed(5)
            files = random.sample(files, min(sample, len(files)))
        if part:
            number, of = (int(n) for n in part.split("/"))
            files = files[number - 1::of]
        embedded = {}
        matching._embedded_of = lambda source, path: embedded.get(path)  # the tags are in the library: read no file
        results = []
        for number, row in enumerate(files, start=1):
            path = row["path"]
            file, album = library.get_file(path), library.get_album(row["id"])
            if album["source"] != settings.source:  # linked by hand or to another site: its id means nothing to this matcher
                continue
            name = arrived_as(path, file.get("original_name"))
            embedded[name] = file["embedded"] or {}
            found = matching.find_matches(source, name, limit=5)
            evidence = confirm.assess(name, album, file["embedded"] or None)
            results.append({"path": name, "now": path, "album": album["source_id"], "verdict": "confirmed" if checked else evidence.verdict,
                            "reason": evidence.reason, "doubt": found[0].doubt if found else "", "matches": [[m.candidate.source_id, round(m.score, 1)] for m in found]})
            if number % 500 == 0:
                print(f"{number}/{len(files)}", file=sys.stderr, flush=True)
    json.dump(results, open(out_path, "w"))


def compare(before_path: str, after_path: str) -> None:
    """The files a change made worse or better, against the same answer key."""
    before = {e["path"]: e for e in json.load(open(before_path))}
    after = {e["path"]: e for e in json.load(open(after_path))}
    worse, better, drops = [], [], []
    for path in before.keys() & after.keys():
        b, a = before[path], after[path]
        right_before = bool(b["matches"]) and b["matches"][0][0] == b["album"]
        right_after = bool(a["matches"]) and a["matches"][0][0] == a["album"]
        if right_before and not right_after:
            worse.append((path, b, a))
        elif right_after and not right_before:
            better.append((path, b, a))
        elif right_before and right_after and b["matches"][0][1] - a["matches"][0][1] > 3:
            drops.append((path, b, a))

    def line(path, b, a):
        return f"  {os.path.basename(path)[:70]:<70} {b['matches'][:1]} -> {a['matches'][:1]}"

    print(f"{len(before.keys() & after.keys())} files in both. right first choice lost: {len(worse)}; gained: {len(better)}; "
          f"still right but its score fell by more than 3 points: {len(drops)}")
    for title, rows in (("LOST (look at these first)", worse), ("score fell by more than 3", drops), ("gained", better)):
        if rows:
            print(f"\n{title}:")
            for row in sorted(rows)[:25]:
                print(line(*row))
    strong = lambda data: sum(1 for e in data.values() if e["matches"] and e["matches"][0][1] >= 90 and e["matches"][0][0] != e["album"])
    print(f"\nwrong first choices at 90 or more: {strong(before)} before, {strong(after)} after")


def top(entry, skip_same=True):
    matches = entry["matches"]
    first = matches[0] if matches else None
    second = next((m for m in matches[1:] if m[0] != (first or [None])[0]), None)
    return first, second


def report(path: str) -> None:
    data = json.load(open(path))
    truth = [e for e in data if e["verdict"] == "confirmed"]
    looks_wrong = [e for e in data if e["verdict"] in ("doubtful", "contradicted")]
    print(f"{len(data)} linked files; answer key: {len(truth)} confirmed by year, author or the file's own tags; "
          f"{len(looks_wrong)} look wrong.\n")

    def ok(entry):
        first, _ = top(entry)
        return first is not None and first[0] == entry["album"]

    print("first choice vs the answer key, by its score:")
    print(f"{'score':>8} {'files':>6} {'right':>6} {'precision':>9}")
    for low, high in ((100, 101), (95, 100), (90, 95), (85, 90), (80, 85), (70, 80), (0, 70)):
        rows = [e for e in truth if top(e)[0] and low <= top(e)[0][1] < high]
        if rows:
            right = sum(ok(e) for e in rows)
            print(f"{low:>3}-{high - 1 if high > 100 else high:<4} {len(rows):>6} {right:>6} {right / len(rows):>9.1%}")
    print("\napplied unasked at a threshold (first choice >= it): how many, and how many are wrong")
    for threshold in (100, 95, 90, 85, 80, 70):
        rows = [e for e in truth if top(e)[0] and top(e)[0][1] >= threshold]
        wrong = [e for e in rows if not ok(e)]
        print(f"  >= {threshold:<3} {len(rows):>5} applied, {len(wrong):>3} wrong ({len(wrong) / max(1, len(rows)):.1%}); "
              f"{len(truth) - len(rows)} left to ask")
    print("\na margin to the second choice (strong only when first - second >= m):")
    for margin in (0, 2, 5, 10):
        strong = [e for e in truth if top(e)[0] and top(e)[0][1] >= 90]
        kept = [e for e in strong if top(e)[1] is None or top(e)[0][1] - top(e)[1][1] >= margin]
        dropped = [e for e in strong if e not in kept]
        wrong_kept = sum(not ok(e) for e in kept)
        print(f"  m={margin:<3} kept {len(kept):>5} (wrong {wrong_kept:>3}), asked instead {len(dropped):>4} "
              f"(of which right {sum(ok(e) for e in dropped)})")
    sure = [e for e in truth if top(e)[0] and top(e)[0][1] >= 90 and not e.get("doubt")]
    print(f"\nas the matcher now decides (>= 90 and no reason to doubt it): {len(sure)} applied unasked, "
          f"{sum(not ok(e) for e in sure)} wrong; {sum(1 for e in truth if top(e)[0] and top(e)[0][1] >= 90 and e.get('doubt'))} "
          f"strong ones are asked about instead")
    sure_bad = [e for e in looks_wrong if top(e)[0] and top(e)[0][1] >= 90 and not e.get("doubt")]
    print(f"files that look wrong and are still applied unasked: {len(sure_bad)} of {len(looks_wrong)}")
    strong_bad = [e for e in looks_wrong if top(e)[0] and top(e)[0][1] >= 90]
    print(f"\nfiles that look wrong and would be applied unasked (>= 90): {len(strong_bad)} of {len(looks_wrong)}; "
          f"the matcher still picks the album they have for {sum(ok(e) for e in strong_bad)} of them")
    for e in random.Random(2).sample(strong_bad, min(12, len(strong_bad))):
        print(f"  {os.path.basename(e['path'])[:60]:<60} {e['reason'][:110]}")
    volume_mismatches(data)


VOLUME_MISMATCH = re.compile(r"the file says tome [\d, ]+, the album is tome \d+")  # as `confirm._volume_signal` words it
SAME_TITLE = "(same title: perhaps another numbering)"


def volume_mismatches(data: list[dict]) -> None:
    """Every file whose name says another volume than its album, whatever its score: the links to look at by hand."""
    found = [(e, said.group(0)) for e in data if (said := VOLUME_MISMATCH.search(e["reason"]))]
    same_title = [f for f in found if SAME_TITLE in f[0]["reason"]]
    others = [f for f in found if SAME_TITLE not in f[0]["reason"]]
    print(f"\nevery file whose name says another volume than its album: {len(found)}")
    for title, rows in (("the title is not in the file name, so the link may be wrong", others),
                        ("the album's title is in the file name, so perhaps only the numbering differs", same_title)):
        if rows:
            print(f"\n {title}: {len(rows)}")
        for entry, said in sorted(rows, key=lambda row: row[0].get("now") or row[0]["path"]):
            print(f"  {said}: {entry.get('now') or entry['path']}")  # the whole path, to find the file (older results have only the first name)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=("run", "report", "compare"))
    ap.add_argument("file")
    ap.add_argument("other", nargs="?", help="compare: the results after the change")
    ap.add_argument("--sample", type=int)
    ap.add_argument("--checked", action="store_true", help="run: the answer key is the files you confirmed by hand")
    ap.add_argument("--part", default="", help="run: only slice K of N, written K/N")
    args = ap.parse_args()
    if args.mode == "run":
        run(args.file, args.sample, args.checked, args.part)
    elif args.mode == "report":
        report(args.file)
    else:
        compare(args.file, args.other)
