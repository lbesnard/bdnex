"""The duplicates page: the groups with their facts, deciding one (checked first, one step), the remembered ones, and the identical copies in bulk."""

import os
import shutil

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from api.test_web_features import HEADERS, client, env  # noqa: E402,F401
from bdnex.library import AlbumInfo, Library, SeriesInfo  # noqa: E402


@pytest.fixture
def twins(env, make_cbz):
    settings, book, album = env
    comics = str(settings.collection_path)
    os.makedirs(f"{comics}/Klezmer")
    with Library.for_settings(settings) as lib:
        one = lib.add_album(AlbumInfo("bedetheque", "31", "Kishinev", series=SeriesInfo("bedetheque", "9", "Klezmer"), volume=5))
        paths = []
        for name, pages in (("T05.cbz", 4), ("T05 bis.cbz", 7)):
            path = f"{comics}/Klezmer/{name}"
            shutil.copy(make_cbz(name, pages=pages), path)
            lib.add_file(path, one)
            paths.append(path)
        ids = [lib.get_file(p)["id"] for p in paths]
    return settings, one, paths, ids


def test_the_page_lists_the_pair_with_the_common_metadata_and_a_suggestion(twins):
    settings, album, paths, ids = twins
    web = client(settings)
    got = web.get("/api/dupes").json()
    assert got["counts"] == {"open": 1, "resolved": 0} and got["covers_scanned"] is False
    (item,) = got["items"]
    assert item["common"]["series"] == "Klezmer" and item["common"]["volume"] == 5 and item["suggest"]["file_id"] == ids[1]
    assert sorted(f["file_id"] for f in item["files"]) == ids and all(f["size"] and f["dest"] for f in item["files"])
    assert web.get("/api/dupes", params={"state": "resolved"}).json()["items"] == []


def test_deciding_needs_permission_checks_first_and_changes_the_files_in_one_step(twins):
    settings, album, paths, ids = twins
    web = client(settings, allow_changes=True)
    key = web.get("/api/dupes").json()["items"][0]["key"]
    body = {"key": key, "choices": [{"file_id": ids[0], "action": "trash"}, {"file_id": ids[1], "action": "trash"}]}
    assert client(settings).post("/api/dupes/resolve", json=body, headers=HEADERS).status_code == 403  # changes are not allowed
    refused = web.post("/api/dupes/resolve", json=body, headers=HEADERS)
    assert refused.status_code == 400 and "at least one" in refused.json()["detail"]
    assert all(os.path.exists(p) for p in paths)  # nothing happened
    body["choices"][1]["action"] = "keep"
    done = web.post("/api/dupes/resolve", json=body, headers=HEADERS)
    assert done.status_code == 200 and done.json()["trashed"] == 1
    assert not os.path.exists(paths[0]) and os.path.exists(paths[1])
    assert web.get("/api/dupes").json()["items"] == []
    stale = web.post("/api/dupes/resolve", json=body, headers=HEADERS)
    assert stale.status_code == 404  # the file is gone: the group is out of date


def test_a_pair_marked_as_not_a_duplicate_comes_back_when_the_resolved_are_shown(twins):
    settings, album, paths, ids = twins
    web = client(settings, allow_changes=True)
    key = web.get("/api/dupes").json()["items"][0]["key"]
    assert web.post("/api/dupes/dismiss", json={"key": key, "how": "whatever"}, headers=HEADERS).status_code == 400
    assert web.post("/api/dupes/dismiss", json={"key": key, "how": "not a duplicate"}, headers=HEADERS).status_code == 200
    assert web.get("/api/dupes").json()["items"] == []
    (again,) = web.get("/api/dupes", params={"state": "resolved"}).json()["items"]
    assert again["resolved"]["how"] == "not a duplicate" and all(os.path.exists(p) for p in paths)
    assert web.post("/api/dupes/reopen", json={"key": key}, headers=HEADERS).json() == {"reopened": True}
    assert web.get("/api/dupes").json()["counts"]["open"] == 1


def test_identical_copies_can_be_settled_in_bulk_after_a_preview(env, make_cbz):
    settings, book, album = env
    comics = str(settings.collection_path)
    with Library.for_settings(settings) as lib:
        one = lib.add_album(AlbumInfo("bedetheque", "41", "Same", volume=1))
        for name in ("a.cbz", "a copy.cbz"):
            shutil.copy(make_cbz("x.cbz", pages=5), f"{comics}/{name}")
            lib.add_file(f"{comics}/{name}", one)
    web = client(settings, allow_changes=True)
    seen = web.post("/api/dupes/identical", json={"preview": True}, headers=HEADERS).json()
    assert seen["preview"] is True and seen["groups"] == 1 and seen["to_trash"] == 1 and os.path.exists(f"{comics}/a copy.cbz")
    done = web.post("/api/dupes/identical", json={"preview": False}, headers=HEADERS).json()
    assert done["trashed"] == 1 and sum(os.path.exists(f"{comics}/{n}") for n in ("a.cbz", "a copy.cbz")) == 1


def test_one_group_can_be_asked_for_again_and_is_null_when_it_is_not_a_group_any_more(twins):
    settings, album, paths, ids = twins
    web = client(settings)
    key = web.get("/api/dupes").json()["items"][0]["key"]
    assert web.get("/api/dupes/group", params={"key": key}).json()["item"]["key"] == key
    assert web.get("/api/dupes/group", params={"key": "999-1000"}).json() == {"item": None}
