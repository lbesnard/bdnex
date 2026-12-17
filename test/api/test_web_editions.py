"""The page's editions of a file: the list with covers and scores, the choice, the choice by cover, the covers downloaded behind the scenes."""

import time

import pytest
import yaml

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
cv2 = pytest.importorskip("cv2")

from fastapi.testclient import TestClient  # noqa: E402

from bdnex.api.app import create_app  # noqa: E402
from bdnex.config import load_config  # noqa: E402
from bdnex.importer import covers  # noqa: E402
from bdnex.library import AlbumInfo, Library, SeriesInfo  # noqa: E402

from library.test_editions import EDITIONS, art, jpeg  # noqa: E402

HEADERS = {"X-Requested-With": "bdnex"}


@pytest.fixture
def env(tmp_path, monkeypatch, make_cbz):
    comics = tmp_path / "comics"
    comics.mkdir()
    conf = tmp_path / "bdnex.yaml"
    conf.write_text(yaml.safe_dump({"config_version": 2, "collection_path": str(comics), "library": str(tmp_path / "lib.sqlite"),
                                    "cover": {"dir": str(tmp_path / "covers")}}))
    monkeypatch.setenv("BDNEX_CONFIG", str(conf))
    settings = load_config().settings
    import zipfile

    mine = comics / "Gunnm 1.cbz"
    with zipfile.ZipFile(mine, "w") as zf:
        zf.writestr("page000.jpg", jpeg(art(2)))
        zf.writestr("page001.jpg", jpeg(art(8)))
    with Library.for_settings(settings) as lib:
        album = lib.add_album(AlbumInfo("bedetheque", "2521", "L'ange rouillé", series=SeriesInfo("bedetheque", "s", "Gunnm"), volume=1, year=1995,
                                        cover_url="https://x/gunnm01.jpg", url="https://x/p.html", extra={"editions": EDITIONS}))
        lib.add_file(str(mine), album)
        file_id = lib.get_file(str(mine))["id"]
    return settings, album, file_id


def client(settings, **kw):
    return TestClient(create_app(settings, **kw), base_url="http://localhost")


def save_covers(settings, seeds=(1, 2, 3)):
    for edition, seed in zip(EDITIONS, seeds):
        covers.save_edition_cover(settings.cover_path, "bedetheque", "2521", edition["id"], jpeg(art(seed)))


def test_the_list_has_every_edition_the_one_the_cover_looks_like_and_what_is_missing(env):
    settings, album, file_id = env
    web = client(settings)
    before = web.get(f"/api/files/{file_id}/editions").json()
    assert [e["id"] for e in before["editions"]] == ["2521", "41070", "290587"] and before["suggestion"] is None and before["missing"] == 3
    assert all(not e["has_cover"] and e["score"] is None for e in before["editions"]) and before["file"]["pages"] == 2
    save_covers(settings)
    after = web.get(f"/api/files/{file_id}/editions").json()
    assert after["missing"] == 0 and after["suggestion"]["id"] == "41070" and after["suggestion"]["name"] == "a2005"
    assert [e["id"] for e in after["editions"]][0] == "41070" and after["editions"][0]["score"] > 40  # the best look first
    assert after["editions"][0]["text"].startswith("a2005 · Glénat") and [e["id"] for e in after["editions"] if e["original"]] == ["2521"]
    assert after["album"]["title"] == "L'ange rouillé" and after["file"]["edition"] is None and not any(e["chosen"] for e in after["editions"])


def test_an_edition_cover_is_served_once_it_is_on_disk(env):
    settings, album, file_id = env
    web = client(settings)
    assert web.get(f"/api/albums/{album}/editions/41070/cover").status_code == 404
    save_covers(settings)
    got = web.get(f"/api/albums/{album}/editions/41070/cover")
    assert got.status_code == 200 and got.content == jpeg(art(2))
    assert web.get(f"/api/albums/{album}/editions/999/cover").status_code == 404 and web.get("/api/albums/99/editions/1/cover").status_code == 404
    assert web.get("/api/files/999/editions").status_code == 404


def test_choosing_needs_changes_to_be_on_and_is_one_step_to_undo(env):
    settings, album, file_id = env
    off = client(settings)
    assert off.post(f"/api/files/{file_id}/edition", json={"edition": "41070"}, headers=HEADERS).status_code == 403
    web = client(settings, allow_changes=True)
    done = web.post(f"/api/files/{file_id}/edition", json={"edition": "41070"}, headers=HEADERS)
    assert done.status_code == 200 and done.json() == {"edition": "41070"}
    with Library.for_settings(settings, readonly=True) as lib:
        assert "edition_by_hand" in lib.attrs_of("file", file_id)  # picked on the page: a recheck of the editions leaves it alone
    shown = web.get(f"/api/files/{file_id}/editions").json()
    assert shown["file"]["edition"] == "41070" and [e["id"] for e in shown["editions"] if e["chosen"]] == ["41070"]
    assert web.post("/api/undo", headers=HEADERS).status_code == 200
    assert web.get(f"/api/files/{file_id}/editions").json()["file"]["edition"] is None
    assert web.post(f"/api/files/{file_id}/edition", json={"edition": "5"}, headers=HEADERS).status_code == 409
    web.post(f"/api/files/{file_id}/edition", json={"edition": "2521"}, headers=HEADERS)
    assert web.post(f"/api/files/{file_id}/edition", json={"edition": None}, headers=HEADERS).json() == {"edition": None}
    assert web.get(f"/api/files/{file_id}/editions").json()["file"]["edition"] is None


def test_choosing_by_cover_picks_a_clear_edition_and_refuses_to_guess(env):
    settings, album, file_id = env
    web = client(settings, allow_changes=True)
    nothing = web.post(f"/api/files/{file_id}/edition/auto", headers=HEADERS)
    assert nothing.status_code == 409 and "no edition stands out" in nothing.json()["detail"]
    save_covers(settings)
    done = web.post(f"/api/files/{file_id}/edition/auto", headers=HEADERS)
    assert done.status_code == 200 and done.json()["edition"] == "41070" and done.json()["score"] > 40
    assert web.get(f"/api/files/{file_id}/editions").json()["file"]["edition"] == "41070"
    save_covers(settings, seeds=(2, 2, 2))  # three editions with one picture: the cover does not tell them apart
    web.post(f"/api/files/{file_id}/edition", json={"edition": None}, headers=HEADERS)
    assert web.post(f"/api/files/{file_id}/edition/auto", headers=HEADERS).status_code == 409


def test_a_whole_album_is_matched_by_cover_and_the_files_left_are_named(env, tmp_path):
    settings, album, file_id = env
    import zipfile

    other = tmp_path / "comics" / "Other scan.cbz"
    with zipfile.ZipFile(other, "w") as zf:
        zf.writestr("page000.jpg", jpeg(art(77)))  # a cover none of the editions has
    with Library.for_settings(settings) as lib:
        lib.add_file(str(other), album)
    save_covers(settings)
    web = client(settings, allow_changes=True)
    assert client(settings).post(f"/api/albums/{album}/editions/auto", headers=HEADERS).status_code == 403
    got = web.post(f"/api/albums/{album}/editions/auto", headers=HEADERS).json()
    assert [c["name"] for c in got["chosen"]] == ["a2005"] and got["left"] == ["Other scan.cbz"]
    assert web.post("/api/albums/999/editions/auto", headers=HEADERS).status_code == 404
    web.post("/api/undo", headers=HEADERS)
    assert web.get(f"/api/files/{file_id}/editions").json()["file"]["edition"] is None  # one step for the whole album


def test_the_missing_covers_are_downloaded_by_a_task_in_the_background(env, monkeypatch):
    settings, album, file_id = env
    asked = []

    class Source:
        fetch_errors = (OSError,)

        def fetch_cover(self, url):
            asked.append(url)
            return jpeg(art(len(asked)))

    monkeypatch.setattr("bdnex.importer.registry.create_source", lambda name, library, settings: Source())
    web = client(settings, allow_changes=True)
    assert client(settings).post(f"/api/files/{file_id}/editions/covers", headers=HEADERS).status_code == 403
    queued = web.post(f"/api/files/{file_id}/editions/covers", headers=HEADERS).json()
    assert queued["missing"] == 3 and queued["queued"]
    for _ in range(100):
        job = web.get(f"/api/jobs/{queued['queued']}").json()
        if job["status"] not in ("queued", "running"):
            break
        time.sleep(0.05)
    assert job["status"] == "done" and sorted(asked) == sorted(e["cover_url"] for e in EDITIONS)
    assert web.get(f"/api/files/{file_id}/editions").json()["missing"] == 0
    assert web.post(f"/api/files/{file_id}/editions/covers", headers=HEADERS).json() == {"queued": None, "missing": 0}  # nothing left to ask for
    assert len(asked) == 3


def test_the_librarys_file_card_says_how_many_editions_and_which_one(env):
    settings, album, file_id = env
    web = client(settings, allow_changes=True)
    assert web.get(f"/api/browse/file/{file_id}").json()["editions"] == {"count": 3, "chosen": None, "chosen_id": None, "chosen_cover": False}
    web.post(f"/api/files/{file_id}/edition", json={"edition": "290587"}, headers=HEADERS)
    assert web.get(f"/api/browse/file/{file_id}").json()["editions"] == {"count": 3, "chosen": "b2016", "chosen_id": "290587", "chosen_cover": False}
    save_covers(settings)  # the card then shows that edition's cover beside the file's, not the original's
    assert web.get(f"/api/browse/file/{file_id}").json()["editions"]["chosen_cover"] is True


def test_an_album_with_one_edition_has_nothing_for_the_card_to_offer(env, tmp_path):
    settings, album, file_id = env
    import zipfile

    with Library.for_settings(settings) as lib:
        lone = lib.add_album(AlbumInfo("bedetheque", "5", "Seul", series=SeriesInfo("bedetheque", "s5", "Seul"), volume=1, extra={"editions": EDITIONS[:1]}))
        path = tmp_path / "comics" / "seul.cbz"
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr("page000.jpg", jpeg(art(4)))
        lib.add_file(str(path), lone)
        lone_file = lib.get_file(str(path))["id"]
    assert client(settings).get(f"/api/browse/file/{lone_file}").json()["editions"] == {"count": 1, "chosen": None, "chosen_id": None, "chosen_cover": False}


def test_the_library_card_and_the_album_popup_share_the_editions_dialog():
    from pathlib import Path

    static = Path(__file__).resolve().parents[2] / "bdnex" / "api" / "static"
    library, editions = (static / "library.js").read_text(), (static / "editions.js").read_text()
    assert "editionRow(item, info, refreshEditions)" in library and "editionBox," in library
    assert "function editionRow(item, info, again)" in editions and "editionDialog(item.file_id, item.album_id, onDone)" in editions


def test_the_duplicates_page_leaves_different_editions_out_unless_asked(env, tmp_path):
    import zipfile

    settings, album, file_id = env
    with Library.for_settings(settings) as lib:
        for name, seed in (("x.cbz", 31), ("y.cbz", 32)):
            path = tmp_path / "comics" / name
            with zipfile.ZipFile(path, "w") as zf:
                zf.writestr("page000.jpg", jpeg(art(seed)))
                zf.writestr("page001.jpg", jpeg(art(seed + 100)))
            lib.add_file(str(path), album)
    web = client(settings, allow_changes=True)
    (whole,) = web.get("/api/dupes").json()["items"]
    assert len(whole["files"]) == 3  # three files of one album
    web.post(f"/api/files/{file_id}/edition", json={"edition": "290587"}, headers=HEADERS)  # one of them is the 2016 reprint
    (hidden,) = web.get("/api/dupes").json()["items"]
    assert sorted(f["name"] for f in hidden["files"]) == ["x.cbz", "y.cbz"]  # the other two are still copies of the original
    (shown,) = web.get("/api/dupes", params={"editions": "true"}).json()["items"]
    assert len(shown["files"]) == 3
    assert web.get("/api/dupes/group", params={"key": hidden["key"]}).json()["item"]["key"] == hidden["key"]
    assert web.get("/api/dupes/group", params={"key": shown["key"]}).json()["item"] is None  # (not a group of the default view)
    assert web.get("/api/dupes/group", params={"key": shown["key"], "editions": "true"}).json()["item"]["key"] == shown["key"]


def test_the_library_list_says_which_edition_a_file_is_so_the_page_shows_that_cover(env):
    # the Library's "compare covers" view shows the cover of the chosen edition next to the file's own: it needs the choice in every row
    settings, album, file_id = env
    web = client(settings, allow_changes=True)
    row = web.get("/api/browse/files").json()["items"][0]
    assert row["file_id"] == file_id and row["edition"] is None and row["album_id"] == album  # (nothing chosen: the album's own cover)
    assert web.post(f"/api/files/{file_id}/edition", json={"edition": "41070"}, headers=HEADERS).status_code == 200
    assert web.get("/api/browse/files").json()["items"][0]["edition"] == "41070"
