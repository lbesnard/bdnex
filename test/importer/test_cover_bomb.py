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
