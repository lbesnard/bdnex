"""A picture whose header claims more pixels than any cover has is refused before anything opens it (a decompression bomb)."""
import struct
import zlib

import pytest

from bdnex.importer import covers


def png_header(width, height):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) + chunk(b"IEND", b"")


def test_a_picture_whose_header_promises_gigabytes_is_refused_before_it_is_opened():
    assert covers.image_size(png_header(600, 900)) == (600, 900)
    with pytest.raises(covers.CoverError, match="not opened"):
        covers.refuse_bomb(png_header(30000, 30000))
    with pytest.raises(covers.CoverError, match="not opened"):
        covers.check_cover_image(png_header(30000, 30000))
    covers.refuse_bomb(png_header(600, 900))  # a normal cover passes


def test_no_page_comes_out_of_a_pdf_that_cannot_be_opened(tmp_path):
    bad = tmp_path / "broken.pdf"
    bad.write_bytes(b"%PDF-1.4 this is not a pdf")
    assert covers.page_image(str(bad), "pdf") == (None, 0)


def big_jpeg(width, height):
    """A real JPEG that is ``width`` x ``height`` (a flat grey one: it is a few KB, and decodes only at the size asked for)."""
    import cv2
    import numpy

    ok, data = cv2.imencode(".jpg", numpy.full((height, width, 3), 128, numpy.uint8))
    assert ok
    return data.tobytes()


def test_a_huge_scan_is_let_through_when_it_is_decoded_smaller_but_a_bomb_still_is_not():
    scan = big_jpeg(12000, 15935)  # a real page of a real file: 191 million pixels
    assert covers.image_size(scan) == (12000, 15935)
    with pytest.raises(covers.CoverError, match="not opened"):
        covers.refuse_bomb(scan)  # (held at full size: refused, as before)
    covers.refuse_bomb(scan, 8)  # held at 1/8 of each side: 3 million pixels
    with pytest.raises(covers.CoverError, match="not opened"):
        covers.refuse_bomb(png_header(30000, 30000), 8)  # a PNG has no such reduction (the caller passes 1), and it is far too big anyway
    with pytest.raises(covers.CoverError, match="not opened"):
        covers.refuse_bomb(big_jpeg(30000, 30000), 8)  # 900 million: past what is ever read, even reduced


def test_the_thumbnail_of_a_huge_scan_is_made_and_a_normal_page_is_unchanged():
    from bdnex import pictures

    for width, height in ((12000, 15935), (1200, 1600)):
        made = pictures.small_png(big_jpeg(width, height), width=900)  # (what the card, the viewer and the cover comparison ask for)
        assert made is not None and made[1] == 900 and made[2] == round(height * 900 / width), (width, height)
