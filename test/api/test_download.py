"""Download a file as it is: the route, and the icon on the Library card and in the album popup."""

import pytest

pytest.importorskip("fastapi")

from api.page import demo, show  # noqa: E402,F401
from api.test_web_features import env  # noqa: E402,F401
from api.test_web_more import HEADERS, client  # noqa: E402
from bdnex.library import Library  # noqa: E402
from browser import browse  # noqa: E402,F401


def test_the_download_is_the_very_file_with_its_name(env):
    settings, book, album = env
    web = client(settings)
    with Library.for_settings(settings, readonly=True) as lib:
        fid = lib.get_file(book)["id"]
    got = web.get(f"/api/files/{fid}/download", headers=HEADERS)
    assert got.status_code == 200 and got.content == open(book, "rb").read()
    assert "attachment" in got.headers["content-disposition"] and book.rsplit("/", 1)[-1] in got.headers["content-disposition"]
    assert web.get("/api/files/99999/download", headers=HEADERS).status_code == 404


def test_a_file_that_is_not_on_the_disk_is_a_404_not_a_crash(env):
    import os

    settings, book, album = env
    web = client(settings)
    with Library.for_settings(settings, readonly=True) as lib:
        fid = lib.get_file(book)["id"]
    os.remove(book)
    assert web.get(f"/api/files/{fid}/download", headers=HEADERS).status_code == 404


def test_the_library_card_and_the_album_popup_have_a_download_icon(show):
    page = show("#/library")
    page.wait("document.querySelectorAll('.lib-table tbody tr').length > 0")
    page.run("window.__got = []; HTMLAnchorElement.prototype.click = function () { window.__got.push([this.getAttribute('href'), this.getAttribute('download')]); };")
    page.click(".lib-table tbody tr", 0)
    page.wait("document.querySelector('.lib-detail .lib-card h3 button.download')")
    page.click(".lib-card h3 button.download")
    got = page.run("return window.__got;")
    assert len(got) == 1 and got[0][0].startswith("/api/files/") and got[0][0].endswith("/download") and got[0][1]
    page.run("location.hash = '#/albums/1';")
    page.wait("document.querySelector('#dialog[open] button.download')")
    page.click("#dialog button.download")
    assert len(page.run("return window.__got;")) == 2 and page.errors == []

