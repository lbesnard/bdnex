"""A new album of a series takes the values you set by hand on the others (a collection, a cycle, a category).

What you set by hand is kept on each album, so a volume that arrives later has none of it: it gets the site's own value
(often the inconsistent one you corrected). This module finds the albums of a series that lack a value the rest of the
series has, **only when the others agree**. When they hold several values nothing can be chosen: that is a *conflict*, shown
for you to check, never settled by bdnex. Nothing is written here without the caller asking: the import asks, `bdnex check
--inherit --fix` asks, and the review screen lists both cases (filter *Other*).

An album you said no to (the mark ``no_inherit``, a list of fields) is left alone for those fields.
"""

from dataclasses import dataclass, field
from typing import Optional

from bdnex.library.models import SITE_KEYS, effective

FIELDS = ("collection", "cycle", "category")
DECLINED = "no_inherit"  # album mark: the fields you said no to, comma separated


@dataclass
class Proposal:
    series_id: int
    series: str
    field: str
    value: str
    album_ids: list[int] = field(default_factory=list)


@dataclass
class Conflict:
    series_id: int
    series: str
    field: str
    values: dict[str, int]  # value -> number of albums that have it
    album_ids: list[int] = field(default_factory=list)  # the albums that have none


def _declined(library, album_id: int) -> set[str]:
    return {name for name in library.attrs_of("album", album_id).get(DECLINED, "").split(",") if name}


def _series(library, only_series: Optional[set[int]]):
    """``{(series_id, field): {value: count}}`` of the hand-set values (an empty text is "no collection" by hand: not a value)."""
    found: dict[tuple[int, str], dict[str, int]] = {}
    for name in FIELDS:
        for row in library.conn.execute(
                f"SELECT series_id, {name} AS v, COUNT(*) AS n FROM albums WHERE series_id IS NOT NULL AND {name} IS NOT NULL AND {name} != '' GROUP BY series_id, {name}"):
            if only_series is None or row["series_id"] in only_series:
                found.setdefault((row["series_id"], name), {})[row["v"]] = row["n"]
    return found


def find(library, album_ids: Optional[list[int]] = None) -> tuple[list[Proposal], list[Conflict]]:
    """What could be inherited, and the series whose albums disagree. ``album_ids``: look only at those albums (a run's new ones)."""
    wanted = set(album_ids) if album_ids is not None else None
    only_series = None
    if wanted is not None:
        marks = ",".join("?" * len(wanted)) or "NULL"
        only_series = {r[0] for r in library.conn.execute(
            f"SELECT DISTINCT series_id FROM albums WHERE series_id IS NOT NULL AND id IN ({marks})", list(wanted))}
    proposals: list[Proposal] = []
    conflicts: list[Conflict] = []
    for (series_id, name), values in sorted(_series(library, only_series).items()):
        series = library.conn.execute("SELECT name FROM series WHERE id = ?", (series_id,)).fetchone()["name"]
        missing = []
        for row in library.conn.execute(f"SELECT id FROM albums WHERE series_id = ? AND {name} IS NULL ORDER BY id", (series_id,)):
            album_id = row["id"]
            if wanted is not None and album_id not in wanted:
                continue
            if name in _declined(library, album_id):
                continue
            album = library.get_album(album_id)
            if len(values) == 1 and name in SITE_KEYS and effective(album, name) == next(iter(values)):
                continue  # the site already says it
            missing.append(album_id)
        if not missing:
            continue
        if len(values) == 1:
            proposals.append(Proposal(series_id, series, name, next(iter(values)), missing))
        else:
            conflicts.append(Conflict(series_id, series, name, values, missing))
    return proposals, conflicts


def apply(library, proposal: Proposal) -> None:
    for album_id in proposal.album_ids:
        library.edit_album(album_id, {proposal.field: proposal.value})


def decline(library, proposal: Proposal) -> None:
    """The person said no: do not ask again about these albums for this field."""
    for album_id in proposal.album_ids:
        fields = _declined(library, album_id) | {proposal.field}
        library.set_attr("album", album_id, DECLINED, ",".join(sorted(fields)))


def _filter_sql(many: bool) -> str:
    """The ``Other`` filter conditions of the review screen (aliases ``a`` and the file's ``f``): one per field, joined with OR."""
    parts = []
    for name in FIELDS:
        site = f"COALESCE(json_extract(a.extra, '$.edition_fields.{SITE_KEYS[name]}'), '')" if name in SITE_KEYS else "''"
        agree = (f"SELECT b.series_id FROM albums b WHERE b.{name} IS NOT NULL AND b.{name} != '' AND b.series_id IS NOT NULL "
                 f"GROUP BY b.series_id HAVING COUNT(DISTINCT b.{name}) {'>' if many else '='} 1")
        value = f"(SELECT MIN(b.{name}) FROM albums b WHERE b.series_id = a.series_id AND b.{name} IS NOT NULL AND b.{name} != '')"
        declined = (f"NOT EXISTS (SELECT 1 FROM album_attrs t WHERE t.album_id = a.id AND t.key = '{DECLINED}' AND ',' || t.value || ',' LIKE '%,{name},%')")
        # several values: every album of the series, so you can see which holds which; one value: the albums that lack it
        parts.append(f"a.series_id IN ({agree})" if many else f"(a.series_id IN ({agree}) AND a.{name} IS NULL AND {declined} AND {site} != {value})")
    return "(a.series_id IS NOT NULL AND (" + " OR ".join(parts) + "))"


TO_INHERIT_SQL = _filter_sql(False)
DIFFER_SQL = _filter_sql(True)
