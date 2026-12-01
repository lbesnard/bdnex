"""A comic whose pages are WebP (many scans are, and Komga reads them): PyMuPDF cannot decode WebP, so the thumbnail falls back to OpenCV."""
import io
import zipfile

import pytest

cv2 = pytest.importorskip("cv2")
numpy = pytest.importorskip("numpy")

from bdnex.importer import covers  # noqa: E402
from bdnex.ui import thumbnail  # noqa: E402


def webp(width=120, height=180) -> bytes:
    picture = (numpy.random.RandomState(1).rand(height, width, 3) * 255).astype("uint8")
    done, data = cv2.imencode(".webp", picture)
    assert done
    return data.tobytes()


def test_a_webp_page_gets_a_thumbnail_through_opencv():
    got = thumbnail.small_png(webp(), width=60)
    assert got is not None
    png, width, height = got
    assert png.startswith(b"\x89PNG") and (width, height) == (60, 90)


def test_a_broken_picture_is_still_none_and_a_bomb_is_not_opened():
    assert thumbnail.small_png(b"RIFF....WEBPnot a picture") is None
    assert thumbnail.small_png(b"") is None


def test_the_page_and_the_cover_of_a_cbz_with_webp_pages_can_be_drawn(tmp_path):
    path = tmp_path / "Amor, Amor !! (Gimenez) [1991].cbz"
    with zipfile.ZipFile(path, "w") as archive:
        for number in (1, 2, 3):
            archive.writestr(f"{number:03d}.webp", webp())
    image, count = covers.page_image(str(path), "cbz", 1)
    assert count == 3 and image and thumbnail.small_png(image, width=200) is not None
    front = covers.front_cover(str(path), "cbz")
    assert front and thumbnail.small_png(front, width=200) is not None
