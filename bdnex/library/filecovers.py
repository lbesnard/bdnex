"""A kept small picture of each file's first page, so the web page does not open the archive again every time.

Reading a first page means opening a CBZ/CBR/PDF (a RAR or a PDF can take a second or more); a list of fifty files did that fifty times at each visit.
The pictures are kept as small JPEGs in ``<cover.dir>/files/`` (the covers folder is a volume in Docker, so they survive a new container, and it is
the one place bdnex already keeps pictures). Nothing is a source of truth: a missing picture is made again by the next request, and the name carries
the file's id, size and date, so a file that changed is not shown with its old picture. Anything that goes wrong (a read-only folder, a full disk)
only means the picture is not kept: the page still gets it from the file.
"""

from __future__ import annotations

import logging
import threading
import os
from pathlib import Path

from bdnex.formatting import trim_heap
from typing import Optional

logger = logging.getLogger(__name__)

WIDTH = 400  # pixels wide: enough for the biggest tile of the Library; a smaller one is scaled by the browser
QUALITY = 82
SHARD = 1000  # files per folder (ids 0-999, 1000-1999...): no folder with tens of thousands of entries


def folder(settings) -> Path:
    return settings.cover_path / "files"


def path_for(settings, row: dict) -> Path:
    """Where the picture of this library file is (or would be). Size and date are the library's own view of the file."""
    stamp = f"{int(row.get('size') or 0)}-{int((row.get('mtime') or 0) * 1000)}"
    return folder(settings) / str(row["id"] // SHARD) / f"{row['id']}-{stamp}.jpg"


def read(settings, row: dict) -> Optional[bytes]:
    try:
        return path_for(settings, row).read_bytes()
    except OSError:
        return None


def _make_with_opencv(image: bytes, width: int = WIDTH) -> Optional[bytes]:
    """The kept picture through OpenCV (see ``pictures.opencv_scaled``: no memory left behind, a JPEG decoded smaller); ``None`` when PyMuPDF must."""
    from bdnex import pictures

    scaled = pictures.opencv_scaled(image, width)
    if scaled is None:
        return None
    try:
        import cv2

        done, jpeg = cv2.imencode(".jpg", scaled[0], [cv2.IMWRITE_JPEG_QUALITY, QUALITY])
        return jpeg.tobytes() if done else None
    except Exception as err:
        logger.debug("no kept cover through OpenCV: %s", err)
        return None


def make(image: bytes, width: int = WIDTH) -> Optional[bytes]:
    """The kept picture (a JPEG ``width`` pixels wide, ``WIDTH`` by default) of the first page ``image`` (any picture format), or ``None`` when it cannot be read."""
    quick = _make_with_opencv(image, width)
    if quick:
        return quick
    import pymupdf

    from bdnex import pictures

    small = pictures.small_png(image, width=width)
    if not small:
        return None
    try:
        return pymupdf.Pixmap(small[0]).tobytes("jpeg", jpg_quality=QUALITY)
    except Exception as err:
        logger.debug("no kept cover: %s", err)
        return None


def keep(settings, row: dict, jpeg: bytes) -> None:
    """Write the picture (atomically: a request that reads it meanwhile never sees half of it) and forget the older ones of the same file."""
    target = path_for(settings, row)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(target.name + f".{os.getpid()}.tmp")
        temporary.write_bytes(jpeg)
        os.replace(temporary, target)
        for old in target.parent.glob(f"{row['id']}-*.jpg"):
            if old != target:
                old.unlink(missing_ok=True)
    except OSError as err:
        logger.debug("a cover could not be kept: %s", err)


OPENING_AT_ONCE = 2
_OPENING = threading.BoundedSemaphore(OPENING_AT_ONCE)


_GUARD = threading.Lock()
_BUSY: dict[str, threading.Lock] = {}  # a file whose first page is being read: a second request for it waits for the picture instead of reading it again


def get(settings, row: dict, read_first_page) -> Optional[bytes]:
    """The kept picture of the file, made (from ``read_first_page()``, the picture bytes of its first page) and kept when it is not there yet."""
    found = read(settings, row)
    if found:
        return found
    key = str(path_for(settings, row))
    with _GUARD:
        mine = _BUSY.setdefault(key, threading.Lock())
    try:
        with mine:  # (this lock first, the opening slot second: always in this order)
            found = read(settings, row)  # one made while we waited for the same file?
            if found:
                return found
            with _OPENING:  # a page of covers asks for dozens at once: opening that many archives together (a PDF can be hundreds of MB) piles up
                image = read_first_page()  # memory and makes each one wait for all the others; a few at a time finish one after the other
                made = make(image) if image else None
                del image  # (a full-size scan: not held while the next one is opened)
                if made:
                    keep(settings, row, made)
                trim_heap()  # the decoded page is freed; the allocator would keep its pages, and a page of covers made the server hundreds of MB bigger
                return made
    finally:
        with _GUARD:
            if _BUSY.get(key) is mine:
                del _BUSY[key]


def scaled(jpeg: bytes, width: int) -> bytes:
    """The kept picture at ``width`` pixels (a small tile does not need the 400 px one); the kept one itself when it cannot be scaled."""
    if width >= WIDTH - 40:  # (a few pixels' difference is not worth a decode: the browser scales it)
        return jpeg
    try:
        import cv2

        from bdnex import pictures

        small = pictures.opencv_scaled(jpeg, width)
        if small is not None:
            done, out = cv2.imencode(".jpg", small[0], [cv2.IMWRITE_JPEG_QUALITY, QUALITY])
            if done:
                return out.tobytes()
    except Exception as err:
        logger.debug("a kept cover could not be scaled through OpenCV: %s", err)
    import pymupdf

    try:
        pixmap = pymupdf.Pixmap(jpeg)
        return pymupdf.Pixmap(pixmap, width, max(1, round(pixmap.height * width / pixmap.width))).tobytes("jpeg", jpg_quality=QUALITY)
    except Exception as err:
        logger.debug("a kept cover could not be scaled: %s", err)
        return jpeg
