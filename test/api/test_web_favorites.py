"""The heart of a file (the mark `favorite`, the Library's Favorites filter), and the wishlist heart of a missing volume in Series."""

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from api.test_web_more import HEADERS, client, env  # noqa: E402,F401
from bdnex.library import Library  # noqa: E402

NAINS = "https://www.bedetheque.com/BD-Nains-Tome-1-Redwin-de-la-Forge-245127.html"


def file_id(settings, path):
    with Library.for_settings(settings, readonly=True) as lib:
        return lib.get_file(path)["id"]


def heart(web, fid, on=True):
    return web.post(f"/api/files/{fid}/favorite", json={"favorite": on}, headers=HEADERS)


def listed(web, *facets):
    return web.get("/api/browse/files", params={"facet": list(facets)}).json()["items"]


def test_the_heart_is_a_change_that_marks_the_file_and_the_list_says_so(env):
    settings, path, _ = env
    fid = file_id(settings, path)
    assert heart(client(settings), fid).status_code == 403  # read-only
    web = client(settings, allow_changes=True)
    assert [i["favorite"] for i in listed(web)] == [False]
    assert heart(web, fid).json() == {"favorite": True}
    assert [i["favorite"] for i in listed(web)] == [True]
    assert web.get(f"/api/browse/file/{fid}").json()["favorite"] is True
    with Library.for_settings(settings, readonly=True) as lib:
        assert [r["file_id"] for r in lib.query(["attr:favorite"], files=True)] == [fid]  # a mark like any: `bdnex ls --files attr:favorite`
    assert heart(web, fid, False).json() == {"favorite": False} and [i["favorite"] for i in listed(web)] == [False]
    assert heart(web, 9999).status_code == 404


def test_the_favorites_filter_lists_only_the_hearts_and_counts_them(env):
    settings, path, _ = env
    web = client(settings, allow_changes=True)
    assert listed(web, "Favorite:yes") == []
    heart(web, file_id(settings, path))
    assert [i["path"] for i in listed(web, "Favorite:yes")] == [path]
    counts = {v["value"]: v["count"] for v in next(g for g in web.get("/api/browse/facets").json()["groups"] if g["name"] == "Favorite")["values"]}
    assert counts["yes"] == 1  # a filter group of its own: yes lists the hearts, no the others
    assert len(listed(web, "Favorite:no")) == len(listed(web)) - 1


def test_a_heart_is_one_step_that_undo_takes_back(env):
    settings, path, _ = env
    web = client(settings, allow_changes=True)
    heart(web, file_id(settings, path))
    assert web.post("/api/undo", headers=HEADERS).status_code == 200
    assert [i["favorite"] for i in listed(web)] == [False]


def test_a_missing_volume_says_when_it_is_on_the_wishlist(env):
    settings, _, _ = env
    web = client(settings, allow_changes=True)
    sid = next(s["id"] for s in web.get("/api/series").json()["items"] if s["name"] == "Autre")
    assert all(v["wanted"] is False for v in web.get(f"/api/series/{sid}").json()["volumes"])
    web.post("/api/wishlist", json={"albums": [NAINS], "fetch": False}, headers=HEADERS)
    with Library.for_settings(settings, readonly=True) as lib:
        wished = next(a for a in lib.query([], files=False) if a["url"] == NAINS)
        series = lib.conn.execute("SELECT series_id FROM albums WHERE id = ?", (wished["id"],)).fetchone()[0]
    volumes = web.get(f"/api/series/{series}").json()["volumes"]
    assert [v["wanted"] for v in volumes if v["url"] == NAINS] == [True] and not any(v["owned"] for v in volumes if v["url"] == NAINS)


def test_several_files_get_the_heart_in_one_undoable_step(env, make_cbz, tmp_path):
    settings, path, album = env
    other = make_cbz("Autre.cbz", pages=2, directory=str(tmp_path / "comics"))
    with Library.for_settings(settings) as lib:
        lib.add_file(other, album)
    ids = [file_id(settings, path), file_id(settings, other)]
    assert client(settings).post("/api/favorites", json={"file_ids": ids}, headers=HEADERS).status_code == 403
    web = client(settings, allow_changes=True)
    assert web.post("/api/favorites", json={"file_ids": []}, headers=HEADERS).status_code == 400
    assert web.post("/api/favorites", json={"file_ids": ids + [9999]}, headers=HEADERS).status_code == 404
    assert [i["favorite"] for i in listed(web)] == [False, False]  # the refused call changed nothing
    assert web.post("/api/favorites", json={"file_ids": ids}, headers=HEADERS).json() == {"files": 2, "favorite": True}
    assert [i["favorite"] for i in listed(web, "Favorite:yes")] == [True, True]
    assert web.post("/api/undo", headers=HEADERS).status_code == 200  # both at once
    assert listed(web, "Favorite:yes") == []
    web.post("/api/favorites", json={"file_ids": ids}, headers=HEADERS)
    web.post("/api/favorites", json={"file_ids": ids, "favorite": False}, headers=HEADERS)
    assert listed(web, "Favorite:yes") == []
