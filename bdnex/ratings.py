"""A source's rating of an album: out of 5, with the votes it rests on (``extra["rating_votes"]``, read from the album page).

Five stars of nobody's vote mean nothing, so the votes travel with the rating wherever it is shown.
"""
from __future__ import annotations

from typing import Any, Iterable, Optional

MAX = 5
PRIOR_VOTES = 10  # the "weighted" rating counts this many votes at the library's mean: about the median number of votes an album has on the site
# json_extract alone turns JSON booleans into 0 and 1. Match votes_of before doing arithmetic.
VOTES_SQL = "json_extract({album}.extra, '$.rating_votes')"
VALID_VOTES_SQL = "json_type({album}.extra, '$.rating_votes') = 'integer' AND " + VOTES_SQL + " >= 0"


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


# ------------------------------------------------------------------ the weighted rating
# A 5.0 from two votes is not better than a 4.6 from three hundred. The weighted rating (a Bayesian average) pulls a rating toward the mean of the
# library's ratings, the less so the more votes it rests on: ``(votes * rating + PRIOR_VOTES * mean) / (votes + PRIOR_VOTES)``. With no vote count
# read, the site's rating is kept as it is.
def library_mean(conn) -> float:
    """The mean of the ratings of the albums the library knows (0 when none is rated)."""
    row = conn.execute("SELECT AVG(rating) FROM albums WHERE rating > 0").fetchone()
    return float(row[0]) if row and row[0] is not None else 0.0


def weighted(rating: Any, votes: Optional[int], mean: float) -> Optional[float]:
    """The weighted rating of one album, or ``None`` when it has no rating."""
    value = rated(rating)
    if value is None:
        return None
    if votes is None or mean <= 0:
        return value
    return (votes * value + PRIOR_VOTES * mean) / (votes + PRIOR_VOTES)


def weighted_sql(mean: Any, album: str = "a") -> str:
    """The same as an SQL expression (NULL when not rated), for a sort or a query; ``mean`` is a number (written into the text) or an SQL expression."""
    rating, votes = f"{album}.rating", VOTES_SQL.format(album=album)
    mean = mean if isinstance(mean, str) else repr(float(mean))
    valid_votes = VALID_VOTES_SQL.format(album=album)
    return (f"(CASE WHEN {rating} > 0 AND {rating} <= {MAX} THEN CASE "
            f"WHEN {valid_votes} AND ({mean}) > 0 THEN "
            f"({votes} * {rating} + {PRIOR_VOTES} * ({mean})) / ({votes} + {PRIOR_VOTES}) "
            f"ELSE {rating} END END)")


def weighted_average(pairs: Iterable[tuple[Any, Optional[int]]], mean: float) -> Optional[float]:
    """A series' weighted rating: the mean of its albums' weighted ratings (each album once)."""
    values = [w for w in (weighted(r, v, mean) for r, v in pairs) if w is not None]
    return sum(values) / len(values) if values else None
