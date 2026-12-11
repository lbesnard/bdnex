"""Fit the weights of the ranker (``bdnex/importer/ranker.py``) from the files you confirmed by hand. Two steps.

The language model has seen the files it was trained on, so the ranker is fitted on the series it did NOT see (``--hold-out``, the same quarter
of the series ``tools/text_model.py pairs --hold-out`` keeps apart): there the model's similarity is as reliable as it will be on new files.

    # 1. the candidates of each file, with the numbers the ranker reads (made by ranker.py itself, so they can not differ from the real ones)
    BDNEX_CONFIG=my.yaml uv run python tools/eval_matching.py run results.json --checked
    BDNEX_CONFIG=my.yaml uv run python tools/rank_weights.py rows results.json rows.json --hold-out
    # 2. fit (numpy and scikit-learn: a scratch environment, never bdnex's) and write the weights file
    python tools/rank_weights.py fit rows.json bdnex/conf/ranker.json

``rows.json`` holds your file names: keep it out of the repository.
"""
import argparse
import json
import sys
import zlib


def held_out(series: str) -> bool:
    return zlib.crc32(series.encode()) % 4 == 0


def make_rows(results_path: str, out_path: str, hold_out: bool) -> None:
    sys.path.insert(0, __import__("os").path.dirname(__file__))
    import text_model
    from bdnex.importer import matching, ranker, textmodel
    from bdnex.importer.registry import create_source, offline_settings
    from bdnex.library import Library
    from bdnex.ui import context

    settings = context.settings()
    rows = []
    with Library.for_settings(settings, readonly=True) as library:
        source = create_source(settings.source, library, offline_settings(settings))
        source.warm()
        by_id = {c.source_id: c for c in source._load_index()}
        model = textmodel.load(textmodel.resolve(settings.match, settings.library_path))
        if model is None:
            sys.exit("no language model: set match.text_model (the ranker reads its similarity)")
        source.text_model_folder = ""  # the candidates as the words ranked them, before the model
        seen = {}
        original = matching._doubts
        matching._doubts = lambda src, path, ms, *a, **k: seen.update(ms=list(ms)) or original(src, path, ms, *a, **k)
        matching._embedded_of = lambda src, path: {}
        results = json.load(open(results_path))
        for number, entry in enumerate(results, 1):
            gold = by_id.get(entry["album"])
            if gold is None or (hold_out and not held_out(text_model.series_of(gold.url))):
                continue
            matching.find_matches(source, entry["path"], limit=8)
            found = sorted(seen.get("ms", []), key=lambda m: m.score, reverse=True)
            if len(found) < 2:
                continue
            cosines = model.similarities(matching.model_query(entry["path"]), [m.candidate.name for m in found])
            numbers = ranker._numbers(entry["path"], found, cosines)
            rows.append({"series": text_model.series_of(gold.url),
                         "candidates": [{**{k: float(v) for k, v in n.items()}, "y": int(m.candidate.source_id == entry["album"])} for m, n in zip(found, numbers)]})
            if number % 500 == 0:
                print(f"{number}/{len(results)}", file=sys.stderr, flush=True)
    json.dump(rows, open(out_path, "w"))
    print(f"{len(rows)} files, {sum(len(r['candidates']) for r in rows)} candidates", file=sys.stderr)


def fit(rows_path: str, out_path: str, C: float) -> None:
    import numpy as np
    from sklearn.linear_model import LogisticRegression
    from sklearn.model_selection import GroupKFold
    from sklearn.preprocessing import StandardScaler

    rows = json.load(open(rows_path))
    features = [k for k in rows[0]["candidates"][0] if k != "y"]
    X = np.array([[c[k] for k in features] for r in rows for c in r["candidates"]])
    y = np.array([c["y"] for r in rows for c in r["candidates"]])
    groups = np.array([i for i, r in enumerate(rows) for _ in r["candidates"]])
    series = np.array([r["series"] for r in rows for _ in r["candidates"]])
    top1 = []
    for train, test in GroupKFold(5).split(X, y, series):  # an honest figure: never a series in both parts
        scaler = StandardScaler().fit(X[train])
        chance = LogisticRegression(C=C, max_iter=5000).fit(scaler.transform(X[train]), y[train]).predict_proba(scaler.transform(X[test]))[:, 1]
        for g in np.unique(groups[test]):
            mine = np.where(groups[test] == g)[0]
            top1.append(bool(y[test][mine[np.argmax(chance[mine])]]))
    print(f"cross-validated first choice right: {100 * np.mean(top1):.1f}% of {len(top1)} files", file=sys.stderr)
    scaler = StandardScaler().fit(X)
    model = LogisticRegression(C=C, max_iter=5000).fit(scaler.transform(X), y)
    json.dump({"features": features, "mean": scaler.mean_.tolist(), "scale": scaler.scale_.tolist(), "coef": model.coef_[0].tolist(),
               "intercept": float(model.intercept_[0]), "trained_on": int(len(rows))}, open(out_path, "w"), indent=1)
    print(f"written {out_path}", file=sys.stderr)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="step", required=True)
    one = sub.add_parser("rows")
    one.add_argument("results")
    one.add_argument("out")
    one.add_argument("--hold-out", action="store_true")
    two = sub.add_parser("fit")
    two.add_argument("rows")
    two.add_argument("out")
    two.add_argument("--C", type=float, default=1.0)
    args = ap.parse_args()
    make_rows(args.results, args.out, args.hold_out) if args.step == "rows" else fit(args.rows, args.out, args.C)
