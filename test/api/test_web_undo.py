"""Undo and redo of the library's own edits from the page."""

import threading

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from api.test_web_features import HEADERS, client, env  # noqa: E402,F401
from api.test_web_link import NAINS, file_id  # noqa: E402,F401
from bdnex.api import jobs  # noqa: E402
from bdnex.library import Library  # noqa: E402


def album_of(settings, path):
    with Library.for_settings(settings, readonly=True) as lib:
        return lib.get_album(lib.get_file(path)["album_id"])


def test_a_form_for_many_files_is_taken_back_and_done_again(env):
    settings, book, album = env
    web = client(settings, allow_changes=True)
    fid = file_id(settings, book)
    assert web.get("/api/undo").json() == {"undo": None, "redo": None}
    done = web.post("/api/browse/bulk", json={"file_ids": [fid], "values": {"category": "Manga"}}, headers=HEADERS)
    assert done.status_code == 200 and album_of(settings, book)["category"] == "Manga"
    status = web.get("/api/undo").json()
    assert status["undo"]["label"].startswith("Edit 1 file(s): category") and status["redo"] is None
    assert web.get("/api/overview").json()["undo"]["label"] == status["undo"]["label"]  # the buttons read it from the overview
    back = web.post("/api/undo", headers=HEADERS)
    assert back.status_code == 200 and back.json()["label"] == status["undo"]["label"] and back.json()["redo"] is not None
    assert album_of(settings, book).get("category") is None
    again = web.post("/api/redo", headers=HEADERS)
    assert again.status_code == 200 and album_of(settings, book)["category"] == "Manga" and again.json()["redo"] is None


def test_an_album_form_a_confirm_an_unlink_and_a_link_each_make_a_step(env):
    settings, book, album = env
    web = client(settings, allow_changes=True)
    fid = file_id(settings, book)
    web.post(f"/api/albums/{album}/edit", json={"preview": False, "fields": {"publisher": "Mon éditeur"}}, headers=HEADERS)
    assert web.get("/api/undo").json()["undo"]["label"].startswith("Edit “Redwin”: publisher")
    web.post("/api/browse/decide", json={"file_ids": [fid], "action": "keep"}, headers=HEADERS)
    assert web.get("/api/undo").json()["undo"]["label"] == "Confirm 1 file(s)"
    web.post(f"/api/files/{fid}/unlink", headers=HEADERS)
    assert web.get("/api/undo").json()["undo"]["label"].startswith("Unlink:")
    web.post("/api/undo", headers=HEADERS)  # the unlink
    assert album_of(settings, book)["id"] == album  # the file is linked to its album again
    web.post("/api/undo", headers=HEADERS)  # the confirm
    web.post("/api/undo", headers=HEADERS)  # the album form
    with Library.for_settings(settings, readonly=True) as lib:
        assert lib.get_album(album)["publisher"] != "Mon éditeur"
    link = web.post("/api/browse/link/apply", json={"source": "bedetheque", "links": [{"file_id": fid, "target": NAINS}], "fetch": False}, headers=HEADERS)
    assert link.json()["linked"] == 1 and album_of(settings, book)["url"] == NAINS
    assert web.get("/api/undo").json()["undo"]["label"] == "Link 1 file(s) to their albums"
    web.post("/api/undo", headers=HEADERS)
    assert album_of(settings, book)["id"] == album  # back on the album it had, the one the link made is gone
    with Library.for_settings(settings, readonly=True) as lib:
        assert lib.find_album("bedetheque", "245127") is None


def test_undo_needs_the_same_gates_and_says_when_it_cannot(env, monkeypatch):
    settings, book, album = env
    web = client(settings, allow_changes=True)
    assert client(settings).post("/api/undo", headers=HEADERS).status_code == 403  # changes are off
    assert web.post("/api/undo").status_code == 403  # no header
    assert web.post("/api/undo", headers=HEADERS).status_code == 404 and web.post("/api/redo", headers=HEADERS).status_code == 404
    fid = file_id(settings, book)
    web.post("/api/browse/bulk", json={"file_ids": [fid], "values": {"category": "Manga"}}, headers=HEADERS)
    with Library.for_settings(settings) as lib:  # something else (not the page) changes the same album
        lib.edit_album(album, {"category": "Comics"})
    refused = web.post("/api/undo", headers=HEADERS)
    assert refused.status_code == 409 and "changed these rows since" in refused.json()["detail"]
    assert album_of(settings, book)["category"] == "Comics"
    with Library.for_settings(settings) as lib:
        lib.edit_album(album, {"category": "Manga"})  # as the step left it: it can be taken back
    release = threading.Event()
    monkeypatch.setitem(jobs.SPECS, "slow", jobs.Spec("slow", False, lambda options, settings: (lambda out: release.wait(5) and 0, [])))
    running = web.post("/api/jobs", json={"command": "slow"}).json()
    assert web.post("/api/undo", headers=HEADERS).status_code == 409  # a task is running
    release.set()
    from api.test_web_features import wait
    wait(web, running["id"])
    assert web.post("/api/undo", headers=HEADERS).status_code == 200


def test_the_trash_is_not_a_step_because_it_moves_a_file_on_the_disk(env):
    settings, book, album = env
    web = client(settings, allow_changes=True)
    web.post(f"/api/files/{file_id(settings, book)}/trash", json={}, headers=HEADERS)
    assert web.get("/api/undo").json()["undo"] is None
