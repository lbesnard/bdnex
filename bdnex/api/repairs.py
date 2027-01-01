"""What a new bdnex has to put right once in a library an older one filled, as a task: seen in the menu and on the Tasks page, and the others wait for it."""

from __future__ import annotations

import logging

from bdnex.library import Library

logger = logging.getLogger(__name__)


def queue_repairs(settings, jobs) -> bool:
    """Called when the server starts (never by a test client). True when a repair was queued."""
    try:
        if not settings.library_path.exists():
            return False
        with Library.for_settings(settings, readonly=True) as lib:
            if not lib.summaries_to_repair():
                return False
        jobs.start("series-summaries", {"preview": False}, allow_changes=True, queue=True)
        return True
    except Exception as err:  # whatever it is: the page opens, and the next start tries again
        logger.warning("the series summaries were not repaired: %s", err)
        return False
