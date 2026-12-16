"""A page kept with a wrong checksum is explained when it can be, and never called fine when it can not: a decoder does not see most flipped bits."""

import struct
import zipfile
import zlib

from bdnex.organizer import pagecheck
from bdnex.organizer.organizer import REPAIRED, Organizer

from .test_organizer import damaged_row, lib, settings_for  # noqa: F401


def jpeg(seed=3):
    import cv2
    import numpy

    rng = numpy.random.default_rng(seed)
    picture = cv2.GaussianBlur((rng.random((300, 200, 3)) * 255).astype(numpy.uint8), (0, 0), 2)
    ok, data = cv2.imencode(".jpg", picture, [cv2.IMWRITE_JPEG_QUALITY, 90])
    assert ok
    return data.tobytes()


def test_a_damaged_checksum_field_is_told_from_damaged_data():
    page = jpeg()
    kind, text = pagecheck.verdict("p.jpg", page, zlib.crc32(page) ^ 0x400)  # one bit of the stored checksum
    assert kind == pagecheck.CHECKSUM and "1 bit" in text and "intact" in text
    flipped = bytearray(page)
    flipped[len(page) // 2] ^= 0x10  # one bit of the data: the checksum then differs by many bits
    assert pagecheck.verdict("p.jpg", bytes(flipped), zlib.crc32(page))[0] not in (pagecheck.CHECKSUM, pagecheck.JUNK)


def test_bytes_after_the_end_of_the_picture_are_proved_harmless_by_the_checksum_matching_without_them():
    page = jpeg()
    kind, text = pagecheck.verdict("p.jpg", page + b"\x00" * 40, zlib.crc32(page))
    assert kind == pagecheck.JUNK and "40 extra byte(s)" in text and "intact" in text
    assert pagecheck.verdict("p.jpg", page + b"\x00" * 40, zlib.crc32(page) ^ 0xFFFF0000)[0] != pagecheck.JUNK  # (the checksum must match without them: else nothing is proved)


def test_a_page_nothing_explains_is_never_called_fine():
    page = jpeg()
    flipped = bytearray(page)
    flipped[len(page) // 2] ^= 0x10  # a decoder does not notice this one
    kind, text = pagecheck.verdict("p.jpg", bytes(flipped), zlib.crc32(page))
    assert kind in (pagecheck.UNKNOWN, pagecheck.ERRORS) and "look at this page" in text and "intact" not in text


def test_the_repair_says_for_each_kept_page_what_is_known_about_it(lib, make_damaged_cbz, tmp_path):
    path, originals = make_damaged_cbz()  # a flipped byte in the data of p01.jpg
    result = Organizer(lib, settings_for(tmp_path)).repair(damaged_row(lib, path))
    assert result.outcome == REPAIRED and "none left out" in result.note
    assert "p01.jpg: " in result.note and "look at this page" in result.note and "intact" not in result.note


def test_a_page_whose_only_fault_is_its_stored_checksum_is_said_to_be_intact(lib, tmp_path):
    path = str(tmp_path / "ok.cbz")
    pages = {f"p{i}.jpg": jpeg(i) for i in range(3)}  # (three different pages: the checksum to damage is the one of p1)
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in pages.items():
            zf.writestr(name, data, compress_type=zipfile.ZIP_STORED)
    good = zlib.crc32(pages["p1.jpg"])
    raw = open(path, "rb").read()
    assert raw.count(struct.pack("<I", good)) == 2  # (the local header and the central directory)
    open(path, "wb").write(raw.replace(struct.pack("<I", good), struct.pack("<I", good ^ 0x400)))
    result = Organizer(lib, settings_for(tmp_path)).repair(damaged_row(lib, path))
    assert result.outcome == REPAIRED and "p1.jpg: only its stored checksum is damaged" in result.note
