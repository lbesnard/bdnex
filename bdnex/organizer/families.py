"""Series that belong together (``conf/families.yaml``): Aldébaran, Bételgeuse and Antarès are one story in several series, and get one folder."""

from __future__ import annotations

import functools
import re
import unicodedata
from importlib import resources

import yaml


def _plain(text: str) -> str:
    """Case, accents, the shape of a quote and double spaces do not tell two names apart."""
    text = unicodedata.normalize("NFD", str(text).replace("’", "'").replace("œ", "oe").replace("Œ", "oe"))
    return re.sub(r"\s+", " ", "".join(c for c in text if not unicodedata.combining(c))).casefold().strip()


@functools.lru_cache(maxsize=1)
def known() -> dict[str, list[str]]:
    """``{folder: [series name, or its beginning with a star]}``, as the file has it."""
    return yaml.safe_load(resources.files("bdnex").joinpath("conf", "families.yaml").read_text(encoding="utf-8"))


@functools.lru_cache(maxsize=1)
def _index() -> tuple[dict[str, str], list[tuple[str, str]]]:
    names, starts = {}, []
    for family, series in known().items():
        for name in series:
            if name.endswith("*"):
                starts.append((_plain(name[:-1]), family))
            else:
                names[_plain(name)] = family
    return names, starts


def _begins(name: str, start: str) -> bool:
    """``start`` is the beginning of ``name``, in whole words (``Alix`` is not in ``Alixe``)."""
    return name.startswith(start) and not (start[-1:].isalnum() and name[len(start):len(start) + 1].isalnum())


@functools.lru_cache(maxsize=4096)
def of(series: str) -> str:
    """The family of a series, or ``""``. A series named in full wins over the beginning of a name, and the longest beginning over a shorter one."""
    name = _plain(series or "")
    names, starts = _index()
    if name in names:
        return names[name]
    return max(((start, family) for start, family in starts if _begins(name, start)), key=lambda found: len(found[0]), default=("", ""))[1]
