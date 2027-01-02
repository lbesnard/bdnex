"""Score filename -> album candidates and turn them into a recommendation."""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, replace
from enum import Enum
from typing import Optional

from bdnex.importer import ranker
from bdnex.importer.source import Candidate

logger = logging.getLogger(__name__)

# What the adjustments after the title score are worth, in points of the 0-100 score (``match.volume_bonus`` and the other options override them).
DEFAULT_WEIGHTS = {"volume_match": 5.0, "volume_mismatch": 15.0, "year_match": 2.0, "author_match": 3.0}
MIN_MARGIN = 10.0  # a first choice with another album this close behind is not sure
SERIES_QUERY_CAP = 89.0  # matched on series + volume only: always ask, never apply silently
NO_VOLUME_CAP = 85.0  # the file has a volume but the album has none (e.g. an album named like the series)
VOLUME_MISMATCH_CAP = 85.0  # a wrong volume is never a strong match, whatever the title says
FOREIGN_EDITION_CAP = 85.0  # the album is a foreign-language edition (`...-en-anglais-...`) and the file does not say that language
INTEGRAL_BONUS = 8.0  # the file says "intégrale" (and gives no volume) and the album is one
INTEGRAL_NUMBERED_PENALTY = 8.0  # ... and the album is a single tome of the series: not the collected edition
INTEGRAL_VOLUME_BONUS = 3.0  # ... and the album is one volume of several collected ones (`INT2`) while the file does not say which


class Recommendation(Enum):
    STRONG = "strong"  # apply without asking
    MEDIUM = "medium"  # ask the user
    NONE = "none"  # no usable match


@dataclass(frozen=True)
class Match:
    candidate: Candidate
    score: float  # 0-100, after the volume adjustment
    base_score: float  # plain title similarity
    doubt: str = ""  # why it must not be applied unasked even with a strong score ("" = no reason to doubt it)
    parts: tuple[str, ...] = ()  # what moved the score after the title score, in words (`bdnex candidates` shows them)
    ceiling: float = 100.0  # what no later bonus (a year, an author) may lift the score above: the caps of a wrong or missing volume
    chance: float = 0.0  # how likely the ranker (``ranker.py``) thinks this is the album, 0-1; 0: it was not asked
    title_number: bool = False  # the number the file has is a word of this album's title, not a volume (`La Légende des 20 siècles`): its volume is not held against it


VOLUME_GROUP = re.compile(r"^\s*(?:t|tome|vol\.?|n°|#)?\s*0*\d{1,3}\s*$", re.I)
GROUPS = re.compile(r"\(([^()]*)\)|\[([^\[\]]*)\]")


# what a scanner's team adds at the end of a name: `@9-art-BD`, `@N_art_BD_FR`, `@BD_fr`, `@9`. Its 9 is no volume. Only these words: `@ctivists` is a title.
SCAN_TAG = re.compile(r"(?<=.)@(?:[\s_.\-]*(?:9|n|art|livre|bd|db|fr)(?![^\W_]))*[\s_.\-]*(?:\(\d+\)\s*)?(?=(?:\.\w{2,4})?$)", re.I)


def _drop_groups(text: str) -> str:
    """Remove ``(Author)`` and ``[2021]`` parts, which are not in the album title, and the scanner's tag (:data:`SCAN_TAG`).

    A group that is only a volume number (``(T3)``, ``[12]``) is kept, as is any group when removing
    them would leave nothing.
    """
    def replace(match: re.Match) -> str:
        inner = match.group(1) if match.group(1) is not None else match.group(2)
        return f" {inner} " if VOLUME_GROUP.match(inner) else " "

    text = SCAN_TAG.sub("", text)
    stripped = GROUPS.sub(replace, text)
    return stripped if re.search(r"\w", stripped) else text


NAME_GROUP = re.compile(r"\(([^()]*)\)")
NOT_NAMES = frozenset({"os", "oneshot", "one", "shot", "hd", "lq", "hq", "sd", "fr", "vf", "vo", "en", "hs", "int", "integrale", "complet", "complete", "fin",
                      "scan", "scans", "digital", "numerique", "cbz", "cbr", "pdf", "color", "colour", "nb", "bw"})  # what a group says about the file, not about the book


def group_words(path: str) -> str:
    """The words of the file name's parenthesised groups that look like names (``La Digue (Corbeyran, Alfred)`` -> ``Corbeyran Alfred``), or ``""``.

    The query drops them (:func:`_drop_groups`): they are rarely in the album's title. But a series that shares its name with others is told apart
    in the album list by its authors (``Digue-Corbeyran-Alfred-La-Digue``, ``Digue-Fortemps-La-digue``), and then they are exactly the words that
    say which one. Letters only (a year, ``T3``, ``2nd ed.`` are not names), one to four words per group, nothing the group says about the file
    (``OS``, ``HD``, ``fr``)."""
    stem = os.path.splitext(os.path.basename(path))[0]
    found: list[str] = []
    for inner in NAME_GROUP.findall(stem):
        if VOLUME_GROUP.match(inner):
            continue
        parts = [w for w in re.split(r"[\s,;&_\-.+/]+", inner) if w]
        if not 1 <= len(parts) <= 4 or any(not re.fullmatch(r"[^\W\d_]{3,}", w) or w.lower() in NOT_NAMES for w in parts):
            continue
        found += parts
    return " ".join(found)


TITLE_TAIL_FLOOR = 88.0  # at least this for an album whose address ENDS with the file's whole title (the series name before it is long, the title is exact)


def _tokens(text: str) -> list[str]:
    import unicodedata

    return re.findall(r"[a-z0-9]+", unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower())


def title_tail(path: str, cand: Candidate) -> bool:
    """Does the album's address end with the file's whole title, stopwords included (``Le politique descend du singe`` for
    ``Ces-primates-qui-nous-gouvernent-Le-politique-descend-du-singe``)? Three words at least, and a file with no number in its name: a short title ends many
    addresses. The album's own name is then the series name plus a title that is exactly the file's, which the words count scores low when the series
    name is long (``L-homme-politique-descend-du-singe`` has the same words but not the same title)."""
    words = _tokens(query_from_filename(path))
    if len(words) < 3 or any(w.isdigit() for w in words):
        return False
    slug = re.sub(r"\.html$", "", cand.url.rsplit("/", 1)[-1])
    slug = re.sub(r"^BD-", "", slug)
    slug = re.sub(r"-\d+$", "", slug)  # the album's number on the site
    tokens = _tokens(slug)
    return len(tokens) > len(words) and tokens[-len(words):] == words


NAMED_BONUS = 6.0  # points for an album whose address has every word of the file's parenthesised names (see :func:`group_words`)


def _folded_words(text: str) -> set[str]:
    import unicodedata

    return set(unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower().split())


def _plain_name(path: str) -> str:
    """The file's name as words: no extension, no groups, and no quality tag of a scan glued to a number (`Death_Note_-_003lq`)."""
    text = re.sub(r"[_\-.]+", " ", _drop_groups(os.path.splitext(os.path.basename(path))[0]))
    return re.sub(r"(?<=\d)(?:lq|hq|hd|sd)\b", "", text, flags=re.I)


def query_from_filename(path: str) -> str:
    """``/x/Nains - T01 - Redwin (Author) [2015].cbz`` -> ``Nains 1 Redwin``."""
    text = _plain_name(path)
    text = re.sub(r"\b(\d{1,3})\s+(?:of|de|sur)\s+\d{1,3}\b", r"\1", text, flags=re.I)  # "3 of 6" -> 3
    # "T01" / "Tome 1" / "Vol. 3" / "v02" -> a number: the sitemap slugs keep only the number
    # (but a name that opens with `V2` and says its volume after it is of the series `V2`)
    said = preferred_volume_marker(text)
    text = VOLUME_MARKER.sub(lambda m: m.group(0) if said.start() and re.match(r"\s*v\d", text[:m.end()], re.I) and not text[:m.start()].strip()
                             else m.group(1) or m.group(2) or m.group(3), text)
    return re.sub(r"\s+", " ", text).strip()


# `Tome 105`, `T01`, `Vol. 3`, `v02`; v must touch the number, as must a 3-digit number after t / vol (`T105`): `Vol 714 pour Sydney` is a title
VOLUME_MARKER = re.compile(r"\b(?:tome\s*0*(\d{1,3})|(?:vol|t)\s*0*(\d{1,2})|(?:vol|t|v)0*(\d{1,3}))\b", re.I)


def preferred_volume_marker(text: str) -> Optional[re.Match]:
    """The first marker of the highest priority: T/Tome, then Vol, then v."""
    markers = list(VOLUME_MARKER.finditer(text))
    for prefix in ("t", "vol", "v"):
        for marker in markers:
            if marker.group(0).lower().startswith(prefix):
                return marker
    return None


def explicit_volume(path: str) -> Optional[int]:
    """The volume a file name SAYS it is: ``T01``, ``Tome 1``, ``Vol. 3``, ``v02``. A bare number may be part of the title (``CYCLE 2 - Tome 01``
    is volume 1 of a series whose second cycle this is), so when the name says it, that number wins. ``Tome`` and ``T`` are read before
    ``Vol``, then ``v``: a series is often called ``Thor Vol2`` (its second run), and then ``Thor Vol2 - T05`` is volume 5. ``None``: it does not say."""
    found = preferred_volume_marker(_plain_name(path))
    return int(found.group(1) or found.group(2) or found.group(3)) if found else None


def other_volume(path: str) -> Optional[int]:
    """The second volume a name with a bare ``v2`` can mean: 5 for ``Series 05 v2`` (volume 2, or another scan of volume 5?) and 9 for
    ``Cyborg 009 v02``. Only the album says which it is (see :func:`number_of_title`), and else its cover. ``None``: one reading only."""
    text = _plain_name(path)
    marker = preferred_volume_marker(text)
    if marker is None or not re.match(r"v\d", marker.group(0), re.I):
        return None
    before = re.findall(r"(?<!\w)\d{1,3}(?!\w)", text[:marker.start()])
    return int(before[-1]) if before and int(before[-1]) != explicit_volume(path) else None


def number_of_title(number: Optional[int], cand: Candidate) -> bool:
    """Is ``number`` a word of this album's name, its volume aside (``cyborg 009 2``, volume 2: yes for 9)?"""
    return number is not None and number != cand.volume and number in {int(t) for t in cand.name.split() if t.isdigit()}


def queries_for(path: str) -> list[str]:
    """Queries to try for a file, from the most to the least specific.

    1. the file name;
    2. the file name behind its folder's name (``Achille Talon/Tome 20 - Viva Papa.pdf``);
    3. series and volume only, from the folder name and from the words before the volume number
       (``Loup Noir 5``, ``Drain 2``): file names often carry authors, years or a collection that
       the album's name does not.

    Queries that add nothing are left out.
    """
    query = query_from_filename(path)
    folder = query_from_filename(os.path.dirname(path) + ".x") if os.path.dirname(path) else ""
    words = query.split()
    queries = [query]
    if folder and not set(folder.lower().split()) <= {w.lower() for w in words}:
        queries.append(f"{folder} {query}")
    names = group_words(path)
    if other_volume(path) is not None:  # `Series 05 v2` read as another scan of volume 5
        text = _plain_name(path)
        queries.append(re.sub(r"\s+", " ", text[:preferred_volume_marker(text).start()]).strip())
    if names:  # the same name with its authors: found by albums whose address carries them (a series that shares its name with others)
        queries.append(f"{query} {names}")
    return queries


def series_queries(path: str) -> list[str]:
    """``series volume`` queries (``Loup Noir 5``, ``Drain 2``), from the folder name and from the
    words before the volume number in the file name.

    File names often carry authors, years or a collection that the album's name does not, but the
    series and the volume are reliable. Their matches are capped at :data:`SERIES_QUERY_CAP`.
    """
    query = query_from_filename(path)
    wanted = volumes_for(path)
    if not wanted:
        return []
    folder = query_from_filename(os.path.dirname(path) + ".x") if os.path.dirname(path) else ""
    lead = []
    for word in query.split():
        if re.fullmatch(r"\d{1,3}", word):
            break
        lead.append(word)
    queries = []
    for series in (folder, " ".join(lead)):
        text = f"{series} {wanted[0]}" if series else ""
        if text and text not in queries:
            queries.append(text)
    return queries


def small_number(token: str) -> Optional[int]:
    """The volume a token can stand for: ``3``, ``03``, ``V3``, ``#3`` (numbers of more than three digits are years)."""
    marked = re.fullmatch(r"[v#]0*(\d{1,3})", token)
    if marked:
        return int(marked.group(1))
    return int(token) if token.isdigit() and len(token) <= 3 else None


def numeric_title(tokens: list[str]) -> tuple[list[str], Optional[int]]:
    """When a name opens with numbers, which of them are the title and which is the volume: ``(title numbers, volume)``.

    ``14 18 2`` (from ``14-18 - T02``) is the series ``14-18``, volume 2; ``666 1`` is ``666``, volume 1. A single leading
    number is left alone (``100 bullets 1``: the title has words, the caller reads the volume). ``([], None)`` when the
    name does not open with at least two numbers.
    """
    run = 0
    while run < len(tokens) and small_number(tokens[run]) is not None:
        run += 1
    if run < 2:
        return [], None
    return tokens[:run - 1], small_number(tokens[run - 1])


def volumes_for(path: str) -> list[int]:
    """The volume number(s) a file name asks for: the one after a numeric title (``14-18 - T02``: 2, not 14, 18 and 2),
    both readings of ``Series 05 v2``, else every number that looks like a volume."""
    said = explicit_volume(path)
    if said is not None:
        other = other_volume(path)
        return [said] if other is None else [said, other]
    title, volume = numeric_title(query_from_filename(path).lower().split())
    return [volume] if title and volume is not None else volumes_in(query_from_filename(path))


CLOCK_TIME = re.compile(r"\b\d{1,2}[hm]\d{2}\b", re.I)  # `13m28`, `24h01`: a title that is a time, not a title with a volume glued to it


def volumes_in(query: str) -> list[int]:
    """Numbers that look like volume numbers in a file name (``T01``, ``Tome 3``, ``- 2 -``)."""
    found = [int(n) for n in re.findall(r"(?:\bt|\btome\s*|\bvol\.?\s*|\b#)\s*0*(\d{1,3})\b", query, re.I)]
    if not found:
        found = [int(n) for n in re.findall(r"\bv0*(\d{1,3})\b", _drop_groups(query), re.I)][:1]
    if not found:
        found = [int(n) for n in re.findall(r"(?<![\d\w])0*(\d{1,3})(?![\d\w])", query)]  # every number: the title may hold one (`Fantastic 4 20`) but so may what follows the volume (`07 - Les 3 crimes`); measured: no rule on the position does better
    if not found:  # last resort: the number glued to the title (``SOA1``, ``SonOfAnarchy6``), but not the end of a time (``13m28``)
        found = [int(n) for n in re.findall(r"(?<=[^\W\d_])0*(\d{1,3})\b", CLOCK_TIME.sub(" ", query))][-1:]
    return found


INTEGRAL_WORD = re.compile(r"\bint[eé]grales?\b", re.I)
INTEGRAL_ADDRESS = re.compile(r"-INT\d*(?:-|\.html)")  # Bédéthèque's address of a collected edition: ...-INT-...
INTEGRAL_NUMBER = re.compile(r"-INT(\d+)(?:-|\.html)")  # ... of the second of several: ...-INT2-...


INTEGRAL_TOKEN = re.compile(r"(?<![a-z])int(?=\d)", re.I)  # the file's own `INT3` (the site's way of writing "intégrale 3")
HS_TOKEN = re.compile(r"(?<![a-z])hs(?=\d)", re.I)  # `HS2`: the second hors-série
HS_NUMBER = re.compile(r"-HS(\d+)(?:-|\.html)")  # the site's address of a hors-série: ...-HS2-...


def _spaced(text: str) -> str:
    """``_`` and ``.`` are letters to a regex word boundary: ``Blanche_Epiphanie_Intégrale_NB_02`` has no word "Intégrale" until they are spaces."""
    return text.replace("_", " ").replace(".", " ")


def asks_for_integral(query: str) -> bool:
    """The file name says it is an intégrale (a collected edition): the word, or the site's own ``INT3``."""
    query = _spaced(query)
    return bool(INTEGRAL_WORD.search(query) or INTEGRAL_TOKEN.search(query))


def asks_for_hors_serie(query: str) -> bool:
    """The file name carries ``HS2`` (a numbered hors-série)."""
    return bool(HS_TOKEN.search(_spaced(query)))


def hors_serie_number(cand: Candidate) -> Optional[int]:
    found = HS_NUMBER.search(cand.url or "")
    return int(found.group(1)) if found else None


def is_integral(cand: Candidate) -> bool:
    """The album is a collected edition: its address says ``INT``, or its name says intégrale."""
    return bool(INTEGRAL_ADDRESS.search(cand.url or "")) or bool(INTEGRAL_WORD.search(cand.name or ""))


def integral_number(cand: Candidate) -> Optional[int]:
    """Which of several collected editions the album is (``INT2``: the second), ``None`` for the one (`INT`, the whole series)."""
    found = INTEGRAL_NUMBER.search(cand.url or "")
    return int(found.group(1)) if found else None


# Bédéthèque lists foreign editions of an album under their own address: `Kenya-en-anglais-Tome-1-...`. A French file is not that one.
FOREIGN_EDITION = re.compile(r"-en-(anglais|allemand|espagnol|italien|portugais|neerlandais|japonais|chinois|polonais|breton)-")
LANGUAGE_WORDS = {  # what a file name says when it is that edition
    "anglais": {"eng", "english", "anglais"}, "allemand": {"ger", "german", "allemand", "deutsch"},
    "espagnol": {"spa", "spanish", "espagnol", "castellano"}, "italien": {"ita", "italian", "italiano", "italien"},
    "portugais": {"portuguese", "portugais", "ptbr"}, "neerlandais": {"dutch", "nederlands", "neerlandais"},
    "japonais": {"jap", "japanese", "japonais"}, "chinois": {"chinese", "chinois"}, "polonais": {"polish", "polonais"},
    "breton": {"breton", "brezhoneg"}}


def foreign_edition(cand: Candidate) -> Optional[str]:
    """The language of a foreign edition (``anglais``), from the album's address; ``None`` for the French one."""
    found = FOREIGN_EDITION.search(cand.url or "")
    return found.group(1) if found else None


def languages_named(name: str) -> frozenset:
    """The foreign languages the file name says (``[GER]``, ``(English)``, ``en anglais``)."""
    words = set(re.split(r"[^a-z0-9]+", name.lower()))
    return frozenset(lang for lang, names in LANGUAGE_WORDS.items() if words & names)


def weight(source, name: str) -> float:
    """What an adjustment is worth: the ``match.*_bonus`` and ``*_penalty`` options of the configuration, else :data:`DEFAULT_WEIGHTS`."""
    return float((getattr(source, "weights", None) or {}).get(name, DEFAULT_WEIGHTS[name]))


def rerank(query: str, hits: list[tuple[Candidate, float]], wanted: Optional[list[int]] = None,
           source=None, integral: Optional[bool] = None, integral_numbered: bool = False,
           languages: frozenset = frozenset(), bare_numbers: bool = False) -> list[Match]:
    """Adjust title scores with the volume number found in the file name (``wanted``: the volumes already worked out).

    ``integral_numbered``: the name is an intégrale WITHOUT a ``T``/``Tome`` marker (``Intégrale 2``), so its number is the
    collected edition's, not a tome's (``Intégrale - T05`` says tome 5: the number is a volume)."""
    wanted = volumes_in(query) if wanted is None else wanted
    bonus, penalty = weight(source, "volume_match"), weight(source, "volume_mismatch")
    if integral is None:
        integral = asks_for_integral(query)  # (a word in parentheses is gone from the query: `find_matches` reads it in the whole name)
    integral_exists = bool(integral) and any(is_integral(cand) for cand, _ in hits)
    hors_serie = asks_for_hors_serie(query)
    matches = []
    for cand, base in hits:
        score, parts, ceiling = base, [], 100.0
        wanted_c, title_number = wanted, False
        if wanted and bare_numbers and cand.volume is not None and not is_integral(cand):  # (a numbered tome: an intégrale `INT-1-a-4` has its range in its address)
            # `La Légende des 20 siècles`: the file names no volume, and its 20 is a word of this album's title (`legende 20 siecles 1 ...`)
            in_title = {int(t) for t in cand.name.split() if t.isdigit()} - ({cand.volume} if cand.volume is not None else set())
            if set(wanted) <= in_title:
                wanted_c, title_number = [], True
                parts.append(f"{', '.join(map(str, wanted))} is a word of the album's title, not a volume")
        # "Intégrale 2" asks for the collected edition: a numbered tome 2 is not what it asks for, whatever its number says
        numbered_for_integral = integral_numbered and bool(integral_exists) and cand.volume is not None and not is_integral(cand)
        if numbered_for_integral and wanted_c:
            score -= INTEGRAL_NUMBERED_PENALTY
            parts.append(f"the file is an intégrale, the album is tome {cand.volume}: -{INTEGRAL_NUMBERED_PENALTY:g}")
        elif wanted_c and cand.volume is not None:
            if cand.volume in wanted_c:
                score += bonus
                parts.append(f"volume {cand.volume} asked for and found: +{bonus:g}")
            else:
                score = min(score - penalty, VOLUME_MISMATCH_CAP)
                ceiling = VOLUME_MISMATCH_CAP
                parts.append(f"the file says volume {', '.join(map(str, wanted_c[:2]))}, the album is volume {cand.volume}: "
                             f"-{penalty:g}, at most {VOLUME_MISMATCH_CAP:g}")
        elif wanted_c and cand.volume is None and integral and is_integral(cand) and integral_number(cand) in wanted_c:
            score += bonus  # "Intégrale 2" and the album is `INT2`
            parts.append(f"intégrale {integral_number(cand)} asked for and found: +{bonus:g}")
        elif wanted_c and cand.volume is None and hors_serie and hors_serie_number(cand) in wanted_c:
            score += bonus  # `HS2` in the file and `-HS2-` in the album's address
            parts.append(f"hors-série {hors_serie_number(cand)} asked for and found: +{bonus:g}")
        elif wanted_c and cand.volume is None:
            if score > NO_VOLUME_CAP:
                parts.append(f"the file has a volume, the album has none: at most {NO_VOLUME_CAP:g}")
            score = min(score, NO_VOLUME_CAP)
            ceiling = NO_VOLUME_CAP
        edition = foreign_edition(cand)
        if edition and edition not in languages:  # `Kenya-en-anglais-Tome-1` for a file that does not say English: not that album
            score = min(score, FOREIGN_EDITION_CAP)
            ceiling = min(ceiling, FOREIGN_EDITION_CAP)
            parts.append(f"the album is the {edition} edition and the file does not say so: at most {FOREIGN_EDITION_CAP:g}")
        if integral and not wanted_c:  # "Universal War One (Intégrale).cbz": the collected edition, not tome 5 that has the same title words
            if is_integral(cand):
                points = INTEGRAL_BONUS if integral_number(cand) is None else INTEGRAL_VOLUME_BONUS  # the whole one, or one of several
                score += points
                which = "" if integral_number(cand) is None else f" (one of several, number {integral_number(cand)})"
                parts.append(f"the file is an intégrale and so is the album{which}: +{points:g}")
            elif cand.volume is not None and integral_exists:  # (without one among the candidates, a penalty would only lift unrelated albums)
                score -= INTEGRAL_NUMBERED_PENALTY
                parts.append(f"the file is an intégrale, the album is tome {cand.volume}: -{INTEGRAL_NUMBERED_PENALTY:g}")
        matches.append(Match(cand, max(0.0, min(100.0, score)), base, parts=tuple(parts), ceiling=ceiling, title_number=title_number))
    return sorted(matches, key=lambda m: m.score, reverse=True)


def adjust_by_facts(matches: list[Match], path: str, embedded: Optional[dict], facts_of, source=None) -> list[Match]:
    """Rank candidates whose page was read by what it says: a year or an author that agrees earns a few points. Nothing is
    ever taken away: a candidate whose page was never read has no facts, so a penalty would push every album that is
    known below the ones that are not (measured on a real library: it moved correct matches to wrong ones). A
    contradiction is dealt with by :func:`contradicted`, which only keeps a match from being applied unasked."""
    from bdnex.importer import confirm

    stem = os.path.splitext(os.path.basename(path))[0]
    years = confirm.years_named(stem, embedded or {})
    year_bonus, author_bonus = weight(source, "year_match"), weight(source, "author_match")
    adjusted = []
    for match in matches:
        facts = facts_of(match.candidate)
        if not facts:
            adjusted.append(match)
            continue
        score, parts = match.score, list(match.parts)
        if confirm.year_agrees(years, facts.get("year")):
            score += year_bonus
            parts.append(f"the year {facts['year']} agrees: +{year_bonus:g}")
        shared = confirm.author_words(stem, facts) & confirm.credit_words(facts)
        if shared:
            score += author_bonus
            parts.append(f"an author ({', '.join(sorted(shared)[:2])}) agrees: +{author_bonus:g}")
        score = min(score, max(match.ceiling, match.score))  # a wrong or missing volume stays capped: a year or an author does not undo it
        if score <= match.score:
            adjusted.append(match)  # nothing was added (or the ceiling took it all back): no line saying so
            continue
        adjusted.append(replace(match, score=max(0.0, min(100.0, score)), parts=tuple(parts)))
    return sorted(adjusted, key=lambda m: m.score, reverse=True)


def model_query(path: str) -> str:
    """What the language model reads of a file: its name, behind its folder's name when that has words the name has not (as ``queries_for``)."""
    query, folder = query_from_filename(path), query_from_filename(os.path.dirname(path) + ".x") if os.path.dirname(path) else ""
    return f"{folder} {query}" if folder and not set(folder.lower().split()) <= set(query.lower().split()) else query


def adjust_by_text_model(matches: list[Match], path: str, source) -> list[Match]:
    """Take points off the candidates a small language model finds less like the file name than the closest one (``textmodel.py``).

    Only ever takes away: a candidate's score is never raised, so the model can reorder the choices and make the first one doubtful,
    but a file that was not applied unasked before is not applied now (measured on 1,169 files of series the model had never seen:
    adding its similarity to the score applied 1,164 files at 90 or more, 216 of them wrong; taking points away applied 652, 24 wrong,
    against 668 and 32 without it). Without the model (not set, not installed) the matches are returned as they are."""
    folder = getattr(source, "text_model_folder", "")
    penalty = float(getattr(source, "text_model_penalty", 0) or 0)
    if not folder or not penalty or len(matches) < 2:
        return matches
    from bdnex.importer import textmodel

    model = textmodel.load(folder)
    if model is None:
        return matches
    try:
        like = model.similarities(model_query(path), [m.candidate.name for m in matches])
    except Exception:  # a help, never a reason for a match to fail
        logger.debug("the language model failed on %s", path, exc_info=True)
        return matches
    closest, out = max(like), []
    for match, cosine in zip(matches, like):
        behind = closest - cosine
        if behind * penalty < 0.5:
            out.append(match)
            continue
        out.append(replace(match, score=max(0.0, match.score - behind * penalty),
                           parts=(*match.parts, f"the file name reads less like this album than like another: -{behind * penalty:.0f}")))
    return sorted(out, key=lambda m: m.score, reverse=True)


def find_matches(source, path: str, limit: int = 5) -> list[Match]:
    """The best albums of ``source`` for one file, scored 0-100 and best first. No network access.

    ``source`` is a :class:`~bdnex.importer.source.MetadataSource`. The file name is tried alone and
    behind its folder's name; then ``series volume`` queries are tried, whose matches never score
    above :data:`SERIES_QUERY_CAP` since nothing confirms the title.
    """
    best: dict[str, tuple] = {}  # source_id -> (candidate, best score, found by a series query)
    integral_file = asks_for_integral(os.path.splitext(os.path.basename(path))[0])
    embedded = _embedded_of(source, path) or {}  # {}: looked at, nothing there (not read twice)
    named, extra = embedded_hint(source, path, embedded)
    title_numbers, _ = numeric_title(query_from_filename(path).lower().split())
    by_number = getattr(source, "numeric_title_candidates", None)
    if title_numbers and by_number:  # a title made of numbers (14-18, 666) has no word to look an album up by
        for cand, score in by_number(title_numbers, limit=limit * 4):
            best[cand.source_id] = (cand, score, False)
    for text, by_series in ([(t, False) for t in queries_for(path)] + [(t, True) for t in series_queries(path)]
                            + [(t, True) for t in extra]):
        for cand, score in source.candidates(text, limit=limit):
            if cand.source_id not in best or score > best[cand.source_id][1]:
                best[cand.source_id] = (cand, score, by_series)
    names = _folded_words(group_words(path))
    if names:  # an album whose address carries every author named in the file's parentheses is the one among several of the same title
        for sid, (cand, score, by_series) in list(best.items()):
            if names <= _folded_words(cand.name):
                best[sid] = (cand, min(100.0, score + NAMED_BONUS), by_series)
    series_only = {sid for sid, (_, _, by_series) in best.items() if by_series}
    ranked = sorted(((c, sc) for c, sc, _ in best.values()), key=lambda hit: hit[1], reverse=True)
    hits = ranked[:limit + 3]
    wanted, other = volumes_for(path), other_volume(path)  # volumes are read from the file name only
    if any(c.volume == wanted[0] and number_of_title(other, c) for c, _ in hits if other is not None):
        wanted = wanted[:1]  # `Cyborg 009 v02`: there is a `Cyborg 009` with a volume 2, so 9 is not the volume
    matches = rerank(query_from_filename(path), hits, wanted, source,
                     integral=integral_file, integral_numbered=integral_file and explicit_volume(path) is None,
                     languages=languages_named(os.path.splitext(os.path.basename(path))[0]), bare_numbers=explicit_volume(path) is None)
    matches = [replace(m, score=min(TITLE_TAIL_FLOOR, m.ceiling), parts=(*m.parts, f"the address ends with the file's whole title: at least {TITLE_TAIL_FLOOR:g}"))
               if m.score < TITLE_TAIL_FLOOR and m.candidate.source_id not in series_only and title_tail(path, m.candidate) else m for m in matches]
    matches = [replace(m, score=min(m.score, SERIES_QUERY_CAP), ceiling=min(m.ceiling, SERIES_QUERY_CAP),
                       parts=(*m.parts, f"found by series and volume only: at most {SERIES_QUERY_CAP:g}") if m.score > SERIES_QUERY_CAP else m.parts)
               if m.candidate.source_id in series_only else m for m in matches]
    matches = sorted(matches, key=lambda m: m.score, reverse=True)
    facts_of = getattr(source, "facts_of", None)
    if facts_of is not None:
        matches = adjust_by_facts(matches, path, embedded, facts_of, source)
    # The source's word score may ignore small numbers. Keep the numbered title ahead of a tie,
    # only when the file says which volume it is and the candidate starts with that exact title.
    stem = _plain_name(path)
    marker = preferred_volume_marker(stem)
    if marker is not None:
        prefix = _tokens(re.sub(r"^\s*(?:l['’ ]|(?:les?|la|the)\s)", "", stem[:marker.start()], flags=re.I))  # (the album list leaves the article out)
        if any(word.isdigit() and len(word) <= 3 for word in prefix):
            said = explicit_volume(path)
            matches.sort(key=lambda m: (m.score, m.candidate.volume == said and _tokens(m.candidate.name)[:len(prefix)] == prefix), reverse=True)
    before_model = {m.candidate.source_id: m.score for m in matches}
    word_order = sorted(matches, key=lambda m: m.score, reverse=True)
    matches = adjust_by_text_model(matches, path, source)
    matches = ranker.reorder(matches, word_order, path, source)  # (another candidate may come first, and be asked about; never a higher score)
    matches = _doubts(source, path, matches, embedded, named, margins=before_model)
    if named is not None:  # the file itself names its album: that is the first choice, whatever the file name says
        matches = [Match(named, 100.0, 100.0)] + [m for m in matches if m.candidate.source_id != named.source_id]
    return matches[:limit]


def _doubts(source, path: str, matches: list[Match], embedded: Optional[dict], named, margins: Optional[dict] = None) -> list[Match]:
    """Give the first choice a reason to be asked about when one exists, whatever its score:

    * **a close second**: another album is within ``min_margin`` points (measured on a real library: with a margin of
      10, the wrong matches among those scoring 90 or more went from 11 in 2,876 to 2, and the 257 files asked about
      instead were right 248 times);
    * **a strong contradiction**: the file's own tags name another series, or it is a supplement or an integral for a
      numbered tome (see :mod:`bdnex.importer.confirm`).

    A file that names its album by its address (``named``) is not doubted.

    ``margins``: the scores before the language model took points off (``adjust_by_text_model``); the gap to the second choice is measured on those,
    so that taking points off the runner-up never clears a doubt (and a first choice the model put in front of the one the words preferred is doubted).
    """
    if not matches or (named is not None and matches[0].candidate.source_id == named.source_id):
        return matches
    first, reason = matches[0], ""
    margin = getattr(source, "min_margin", MIN_MARGIN)
    second = next((m for m in matches[1:] if m.candidate.source_id != first.candidate.source_id), None)
    if margin and second is not None:
        was = margins or {}
        gap = (was.get(first.candidate.source_id, first.score)
               - max((was.get(m.candidate.source_id, m.score) for m in matches[1:] if m.candidate.source_id != first.candidate.source_id), default=-1e9))
        if gap < margin:
            reason = f"another album is only {max(gap, 0):.0f} point(s) behind"
    other = other_volume(path)
    if not reason and other is not None and not number_of_title(other, first.candidate):
        reason = f"the name can mean volume {explicit_volume(path)}, or another version of volume {other}"
    if not reason:
        reason = ranker.doubt(matches, source)
    if not reason:
        from bdnex.importer import confirm

        album = confirm.album_of_candidate(source, first.candidate)
        if album is not None:
            reason = "; ".join(confirm.assess(path, album, embedded).strong)
    return [replace(first, doubt=reason)] + matches[1:] if reason else matches


def _embedded_of(source, path: str) -> Optional[dict]:
    if not getattr(source, "use_embedded", True):
        return None
    from bdnex.library.scan import read_embedded

    return read_embedded(path)


def embedded_hint(source, path: str, embedded: Optional[dict] = None):
    """What the file's own ComicInfo.xml says about its album: ``(candidate or None, extra queries)``.

    A ``Web`` field with the address of an album page (bdnex writes it) names the album exactly, **if that album is in
    the album list** (a stale or wrong address is not trusted); a ``Series`` and a
    ``Number`` give a ``series number`` query like those made from the file name. ``match.use_embedded: false``
    switches this off.
    """
    if not getattr(source, "use_embedded", True):
        return None, []
    if embedded is None:
        embedded = _embedded_of(source, path)
    if not embedded:
        return None, []
    from_url = getattr(source, "known_candidate_from_url", None) or getattr(source, "candidate_from_url", None)
    named = from_url(embedded.get("Web", "")) if from_url else None
    if named is None and embedded.get("Web"):
        logger.debug(f"{path}: its Web address {embedded['Web']!r} is not an album of the album list: not trusted")
    series, number = embedded.get("Series"), embedded.get("Number") or embedded.get("Volume")
    extra = [f"{series} {number}"] if series and number and str(number).isdigit() else []
    return named, extra


def recommend(score: float, strong: float, medium: float) -> Recommendation:
    if score >= strong:
        return Recommendation.STRONG
    if score >= medium:
        return Recommendation.MEDIUM
    return Recommendation.NONE


__all__ = ["Match", "Recommendation", "query_from_filename", "find_matches", "queries_for", "series_queries", "volumes_in", "rerank", "recommend"]
