"""Making a picture smaller (a cover, a first page), with OpenCV when it is installed and PyMuPDF otherwise."""

from __future__ import annotations

import logging
from typing import Optional

logger = logging.getLogger(__name__)


PICTURE_WIDTH = 360  # pixels of the picture that is sent; the terminal scales it into its cells


def jpeg_components(image: bytes) -> Optional[int]:
    """How many colour channels a JPEG has (1 grey, 3 colour, 4 CMYK), read from its header; ``None`` when it is not one or cannot be told."""
    if image[:2] != b"\xff\xd8":
        return None
    at = 2
    while at + 9 < len(image):
        if image[at] != 0xFF:
            return None
        marker = image[at + 1]
        if marker in (0xC0, 0xC1, 0xC2):  # a start of frame: precision, height, width, then the number of components
            return image[at + 9]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            at += 2
            continue
        at += 2 + int.from_bytes(image[at + 2:at + 4], "big")
    return None


def opencv_scaled(image: bytes, width: int):
    """``(the picture as a BGR array ``width`` pixels wide, height)`` through OpenCV, or ``None`` (no OpenCV, a bomb, a picture it cannot read).

    PyMuPDF's own scaling (``Pixmap(pixmap, width, height)``) never gives back the memory of the picture it makes (about 0.7 MB for a cover of 400 pixels,
    for every cover and every page that was ever shown: a server asked for a few hundred pictures grew by hundreds of MB), so a picture is scaled here.
    A JPEG is decoded at a half, a quarter or an eighth of its size when that still leaves it wider than ``width``: a scan of 2600 x 3900 is never held
    at full size, and it takes half the time. The orientation in the file's tags is ignored, as PyMuPDF does."""
    try:
        from bdnex.importer import covers

        cv2, numpy = covers._opencv()
        flag, taken = cv2.IMREAD_COLOR, 1
        size = covers.image_size(image)
        if size and jpeg_components(image) in (1, 3):
            for divisor, reduced in ((8, cv2.IMREAD_REDUCED_COLOR_8), (4, cv2.IMREAD_REDUCED_COLOR_4), (2, cv2.IMREAD_REDUCED_COLOR_2)):
                if size[0] // divisor >= width:
                    flag, taken = reduced, divisor
                    break
        elif jpeg_components(image) == 4:
            return None  # CMYK: PyMuPDF knows its colours
        covers.refuse_bomb(image, taken)  # (what is held is the reduced picture: a scan of 12000 x 15935 read at 1/8 is 1500 pixels wide)
        picture = cv2.imdecode(numpy.frombuffer(image, numpy.uint8), flag | cv2.IMREAD_IGNORE_ORIENTATION)
        if picture is None or picture.shape[1] < 1:
            return None
        height = max(1, round(picture.shape[0] * width / picture.shape[1]))
        return cv2.resize(picture, (width, height), interpolation=cv2.INTER_AREA if picture.shape[1] >= width else cv2.INTER_CUBIC), height
    except Exception as err:  # (no OpenCV, a bomb, a broken picture)
        logger.debug(f"no thumbnail through OpenCV: {err}")
        return None


def small_png(image: bytes, width: int = PICTURE_WIDTH) -> Optional[tuple[bytes, int, int]]:
    """``(png, width, height)`` of the image scaled to ``width`` pixels; ``None`` if it can not be read."""
    quick = _opencv_png(image, width)
    if quick:
        return quick
    import pymupdf

    from bdnex.importer import covers

    try:
        covers.refuse_bomb(image)  # a header that promises gigabytes is not decoded
        pixmap = pymupdf.Pixmap(image)
        if pixmap.alpha:
            pixmap = pymupdf.Pixmap(pixmap, 0)
        if pixmap.colorspace is None or pixmap.colorspace.n != 3:
            pixmap = pymupdf.Pixmap(pymupdf.csRGB, pixmap)
        height = max(1, round(pixmap.height * width / pixmap.width))
        scaled = pymupdf.Pixmap(pixmap, width, height)
        return scaled.tobytes("png"), width, height
    except Exception as err:
        logger.debug(f"no thumbnail: {err}")
        return None


def _opencv_png(image: bytes, width: int) -> Optional[tuple[bytes, int, int]]:
    """The picture scaled and written as a PNG through OpenCV (see :func:`opencv_scaled`); ``None`` when that cannot be done and PyMuPDF must."""
    scaled = opencv_scaled(image, width)
    if scaled is None:
        return None
    try:
        from bdnex.importer import covers

        cv2, _ = covers._opencv()
        done, png = cv2.imencode(".png", scaled[0])
        return (png.tobytes(), width, scaled[1]) if done else None
    except Exception as err:
        logger.debug(f"no thumbnail through OpenCV either: {err}")
        return None


READER_TYPES = ((b"\xff\xd8", "image/jpeg"), (b"\x89PNG", "image/png"), (b"GIF8", "image/gif"))  # what a reading app is promised (OPDS page streaming)


def for_reading(image: bytes, width: int) -> Optional[tuple[bytes, str]]:
    """``(picture, its type)`` of a comic's page for a reading app, at most ``width`` pixels wide: the page as it is in the file when it fits and is a
    JPEG, PNG or GIF (nothing is lost, nothing is decoded), else a JPEG made from it. ``None`` when it cannot be read."""
    from bdnex.importer import covers

    kind = next((name for start, name in READER_TYPES if image.startswith(start)), None)
    size = covers.image_size(image)
    if kind and size and size[0] <= width:
        return image, kind
    wanted = min(width, size[0]) if size else width
    scaled = opencv_scaled(image, wanted)
    if scaled is not None:
        try:
            cv2, _ = covers._opencv()
            done, jpeg = cv2.imencode(".jpg", scaled[0], [cv2.IMWRITE_JPEG_QUALITY, 88])
            if done:
                return jpeg.tobytes(), "image/jpeg"
        except Exception as err:
            logger.debug(f"no page through OpenCV: {err}")
    small = small_png(image, width=wanted)
    return (small[0], "image/png") if small else None


def pair(left: bytes, right: bytes, height: int = 360, gap: int = 16) -> Optional[bytes]:
    """Two images side by side in one PNG (same height), or ``None`` when one can not be read."""
    import pymupdf

    try:
        widths = []
        for data in (left, right):
            pixmap = pymupdf.Pixmap(data)
            widths.append(max(1, round(pixmap.width * height / pixmap.height)))
        total = widths[0] + gap + widths[1]
        doc = pymupdf.open()
        page = doc.new_page(width=total, height=height)
        page.draw_rect(page.rect, color=None, fill=(0.16, 0.16, 0.16))
        page.insert_image(pymupdf.Rect(0, 0, widths[0], height), stream=left)
        page.insert_image(pymupdf.Rect(widths[0] + gap, 0, total, height), stream=right)
        return page.get_pixmap(dpi=72).tobytes("png")
    except Exception as err:
        logger.debug(f"no side-by-side picture: {err}")
        return None
