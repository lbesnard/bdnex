"""Thumbnails are scaled through OpenCV: PyMuPDF's own scaling never gave back the memory of the picture it made (0.7 MB for a 400 px cover), and a
web page of covers made the server grow by hundreds of MB that it kept for good."""

import gc
import sys

import pymupdf
import pytest

from bdnex.formatting import trim_heap
from bdnex.library import filecovers
from bdnex import pictures

pytest.importorskip("cv2")


def picture(width, height, kind="jpeg", colorspace=pymupdf.csRGB):
    pixmap = pymupdf.Pixmap(colorspace, pymupdf.IRect(0, 0, width, height), False)
    pixmap.set_rect(pixmap.irect, (200, 120, 60) if colorspace.n == 3 else (10, 20, 30, 40)[:colorspace.n])
    pixmap.set_rect(pymupdf.IRect(width // 4, height // 4, width // 2, height // 2), (10, 200, 90) if colorspace.n == 3 else (200,) * colorspace.n)
    return pixmap.tobytes(kind)


def anon_mb():
    gc.collect()
    trim_heap(force=True)
    with open("/proc/self/status") as status:
        return next(int(line.split()[1]) for line in status if line.startswith("RssAnon")) // 1024


def test_a_thumbnail_has_the_asked_width_and_the_shape_of_the_page():
    for kind in ("jpeg", "png"):
        png, width, height = pictures.small_png(picture(1000, 1500, kind), 200)
        pixmap = pymupdf.Pixmap(png)
        assert (pixmap.width, pixmap.height) == (width, height) == (200, 300)


def test_a_cmyk_jpeg_is_left_to_pymupdf_which_knows_its_colours():
    cmyk = picture(300, 400, "jpeg", pymupdf.csCMYK)
    assert pictures.jpeg_components(cmyk) == 4 and pictures.opencv_scaled(cmyk, 100) is None
    assert pictures.jpeg_components(picture(300, 400)) == 3 and pictures.jpeg_components(b"not a jpeg") is None
    assert pictures.small_png(cmyk, 100) is not None  # (PyMuPDF did it)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")
def test_many_thumbnails_leave_the_memory_as_it_was():
    page = picture(1500, 2200)
    pictures.small_png(page, 360)  # (imports and caches are warm)
    kept = filecovers.make(page)
    before = anon_mb()
    for _ in range(120):
        pictures.small_png(page, 360)
        filecovers.scaled(kept, 200)
    grown = anon_mb() - before
    assert grown < 30, f"the memory grew by {grown} MB over 120 thumbnails"  # (the leak was 0.7 MB each: about 90 MB)


def test_a_trim_asked_too_soon_is_made_once_when_the_second_is_over(monkeypatch):
    """The last of a burst of requests is never left out: one timer settles it, and a second early request does not start another."""
    from bdnex import formatting

    made, timers = [], []

    class Timer:
        def __init__(self, seconds, function):
            self.seconds, self.function, self.daemon, self.name = seconds, function, False, ""
            timers.append(self)

        def start(self):
            pass

    monkeypatch.setattr(formatting, "_malloc_trim", lambda: made.append(1) or True)
    monkeypatch.setattr("threading.Timer", Timer)
    monkeypatch.setattr(formatting, "_LATER", None)
    formatting.trim_heap(force=True)
    assert formatting.trim_heap() is False and formatting.trim_heap() is False
    assert len(timers) == 1 and timers[0].daemon and made == [1]
    timers[0].function()  # (the second is over)
    assert made == [1, 1] and formatting._LATER is None
