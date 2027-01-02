"""The words of the album list and the albums that have each: a typed search looks its words up instead of reading 372,000 names.

:meth:`WordIndex.search` looks for the names that have every word typed (a word also finds the longer words that contain it). When no
name has them all, it forgives: a typo, an article the list leaves out (``Les Sisters`` is listed as ``Sisters``), a word that no name has, and
one word more in a long text. What it cannot find (words glued together, as ``batmandarkvic``) is for ``album_search`` to look for in its own way.
"""

from __future__ import annotations

import bisect
import heapq
import math
import re
from array import array
from collections import defaultdict
from typing import Optional

from bdnex.importer.matching import _drop_groups, preferred_volume_marker
from bdnex.library.query import fold

WORD = re.compile(r"[^\W_]+")
SMALL_WORDS = frozenset("a an and au aux d de des du en et l la le les of the un une".split())  # an album may be listed without them
INSIDE, STARTS, ONE_TYPO, TWO_TYPOS = 0.7, 0.9, 0.8, 0.65  # what a word of the list is worth when it is not the word typed itself
TOO_MANY = 4000  # one word that so many names have: nothing to rank by, the names that start with it and the shorter ones are listed
NARROW = 3000  # names: a pool this small is ranked at once, a bigger one is first cut down by the next word
LONG_POSTINGS = 100_000  # a word in more names than this is not worth cutting a pool with
MIN_COVERAGE = 0.45  # a name that has less than this of what was typed (rare words count more) is not listed
TYPOS_KEPT = 1000  # words whose look-alikes are remembered


def _plain_number(word: str) -> str:
    return str(int(word)) if len(word) <= 3 and word.isascii() and word.isdigit() else word  # 05 -> 5; a longer one is a year


def words_of(folded: str) -> list[str]:
    return [_plain_number(word) for word in WORD.findall(folded)]


def read_text(text: str) -> tuple[list[str], Optional[int], Optional[str]]:
    """What was typed (often a whole file name) as ``(words, volume, spelling)``: groups (``(Author) [2015]``) dropped, ``T05`` / ``Tome 5`` read
    as 5. ``Tome`` and ``T`` win over ``Vol`` and then ``v``, which can be part of the series' name (``Thor Vol2 - T05``). ``spelling``: the marker as it was typed
    when it is one word (``vol2``), since a name may have that very word."""
    query = re.sub(r"_+", " ", fold(_drop_groups(text)))
    said = preferred_volume_marker(query)
    volume, spelling = None, None
    opening = re.match(r"\s*v\d+ +0*(\d{1,3})\b", query)
    if opening and said and not query[:said.start()].strip():  # `V2 5`: volume 5 of the series `V2`
        volume = int(opening.group(1))
    elif said:
        volume = int(said.group(1) or said.group(2) or said.group(3))
        spelling = said.group(0) if " " not in said.group(0) else None
        query = f"{query[:said.start()]} {volume} {query[said.end():]}"
    words = words_of(query)
    if volume is None and len(words) > 1:  # no marker: the last small number (`Yoko Tsuno 2`)
        volume = next((int(w) for w in reversed(words) if len(w) <= 3 and w.isascii() and w.isdigit()), None)
    return list(dict.fromkeys(words)), volume, spelling


class WordIndex:
    """Built once from the folded names, then only read."""

    def __init__(self, folded: list[str]):
        self.names: list[str] = []
        postings: dict[str, array] = defaultdict(lambda: array("I"))
        for number, name in enumerate(folded):
            words = words_of(name)
            plain = " ".join(words)
            self.names.append(name if plain == name else plain)  # (the same string when nothing changed: no second copy in memory)
            for word in set(words):
                postings[word].append(number)
        self.postings = dict(postings)
        self.vocabulary = sorted(self.postings)
        self._joined = "\n".join(self.vocabulary) + "\n"  # `str.find` over all the words at once
        self._starts, place = [], 0
        for word in self.vocabulary:
            self._starts.append(place)
            place += len(word) + 1
        self._typos: dict[str, dict[str, float]] = {}

    def _size(self, group: dict[str, float]) -> int:
        return sum(len(self.postings[word]) for word in group)

    def _names_with(self, group: dict[str, float]) -> set[int]:
        return set().union(*(self.postings[word] for word in group))

    def like(self, word: str, last: bool = True) -> dict[str, float]:
        """The words of the list that ``word`` stands for, and what each is worth (1: the word itself). A number is only itself (``1`` is not
        ``1978``); one or two letters are the start of a word when they may be still being typed (``last``), else the word they are (``l'``, ``de``)."""
        found = {word: 1.0} if word in self.postings else {}
        if word.isdigit() or (len(word) < 3 and not last):
            return found
        if len(word) < 3:
            for number in range(bisect.bisect_left(self.vocabulary, word), len(self.vocabulary)):
                if not self.vocabulary[number].startswith(word):
                    break
                found.setdefault(self.vocabulary[number], STARTS)
            return found
        position = self._joined.find(word)
        while position != -1:
            number = bisect.bisect_right(self._starts, position) - 1
            found.setdefault(self.vocabulary[number], STARTS if position == self._starts[number] else INSIDE)
            position = self._joined.find(word, self._starts[number] + len(self.vocabulary[number]))
        return found

    def typos_of(self, word: str) -> dict[str, float]:
        """The words of the list one letter away from ``word`` (two for a long word): a letter missing, added, changed, or two swapped."""
        from rapidfuzz import process
        from rapidfuzz.distance import OSA

        if len(word) < 4 or word.isdigit():
            return {}
        if word not in self._typos:
            if len(self._typos) >= TYPOS_KEPT:
                self._typos.clear()
            near = process.extract(word, self.vocabulary, scorer=OSA.distance, score_cutoff=1 if len(word) < 8 else 2, limit=30)
            found = {other: ONE_TYPO if distance == 1 else TWO_TYPOS for other, distance, _ in near if distance}
            self._typos[word] = found
            return found
        return self._typos[word]

    def search(self, text: str, volumes: list, limit: int) -> tuple[list[tuple[int, float]], int]:
        """``([(number of the name, score 0-100)], how many names were found)``, best first. ``volumes``: the volume of each name (or ``None``)."""
        words, volume, spelling = read_text(text)
        words = [part for word in words for part in self._split_volume(word)]
        if volume is None and len(words) > 1 and words[-1].isdigit() and len(words[-1]) <= 3:
            volume = int(words[-1])
        words = list(dict.fromkeys(words))
        if not words:
            return [], 0
        number = str(volume) if volume is not None else None
        groups = [self.like(word, last=place == len(words) - 1) for place, word in enumerate(words)]
        if spelling and spelling in self.postings and number in words:
            groups[words.index(number)][spelling] = 1.0
        found = self._rank(words, groups, [True] * len(words), 0, volume, volumes, limit)
        if found[0]:
            return found
        groups = [{**self.typos_of(word), **group} for word, group in zip(words, groups)]
        needed = [bool(group) and word not in SMALL_WORDS and word != number for word, group in zip(words, groups)]
        return self._rank(words, groups, needed, 1 if sum(needed) >= 3 else 0, volume, volumes, limit)

    def _split_volume(self, word: str) -> list[str]:
        """``melusine23`` -> ``melusine``, ``23``, when the list has no such word but has the first part."""
        found = re.match(r"^([a-z]{3,}?)0*(\d{1,3})$", word)
        if found and word not in self.postings and found.group(1) in self.postings:
            return [found.group(1), _plain_number(found.group(2))]
        return [word]

    def _rank(self, words: list[str], groups: list[dict[str, float]], needed: list[bool], missing: int, volume: Optional[int], volumes: list,
              limit: int) -> tuple[list[tuple[int, float]], int]:
        """The names that have the ``needed`` words (all but ``missing`` of them), scored on all the words."""
        sizes = [self._size(group) for group in groups]
        rarest = sorted((place for place in range(len(words)) if needed[place]), key=lambda place: sizes[place])
        if not rarest or sizes[rarest[0]] == 0:
            return [], 0
        if len(words) == 1 and sizes[0] > TOO_MANY:
            pool = self._names_with(groups[0])
            best = heapq.nsmallest(limit, pool, key=lambda n: (not self.names[n].startswith(words[0]), len(self.names[n]), n))
            return [(n, 0.0) for n in best], len(pool)
        # a name that lacks at most `missing` words has one of the `missing + 1` rarest
        pool = set().union(*(self._names_with(groups[place]) for place in rarest[: missing + 1]))
        if not missing:
            for place in rarest[1:]:
                if len(pool) <= NARROW or sizes[place] > LONG_POSTINGS:
                    break
                pool &= self._names_with(groups[place])
        weights = [math.log(1 + len(self.names) / (1 + size)) for size in sizes]  # a rare word says more
        total = sum(weights)
        typed = " ".join(words)
        first = next(place for place in range(len(words)) if needed[place])
        found = []
        for n in pool:
            name = self.names[n]
            parts = name.split()
            have = set(parts)
            covered, lacks = 0.0, 0
            for place, group in enumerate(groups):
                worth = 1.0 if words[place] in have else max((group[word] for word in have if word in group), default=0.0)
                covered += weights[place] * worth
                if not worth and needed[place]:
                    lacks += 1
                    if lacks > missing:
                        break
            if lacks > missing or covered < MIN_COVERAGE * total:
                continue
            score = 84 * covered / total
            if volume is not None and volumes[n] is not None:
                score += 8 if volumes[n] == volume else -12
            if f" {typed} " in f" {name} ".replace(" tome ", " "):  # the very words, side by side
                score += 4
            if parts[0] in groups[first]:
                score += 2
            score += 2 * min(1.0, len(words) / len(parts))
            found.append((-max(0.0, min(100.0, score)), len(parts), volumes[n] or 0, n))
        return [(n, -score) for score, _, _, n in heapq.nsmallest(limit, found)], len(found)
