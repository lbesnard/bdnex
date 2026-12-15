"""Ask, per series, whether new albums take the collection / cycle / category you set by hand on the others (`library/inherit.py`)."""

from __future__ import annotations

from bdnex.library import inherit
from bdnex.ui import results


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def question(proposal) -> str:
    return (f"{proposal.series}: your other albums have the {proposal.field} \"{proposal.value}\". "
            f"Use it for {_plural(len(proposal.album_ids), 'album')} that {'has' if len(proposal.album_ids) == 1 else 'have'} none?")


def conflict_line(conflict) -> str:
    values = ", ".join(f"\"{value}\" ({n})" for value, n in sorted(conflict.values.items()))
    return (f"{conflict.series}: your albums hold several {conflict.field}s: {values}. "
            f"{_plural(len(conflict.album_ids), 'album')} without one: nothing is chosen for you, check them by hand "
            "(the web page's Library, filter Other, \"values differ\")")


def show(library, proposals, conflicts, out, on: bool) -> None:
    """The list `bdnex check --inherit` prints (changes nothing)."""
    for p in proposals:
        print(results.head("to inherit", question(p), on, "note"), file=out)
    for c in conflicts:
        print(results.head("check", conflict_line(c), on, "problem"), file=out)


def offer(library, album_ids, prompter, out, on: bool) -> int:
    """After an import: ask for each series (``prompter`` None: only say how many could). Returns the number of albums changed."""
    proposals, conflicts = inherit.find(library, list(album_ids))
    for c in conflicts:
        print(results.head("check", conflict_line(c), on, "problem"), file=out)
    changed = 0
    if prompter is None:
        count = sum(len(p.album_ids) for p in proposals)
        if count:
            print(f"{_plural(count, 'new album')} could take a collection, cycle or category you set by hand on the rest of its series: "
                  "`bdnex check --inherit` lists them, `--fix` asks.", file=out)
        return 0
    for p in proposals:
        if prompter.confirm(question(p), default=True):
            inherit.apply(library, p)
            changed += len(p.album_ids)
            print(results.head("inherited", f"{p.series}: {p.field} \"{p.value}\" for {_plural(len(p.album_ids), 'album')}", on, "fixed"), file=out)
        else:
            inherit.decline(library, p)  # not asked again for these albums
    return changed
