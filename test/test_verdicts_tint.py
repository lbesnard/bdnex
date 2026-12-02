"""The lines `bdnex review --auto` prints for each file: the colour is only a help, the words are the same without it."""

import re

import pytest

from bdnex.ui import verdicts

LINES = [
    "[3/40] Nains T02.cbz\n    now: Bran de Pierre (cover 92%)",
    "    * cover  85%  Redwin de la Forge  (score 80; saved cover)",
    "      cover  41%  Autre album  (score 70)",
    "    -> better: Redwin de la Forge",
    "    -> no clear better candidate",
    "    candidates not compared",
    "    no other candidate",
    "    -> nothing to change",
    "    cover   ?  Autre  (page not read)",
    "    a plain line with a [year] and (a group)",
]


def plain(text):
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


@pytest.mark.parametrize("line", LINES)
def test_colour_never_changes_the_words(line):
    assert verdicts.tint(line, False) == line  # a pipe: the text itself
    assert plain(verdicts.tint(line, True)) == line  # a terminal: the same words, with colour added


def opening(text):
    return re.match(r"\s*(\x1b\[[0-9;]*m)", text).group(1)


def test_a_better_album_is_good_a_doubt_is_a_warning_and_nothing_to_change_is_a_note():
    colours = {name: opening(verdicts.tint(LINES[i], True)) for name, i in (("good", 3), ("warn", 4), ("note", 7))}
    assert len(set(colours.values())) == 3
    assert opening(verdicts.tint(LINES[5], True)) == colours["warn"] and opening(verdicts.tint(LINES[8], True)) == colours["warn"]  # not compared, unknown


def test_the_percentage_of_a_candidate_takes_the_colour_of_its_score():
    high, low = verdicts.tint("    * cover  95%  X  (score 80)", True), verdicts.tint("    * cover  20%  X  (score 80)", True)
    assert re.search(r"\x1b\[[0-9;]*m95%", high) and re.search(r"\x1b\[[0-9;]*m20%", low)
    assert re.search(r"\x1b\[[0-9;]*m95%", high).group(0)[:-3] != re.search(r"\x1b\[[0-9;]*m20%", low).group(0)[:-3]
