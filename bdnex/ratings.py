"""A source's rating of an album: out of 5, with the votes it rests on (``extra["rating_votes"]``, read from the album page).

Five stars of nobody's vote mean nothing, so the votes travel with the rating wherever it is shown.
"""
from __future__ import annotations

from typing import Any, Iterable, Optional

MAX = 5


def rated(rating: Any) -> Optional[float]:
    """The rating as a number, or ``None``: a source writes 0 for "nobody rated it"."""
    try:
        value = float(rating)
    except (TypeError, ValueError):
        return None
    return value if 0 < value <= MAX else None


def votes_of(album: dict[str, Any]) -> Optional[int]:
    """How many votes the album's rating rests on (the page says; ``None`` when it was not read)."""
    extra = album.get("extra")
    value = extra.get("rating_votes") if isinstance(extra, dict) else None
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def stars(rating: Any) -> str:
    """``4.1`` -> ``★★★★☆`` (to the nearest whole star)."""
    value = rated(rating)
    if value is None:
        return ""
    full = min(MAX, int(value + 0.5))
    return "★" * full + "☆" * (MAX - full)


def text(rating: Any, votes: Optional[int] = None) -> str:
    """``★★★★☆ 4.1 (87 votes)``; empty when there is no rating."""
    value = rated(rating)
    if value is None:
        return ""
    note = f" ({votes} vote{'s' if votes != 1 else ''})" if votes else ""
    return f"{stars(value)} {value:.1f}{note}"


def average(pairs: Iterable[tuple[Any, Optional[int]]]) -> tuple[Optional[float], int, int]:
    """The mean of the albums' ratings (each album counts once: a series is as good as its albums, not as its most voted one),
    how many albums were rated, and the votes in all."""
    values = [(r, v or 0) for r, v in ((rated(r), v) for r, v in pairs) if r is not None]
    if not values:
        return None, 0, 0
    return sum(r for r, _ in values) / len(values), len(values), sum(v for _, v in values)
