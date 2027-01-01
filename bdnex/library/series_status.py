"""Whether a series is finished, from the site's words (``Série finie``, ``Série en cours``...): what the Library's filter and Komga read."""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Optional

from bdnex.library.query import fold

STATUSES = (("ongoing", ("en cours", "continu")), ("finished", ("termin", "fini", "complet")),
            ("abandoned", ("abandon", "interrompu", "arrete")), ("suspended", ("suspendu", "pause", "hiatus")))  # (in this order: the first that is found)


@lru_cache(maxsize=256)
def status_of(text: Optional[str]) -> Optional[str]:
    """``ongoing``, ``finished``, ``abandoned`` or ``suspended``; ``None`` when not recognised (``One shot``, nothing)."""
    folded = fold(text or "")
    if re.search(r"\b(?:non|pas)\s+(?:termin|fini|complet)", folded):  # `Non terminée` is not "finished"
        return "ongoing"
    if "discontinu" in folded or re.search(r"\bnon\s+continu", folded):  # nor is `discontinuée` "ongoing"
        return "abandoned"
    return next((status for status, words in STATUSES if any(word in folded for word in words)), None)
