"""A second opinion on which candidate is the album, learned from files whose link a person confirmed.

The matcher scores each candidate from its words (``matching.py``) and the language model takes points off those it finds unlike the name
(``textmodel.py``). This looks at the same candidates once more and asks, for each, how likely it is the right album: a small logistic
function of 32 numbers (the word score, how the volume agrees, how much of the name the address covers, the model's similarity...). The
weights are in ``bdnex/conf/ranker.json`` and were fitted on 4,400 confirmed files; ``tools/rank_weights.py`` makes them again.

It can only be careful, like the model: it may **put another candidate first** and **give the first choice a doubt** (so it is asked about,
not applied unasked). It never raises a score and never clears a doubt. Without the language model, with fewer than two candidates or without
the weights it does nothing.
"""

from __future__ import annotations

import json
import logging
import math
import re
import unicodedata
from dataclasses import replace
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

WEIGHTS_PATH = Path(__file__).resolve().parent.parent / "conf" / "ranker.json"
MIN_GAP = 0.5  # the first choice must be this much (of a chance, 0-1) ahead of the second to be applied unasked
_weights: dict = {}


def load(path: Optional[Path] = None) -> Optional[dict]:
    """The weights (``None`` when the file is missing or broken: the ranker is then off). Read once per file."""
    key = str(path or WEIGHTS_PATH)
    if key not in _weights:
        try:
            data = json.loads(Path(key).read_text(encoding="utf-8"))
            if not all(len(data[name]) == len(data["features"]) for name in ("mean", "scale", "coef")):
                raise ValueError("the lists have different lengths")
            _weights[key] = data
        except (OSError, ValueError, KeyError) as err:
            logger.debug("the ranker has no weights (%s)", err)
            _weights[key] = None
    return _weights[key]


def _words(text: str) -> list[str]:
    folded = "".join(c for c in unicodedata.normalize("NFD", text.lower()) if unicodedata.category(c) != "Mn")
    return re.findall(r"[a-z0-9]+", folded)


def _numbers(path: str, before: list, cosines: list[float]) -> list[dict]:
    """For each candidate, in the order the word score gave, the numbers the weights were fitted on (``before``: the matches with their
    word scores, before the model took points off)."""
    from rapidfuzz import fuzz

    from bdnex.importer import matching

    query = matching.query_from_filename(path)
    query_words = _words(query)
    query_set = set(query_words)
    volumes = matching.volumes_for(path)
    file_volume = volumes[0] if volumes else -1
    best = max(m.score for m in before)
    top_cosine = max(cosines)
    rows = []
    for rank, (m, cosine) in enumerate(zip(before, cosines)):
        cand = m.candidate
        words = _words(cand.name)
        shared = len(query_set & set(words))
        cand_set = set(words)
        volume = cand.volume if cand.volume is not None else -1
        rows.append({
            "score": m.score, "base": m.base_score, "ceiling": m.ceiling, "rank": rank, "behind": best - m.score,
            "nparts": len(m.parts), "tail": any("ends with the file's whole title" in p for p in m.parts),
            "seriesonly": any("series and volume only" in p for p in m.parts),
            "cwords": len(words), "qwords": len(query_words), "lendiff": len(words) - len(query_words),
            "lenratio": len(words) / max(len(query_words), 1),
            "cover_c": shared / max(len(cand_set), 1), "cover_q": shared / max(len(query_set), 1),
            "extra_c": len(cand_set - query_set), "extra_q": len(query_set - cand_set), "jacc": shared / max(len(query_set | cand_set), 1),
            "ratio": fuzz.ratio(query.lower(), cand.name), "set": fuzz.token_set_ratio(query.lower(), cand.name),
            "sort": fuzz.token_sort_ratio(query.lower(), cand.name), "partial": fuzz.partial_ratio(query.lower(), cand.name),
            "fvol": file_volume, "cvol": volume, "volsame": file_volume >= 0 and file_volume == volume,
            "volmiss": file_volume >= 0 and volume >= 0 and file_volume != volume, "cnovol": volume < 0, "fnovol": file_volume < 0,
            "integral": matching.is_integral(cand), "hs": matching.hors_serie_number(cand) is not None,
            "foreign": matching.foreign_edition(cand) is not None,
            "v1": cosine, "v1_behind": top_cosine - cosine})
    return rows


def chances(rows: list[dict], weights: dict) -> list[float]:
    """How likely each candidate is the album (0-1)."""
    out = []
    for row in rows:
        total = weights["intercept"]
        for name, mean, scale, coef in zip(weights["features"], weights["mean"], weights["scale"], weights["coef"]):
            total += coef * (float(row[name]) - mean) / (scale or 1.0)
        out.append(1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, total)))))
    return out


def reorder(matches: list, before: list, path: str, source) -> list:
    """``matches`` (after the model took points off) in the order of the chances, each with its ``chance``. ``before``: the same candidates as the
    word score ranked them. The list comes back unchanged when the ranker is off or has nothing to go on."""
    if not getattr(source, "ranker", False) or len(before) < 2:
        return matches
    folder = getattr(source, "text_model_folder", "")
    weights = load()
    if not folder or weights is None:
        return matches
    try:
        from bdnex.importer import matching, textmodel

        model = textmodel.load(folder)
        if model is None:
            return matches
        cosines = model.similarities(matching.model_query(path), [m.candidate.name for m in before])
        chance = dict(zip((m.candidate.source_id for m in before), chances(_numbers(path, before, cosines), weights)))
    except Exception:  # a help, never a reason for a match to fail
        logger.debug("the ranker failed on %s", path, exc_info=True)
        return matches
    marked = [replace(m, chance=chance.get(m.candidate.source_id, 0.0)) for m in matches]
    return sorted(marked, key=lambda m: m.chance, reverse=True)


def doubt(matches: list, source) -> str:
    """Why the first choice must be asked about according to the ranker, or ``""``."""
    confidence = float(getattr(source, "ranker_confidence", 0) or 0)
    if not confidence or not matches or not matches[0].chance:
        return ""
    first = matches[0]
    second = next((m for m in matches[1:] if m.candidate.source_id != first.candidate.source_id), None)
    if first.chance < confidence:
        return f"the ranker gives it {first.chance:.0%}: not sure enough to apply unasked"
    if second is not None and first.chance - second.chance < MIN_GAP:
        return f"the ranker gives another album {second.chance:.0%} against {first.chance:.0%}"
    return ""
