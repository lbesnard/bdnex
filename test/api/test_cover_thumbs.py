"""The small pictures of album covers: a grid of tiles does not send full-size covers."""

import os

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
cv2 = pytest.importorskip("cv2")

from api.test_api import client, library, settings  # noqa: E402,F401
from bdnex.library import Library, thumbs  # noqa: E402
from library.test_editions import art, jpeg  # noqa: E402


def kept(library, data):
    cover_dir = library.cover_path
    (cover_dir / "bedetheque" / "1").mkdir(parents=True)
    path = cover_dir / "bedetheque" / "1" / "cover.jpg"
    path.write_bytes(data)
    with Library.for_settings(library) as lib:
        album = lib.find_album("bedetheque", "1")
        lib.set_cover_file(album, "bedetheque/1/cover.jpg")
    return album, path


def width_of(data):
    return cv2.imdecode(__import__("numpy").frombuffer(data, "uint8"), cv2.IMREAD_COLOR).shape[1]


def test_a_tile_gets_a_small_kept_picture_and_the_window_a_bigger_one(library):
    big = jpeg(art(1, (1200, 1800)))
    album, path = kept(library, big)
    web = client(library)
    small = web.get(f"/api/albums/{album}/cover", params={"width": 200})
    assert small.status_code == 200 and width_of(small.content) == 200 and len(small.content) < len(big) / 5
    assert (library.cover_path / "thumbs" / "bedetheque" / "1" / "cover_200.jpg").is_file()
    assert width_of(web.get(f"/api/albums/{album}/cover", params={"width": 400}).content) == 400
    assert web.get(f"/api/albums/{album}/cover").content == big  # no width: the cover itself
    assert web.get(f"/api/albums/{album}/cover", params={"width": 800}).content == big  # (bigger than any kept size)
    assert path.read_bytes() == big  # the original is never touched


def test_a_kept_picture_is_reused_and_made_again_when_the_cover_changes(library):
    album, path = kept(library, jpeg(art(1, (1200, 1800))))
    web = client(library)
    first = web.get(f"/api/albums/{album}/cover", params={"width": 200}).content
    target = library.cover_path / "thumbs" / "bedetheque" / "1" / "cover_200.jpg"
    target.write_bytes(first + b"x")  # marker: a reused file is sent as it is
    assert web.get(f"/api/albums/{album}/cover", params={"width": 200}).content == first + b"x"
    path.write_bytes(jpeg(art(2, (1200, 1800))))  # a cover downloaded again
    os.utime(path, (target.stat().st_mtime + 10,) * 2)
    again = web.get(f"/api/albums/{album}/cover", params={"width": 200}).content
    assert again != first + b"x" and width_of(again) == 200


def test_a_cover_already_small_or_unreadable_is_sent_as_it_is(library):
    small = jpeg(art(3, (150, 220)))
    album, path = kept(library, small)
    web = client(library)
    assert web.get(f"/api/albums/{album}/cover", params={"width": 200}).content == small
    path.write_bytes(b"JPEGDATA")
    assert web.get(f"/api/albums/{album}/cover", params={"width": 200}).content == b"JPEGDATA"
    assert not (library.cover_path / "thumbs").exists()


def test_the_sizes_and_the_path_of_a_kept_picture(library, tmp_path):
    assert [thumbs.size_for(w) for w in (None, 60, 200, 240, 260, 400, 440, 441, 800)] == [None, 200, 200, 200, 400, 400, 400, None, None]
    assert thumbs.path_for(library, library.cover_path / "bedetheque" / "7" / "cover.png", 200) == library.cover_path / "thumbs" / "bedetheque" / "7" / "cover_200.jpg"
    outside = tmp_path / "elsewhere.jpg"
    outside.write_bytes(jpeg(art(1)))
    assert thumbs.get(library, outside, 200) == outside  # (not in the covers folder: sent as it is)


def test_health_does_not_report_the_small_pictures_as_strangers(library):
    from bdnex.library import health

    album, path = kept(library, jpeg(art(1, (1200, 1800))))
    client(library).get(f"/api/albums/{album}/cover", params={"width": 200})
    with Library.for_settings(library) as lib:
        findings = health._cover_findings(lib, library)
    assert not [f for f in findings if f.code == "cover-orphans"]
