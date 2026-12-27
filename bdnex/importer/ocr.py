"""Reading the words printed on a first page, on this computer: the Tesseract engine that comes inside PyMuPDF, with its French language file.

The language file (1 MB, Apache licence) is not part of bdnex: it is downloaded once from the project that makes it, checked, and kept beside the library. Reading is a
help: whatever fails gives no words, never an error. It reads printed titles, and often misses drawn or slanted ones."""

from __future__ import annotations

import hashlib
import logging
import re
from pathlib import Path
from typing import Optional

import requests

from bdnex import net

logger = logging.getLogger(__name__)

URL = "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/4.1.0/fra.traineddata"
SHA256 = "ced037562e8c80c13122dece28dd477d399af80911a28791a66a63ac1e3445ca"
WIDTH = 1600  # pixels: small print is lost under that
WORDS = 40  # at most, of a page


def language_folder(settings, download: bool = True) -> Optional[str]:
    """The folder of the language file, downloaded when it is not there; ``None`` when it cannot be had."""
    kept = Path(settings.library_path).parent / "ocr" / "fra.traineddata"
    try:
        if kept.exists() and hashlib.sha256(kept.read_bytes()).hexdigest() == SHA256:
            return str(kept.parent)
        if not download:
            return None
        data = net.download(URL, max_bytes=20 * 1024 * 1024)
        if hashlib.sha256(data).hexdigest() != SHA256:
            raise OSError("it is not the expected file")
        kept.parent.mkdir(parents=True, exist_ok=True)
        kept.write_bytes(data)
        return str(kept.parent)
    except (OSError, requests.RequestException) as err:
        logger.warning(f"The language file that reads titles could not be had ({err}): titles are not read on the pages.")
        return None


def clean(texts: list[str]) -> str:
    """The words worth searching among what was read (several readings of one page), each once: a drawing is read as loose letters and signs."""
    out: dict[str, str] = {}
    for text in texts:
        for word in re.findall(r"[^\W_]+(?:['’-][^\W_]+)*", text):
            if word.isdigit() and len(word) <= 3 or sum(letter.isalpha() for letter in word) >= max(2, len(word) - 1):
                out.setdefault(word.casefold(), word)
    return " ".join(list(out.values())[:WORDS])


def read(page: bytes, folder: str) -> str:
    """The words of the picture ``page``: read as it is, then in black and white, which finds light letters on a dark drawing."""
    from bdnex import pictures
    from bdnex.importer import covers

    try:
        import pymupdf

        cv2, _ = covers._opencv()
        scaled = pictures.opencv_scaled(page, WIDTH)
        if scaled is None:
            return ""
        grey = cv2.cvtColor(scaled[0], cv2.COLOR_BGR2GRAY)
        texts = []
        for picture in (grey, cv2.threshold(grey, 0, 255, cv2.THRESH_OTSU)[1]):
            pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.Pixmap(cv2.imencode(".png", picture)[1].tobytes()))  # (a grey picture is read as nothing)
            pixmap.set_dpi(200, 200)
            with pymupdf.open("pdf", pixmap.pdfocr_tobytes(language="fra", tessdata=folder)) as document:
                texts.append(document[0].get_text())
        return clean(texts)
    except Exception as err:  # (no OpenCV, a picture it cannot read, an engine that is not there)
        logger.debug(f"nothing read on the page ({err})")
        return ""
