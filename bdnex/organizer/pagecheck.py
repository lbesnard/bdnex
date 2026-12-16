"""What can be said about a page whose stored checksum is wrong while its data is complete and opens as a picture (see ``archive.read_entries_lenient``).

A wrong checksum has a few causes, and the checksum alone does not tell them apart: the checksum field itself is damaged (the page is fine), bytes were
added after the picture's end (the picture is fine), or a bit of the data flipped (the picture may show it, or not). A decoder is NOT a test for the last
one: measured on a real JPEG, 9 flipped bits out of 10 decode with no complaint at all. So a page is called intact only when it is *shown* to be, and
otherwise it is left to your eye: ``unknown`` never says "fine"."""

from __future__ import annotations

import zlib

CHECKSUM, JUNK, ERRORS, UNKNOWN = "checksum", "junk", "errors", "unknown"
CHECKSUM_BITS = 2  # a damaged checksum field differs from the page's by a bit or two; a flipped bit in the data gives 8 to 23 (16 on average)


def verdict(name: str, data: bytes, stored_crc: int) -> tuple[str, str]:
    """``(kind, what to say)`` about one kept page: ``checksum`` (only the stored checksum is damaged), ``junk`` (bytes after the end of the picture; without
    them the checksum matches), ``errors`` (the picture decoder complains), else ``unknown`` (nothing explains it: look at the page)."""
    actual = zlib.crc32(data)
    bits = bin(actual ^ stored_crc).count("1")
    if bits <= CHECKSUM_BITS:
        return CHECKSUM, f"only its stored checksum is damaged (it differs from the page's by {bits} bit{'s' if bits != 1 else ''}): the page itself is intact"
    end = data.rfind(b"\xff\xd9") + 2 if data[:2] == b"\xff\xd8" else 0
    if end > 2 and end < len(data) and zlib.crc32(data[:end]) == stored_crc:
        return JUNK, f"{len(data) - end} extra byte(s) after the end of the picture; without them the checksum matches: the picture is intact"
    said = _decoder_said(data)
    if said:
        return ERRORS, f"the picture decoder reports: {said[0]}: look at this page"
    return UNKNOWN, "wrong checksum and nothing explains it: a flipped bit in the picture can not be ruled out, look at this page"


def _decoder_said(data: bytes) -> list[str]:
    """What the JPEG/PNG library says while decoding the page (``Corrupt JPEG data: ...``); ``[]`` when it says nothing or OpenCV is not there."""
    try:
        import numpy

        from bdnex.importer import covers

        cv2, _ = covers._opencv()
        with covers.quiet_native_stderr() as said:
            cv2.imdecode(numpy.frombuffer(data, numpy.uint8), cv2.IMREAD_REDUCED_COLOR_8)  # (a small decode is enough to walk the whole data)
        return list(said)
    except Exception:
        return []
