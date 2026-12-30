"""Comparing two files that hold the same album, and suggesting which to keep.

An album can have several files: the same book as CBZ and CBR, a scan and a digital release... One is
the main file; the others are *spare versions* (placed in ``duplicates.versions_dir``). When a second
file for an album turns up, :func:`compare` lays the two side by side and says what they share, so the
user can choose with the facts in front of them.

Which one is suggested is a **score out of 100** (:func:`scores`, the one place that weighs files). A file that is gone or damaged is
out, whatever its other merits, and so is a PDF that is not clearly bigger than the CBZ or CBR beside it. A best file that is over 10% shorter than another one is for a person to
look at (:func:`lacks_pages`). The rest get points for sharpness, format, size and pages, each measured against the
best file of the group, so a score means something only beside the others of its group.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Optional

from bdnex.formatting import human_size

from bdnex.importer import covers
from bdnex.library.hashing import file_md5
from bdnex.library.scan import inspect_file

ENLARGED = re.compile(r"up[ ._-]?scal", re.IGNORECASE)
KEEP_EXISTING, KEEP_NEW = "keep_existing", "keep_new"
IDENTICAL, SAME_BOOK, PROBABLY_SAME, DIFFERENT = "identical", "same book", "probably the same book", "different"


@dataclass
class FileFacts:
    path: str
    format: str
    size: int
    pages: Optional[int]
    corrupted: bool
    md5: Optional[str]
    cover: Optional[int]  # 64-bit cover hash
    spare: bool = False
    dpi: Optional[int] = None  # how sharp it is (`bdnex/quality.py`): a PDF's real dpi, a CBZ / CBR's estimate
    missing: bool = False  # not on the disk any more: never the one to keep
    enlarged: bool = False  # its name says that a program made its pictures bigger: they have more pixels, and show no more

    @property
    def name(self) -> str:
        return os.path.basename(self.path)


def is_enlarged(*names: Optional[str]) -> bool:
    """One of the names a file has, or had, says that it is an enlarged scan (``UpScale 3840px``)."""
    return any(ENLARGED.search(name) for name in names if name)


def facts_of(library, path: str) -> FileFacts:
    """What is known of a file: from the library when it is registered, else read from the file."""
    row = library.get_file(path)
    if row is not None:
        return FileFacts(row["path"], row["format"], row["size"], row["page_count"], bool(row["corrupted"]),
                         row["md5"], covers.library_cover_hash(library, path), bool(row.get("spare")), row.get("dpi"),
                         enlarged=is_enlarged(os.path.basename(row["path"]), row.get("original_name")))
    info = inspect_file(path)
    return FileFacts(info.path, info.format, info.size, info.page_count, bool(info.corrupted), file_md5(info.path),
                     covers.path_cover_hash(info.path, info.format), dpi=info.dpi, enlarged=is_enlarged(os.path.basename(info.path)))


@dataclass
class Comparison:
    new: FileFacts
    existing: list[FileFacts]
    relation: str  # IDENTICAL | SAME_BOOK | PROBABLY_SAME | DIFFERENT
    suggestion: str  # KEEP_EXISTING | KEEP_NEW
    reason: str


# What each thing is worth.
WEIGHTS = {"sharpness": 50, "size": 25, "format": 20, "pages": 5}
ENOUGH_DPI = 300  # print quality: more pixels than that are not a better read
PDF_LARGER = 1.2  # a PDF is only worth more than a CBZ / CBR (the formats before it in `duplicates.prefer`) from this many times its size
CLOSE = 5  # points: under this the files are about as good as each other, and a person should look


@dataclass
class Score:
    """What a file is worth beside the others of its group. ``total`` is ``None`` for a file that is out, and ``out`` says why."""

    total: Optional[int] = None
    out: str = ""
    parts: dict[str, float] = field(default_factory=dict)  # points per name of WEIGHTS; one that is not known for every file is left out for all


def lacks_pages(pages: Optional[int], others: Optional[int]) -> bool:
    """Whether the first page count is over 10% under the second. Up to there it is a cover, blank pages or a scanner's own page. Beyond, a file worth keeping for its
    score may have a hole in it, which only a person can tell; one that has the best score *and* more pages loses nothing."""
    return bool(pages and others) and (others - pages) * 10 > others


def _format_points(fmt: str, prefer: list[str]) -> int:
    """All the points for the first of ``prefer``. CBZ and CBR hold the same pictures, so one is worth hardly more than the other; the PDF is a step away."""
    points = WEIGHTS["format"]
    for before, name in zip([None, *prefer], prefer):
        if before is not None:
            points -= 1 if "pdf" not in (before, name) else WEIGHTS["format"] - 1
        if name == fmt:
            return max(points, 0)
    return 0


def scores(files: list[FileFacts], prefer: list[str]) -> list[Score]:
    """The score of each file against the others, in the same order. Something not known for every file (an old library has no dpi yet) is not
    counted at all: a file nobody measured never loses to one that was."""
    found = [Score() for _ in files]
    running = list(range(len(files)))

    def leave(out: dict[int, str]) -> None:
        nonlocal running
        if len(out) < len(running):  # (when they all have the same fault it does not tell them apart)
            for index, why in out.items():
                found[index].out = why
            running = [i for i in running if i not in out]

    leave({i: "not on the disk" for i in running if files[i].missing})
    leave({i: "damaged" for i in running if files[i].corrupted})
    most = max((files[i].pages or 0 for i in running), default=0)

    before_pdf = prefer[:prefer.index("pdf")] if "pdf" in prefer else prefer
    rivals = [files[i] for i in running if files[i].format in before_pdf]
    if rivals:  # yours to set by the order of `prefer`: the PDF is out unless it is clearly the bigger file, and then its format is held against it no more
        big = max(rivals, key=lambda f: f.size or 0)
        leave({i: f"a PDF that is not 20% bigger than the {big.format.upper()}" for i in running
               if files[i].format == "pdf" and (files[i].size or 0) < PDF_LARGER * (big.size or 0)})

    group = [files[i] for i in running]
    drawn = max((f.dpi or 0 for f in group if not f.enlarged), default=0)  # an enlarged scan is not sharper than the others for its pixels

    def sharpness(facts: FileFacts) -> int:
        return min(facts.dpi or 0, ENOUGH_DPI, drawn if facts.enlarged and drawn else ENOUGH_DPI)

    sharpest = max((sharpness(f) for f in group), default=0)
    biggest = max((f.size or 0 for f in group), default=0)
    for i in running:
        facts, parts = files[i], found[i].parts
        if all(f.dpi for f in group):
            parts["sharpness"] = WEIGHTS["sharpness"] * sharpness(facts) / sharpest
        parts["format"] = min(_format_points(f.format, prefer) for f in rivals) if rivals and facts.format == "pdf" else _format_points(facts.format, prefer)
        if all(f.size for f in group):
            parts["size"] = WEIGHTS["size"] * facts.size / biggest
        if all(f.pages for f in group):
            parts["pages"] = WEIGHTS["pages"] * max(0, 1 - 10 * (most - facts.pages) / most)  # (none left at 10% fewer)
        found[i].total = round(100 * sum(parts.values()) / sum(WEIGHTS[name] for name in parts))
    originals = max((found[i].total or 0 for i in running if not files[i].enlarged), default=0)
    for i in running:  # about as good as a scan nobody enlarged: that one is the original, and a point for the format or the size does not beat it
        if files[i].enlarged and originals and originals <= (found[i].total or 0) < originals + CLOSE:
            found[i].total = originals - 1
    return found


def _order(facts: FileFacts, score: Score) -> tuple:
    """Higher is better. On a tie the main file stays the main file."""
    return (score.total is not None, score.total or 0, not facts.spare)


def best_of(files: list[FileFacts], prefer: list[str]) -> tuple[int, str, list[Score]]:
    """``(index of the file to keep, why, every score)``. The first of ``files`` wins a tie."""
    found = scores(files, prefer)
    ranked = sorted(range(len(files)), key=lambda i: _order(files[i], found[i]), reverse=True)  # (stable: the first stays first)
    if len(files) < 2:
        return 0, "the only file", found
    best, second = ranked[:2]
    return best, _why(files[best], files[second], found[best], found[second], "other"), found


def _why(better: FileFacts, worse: FileFacts, mine: Score, theirs: Score, worse_is: str) -> str:
    """Why ``better`` beats ``worse`` (``worse_is`` says which one that is: "existing", "new" or "other"): what gained it the most points, first."""
    much_fuller = f"; {better.pages} pages against {worse.pages}" if lacks_pages(worse.pages, better.pages) else ""
    if theirs.total is None:
        if worse.missing and not better.missing:
            return f"the {worse_is} file is not on the disk"
        if worse.corrupted and not better.corrupted:
            return f"the {worse_is} file is damaged"
        return f"the {worse_is} file is {theirs.out}" + much_fuller
    if better.md5 and better.md5 == worse.md5 and mine.total == theirs.total:
        return "the same bytes: nothing tells them apart"
    said = {"sharpness": lambda: f"sharper: {quality_text(better)} against {quality_text(worse)}",
            "format": lambda: f"{better.format} is preferred to {worse.format} (duplicates.prefer)",
            "size": lambda: f"larger: {human_size(better.size)} against {human_size(worse.size)}",
            "pages": lambda: f"{better.pages} pages against {worse.pages}"}
    gains = sorted(((mine.parts[name] - theirs.parts[name], name) for name in mine.parts), reverse=True)
    reasons = [said[name]() for gain, name in gains if gain >= 1 and not (name == "pages" and much_fuller)][:2]
    if mine.total == theirs.total:
        text = "nothing tells them apart" if mine.parts == theirs.parts else f"as good as each other ({mine.total} points each)"
    else:
        text = f"{mine.total} points against {theirs.total}" + (f": {', '.join(reasons)}" if reasons else "")
    text += much_fuller
    if worse.enlarged and not better.enlarged:
        text += f"; the {worse_is} file is an enlarged scan (its name says so)"
    if "sharpness" not in mine.parts:
        text += "; sharpness not compared (not measured for every file)"
    return text


def quality_text(facts: FileFacts) -> str:
    """``~190 dpi (good)``: a PDF's dpi is real, a CBZ / CBR's an estimate (the ``~``)."""
    from bdnex import quality

    if not facts.dpi:
        return ""
    return f"{quality.describe(facts.dpi, facts.format != 'pdf')} ({quality.tier_of(facts.dpi)})"


def relation(a: FileFacts, b: FileFacts) -> str:
    if a.md5 and a.md5 == b.md5:
        return IDENTICAL
    if a.pages and a.pages == b.pages:
        if a.cover is not None and b.cover is not None and not (covers.flat_hash(a.cover) or covers.flat_hash(b.cover)):
            return SAME_BOOK if covers.hash_distance(a.cover, b.cover) <= covers.SAME_COVER_DISTANCE else DIFFERENT
        return PROBABLY_SAME
    return DIFFERENT


def compare(existing: list[FileFacts], new: FileFacts, prefer: list[str]) -> Comparison:
    """``new`` against the files already there. The suggestion keeps the existing best file unless the
    new one is better (never on a tie: the library is left as it is)."""
    files = [*existing, new]
    found = scores(files, prefer)
    at = max(range(len(existing)), key=lambda i: _order(files[i], found[i]))
    best, best_score, new_score = existing[at], found[at], found[-1]
    kind = relation(best, new)
    new_is_better = _order(new, new_score)[:2] > _order(best, best_score)[:2]
    better, worse = (new, best) if new_is_better else (best, new)
    if lacks_pages(better.pages, worse.pages) and not (worse.corrupted or worse.missing):  # (nothing is replaced on a doubt)
        return Comparison(new, existing, kind, KEEP_EXISTING, f"the {'new' if new_is_better else 'existing'} file has the better score and fewer pages ({better.pages} against {worse.pages}): look at both")
    if new_is_better:
        return Comparison(new, existing, kind, KEEP_NEW, _why(new, best, new_score, best_score, "existing"))
    return Comparison(new, existing, kind, KEEP_EXISTING, _why(best, new, best_score, new_score, "new"))


def table(comparison: Comparison, root: Optional[str] = None) -> str:
    """The text shown when asking which version to keep: each file on two lines, then what they share."""
    def shown(facts: FileFacts) -> str:
        path = facts.path
        if root and path.startswith(root.rstrip("/") + "/"):
            path = path[len(root.rstrip("/")) + 1:]
        return path

    def details(facts: FileFacts) -> str:
        pages = f"{facts.pages} pages" if facts.pages is not None else "pages unknown"
        parts = [facts.format, pages, human_size(facts.size), *([quality_text(facts)] if facts.dpi else []), "damaged" if facts.corrupted else "ok"]
        return " · ".join(parts + (["spare version"] if facts.spare else []))

    labels = [f"existing {i}" if len(comparison.existing) > 1 else "existing"
              for i in range(1, len(comparison.existing) + 1)] + ["new"]
    lines = []
    for label, facts in zip(labels, (*comparison.existing, comparison.new)):
        lines.append(f"  {label.ljust(10)}{shown(facts)}")
        lines.append(f"  {' ' * 10}{details(facts)}")
    lines.append("")
    lines.append(f"  {comparison.relation}: " + {IDENTICAL: "the two files have exactly the same bytes",
                                                SAME_BOOK: "same page count and the same cover",
                                                PROBABLY_SAME: "same page count (the covers could not be compared)",
                                                DIFFERENT: "different page count or cover"}[comparison.relation])
    lines.append(f"  suggested: {'keep the existing file' if comparison.suggestion == KEEP_EXISTING else 'keep the new file'}"
                 f" ({comparison.reason})")
    return "\n".join(lines)
