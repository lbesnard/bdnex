"""Kept small pictures of the covers of albums (the ones downloaded from the site), so a grid of fifty does not send fifty full-size images.

The web page asks ``/api/albums/<id>/cover?width=200`` (a tile of a list) or ``?width=400`` (the album's window); the picture is made once and kept in
``<cover.dir>/thumbs/<where the cover is>_<width>.jpg``. A separate folder, so nothing that looks for ``cover.*`` beside a cover ever meets them.
Nothing here is a source of truth: a missing picture is made again by the next request, a cover that was downloaded again (newer than its small
picture) makes a new one, and anything that goes wrong (a read-only folder, a picture that cannot be read) only means the page gets the cover itself.
The small pictures of the *files* (their first page) are ``filecovers``.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Optional

from bdnex.library import filecovers

logger = logging.getLogger(__name__)

SIZES = (200, 400)  # a list's tile, the album's window


def size_for(width: Optional[int]) -> Optional[int]:
    """The kept size that serves a ``width`` request: the smallest one that is not smaller than it (and not far bigger); ``None``: the cover itself."""
    if width is None:
        return None
    for size in SIZES:
        if width <= size + 40:
            return size
    return None


def path_for(settings, cover: Path, size: int) -> Path:
    relative = Path(cover).resolve().relative_to(Path(settings.cover_path).resolve())
    return Path(settings.cover_path) / "thumbs" / relative.with_name(f"{relative.stem}_{size}.jpg")


def get(settings, cover: Path, width: Optional[int]) -> Path:
    """The file to send for this cover at ``width``: its kept small picture (made now when it is not there or is older than the cover), or the cover."""
    size = size_for(width)
    if size is None:
        return cover
    try:
        target = path_for(settings, cover, size)
        if target.is_file() and target.stat().st_mtime >= cover.stat().st_mtime:
            return target
        image = cover.read_bytes()
        from bdnex.importer import covers

        wide = covers.image_size(image)
        if wide is not None and wide[0] <= size:  # (already small: a bigger picture would only weigh more)
            return cover
        made = filecovers.make(image, size)
        del image
        if not made:
            return cover
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(target.name + f".{os.getpid()}.part")  # (a suffix health knows: a half file is never a picture)
        temporary.write_bytes(made)
        os.replace(temporary, target)
        return target
    except (OSError, ValueError) as err:
        logger.debug("no small cover kept: %s", err)
        return cover
