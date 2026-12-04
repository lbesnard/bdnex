"""The Library lists the files whose tags need writing or whose Komga book needs updating, and the file card says when each was last done."""

import time

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from api.test_web_features import client, env  # noqa: E402,F401
from bdnex.library import Library  # noqa: E402


def files_for(web, name):
    return sorted(i["file_id"] for i in web.get("/api/browse/files", params={"facet": f"Other:{name}", "limit": 500}).json()["items"])


def test_the_filters_list_the_owed_files_and_the_card_says_when_each_was_done(env):
    settings, book, album = env
    web = client(settings)
    with Library.for_settings(settings, readonly=True) as lib:
        fid = lib.get_file(str(book))["id"]
    card = lambda: web.get(f"/api/browse/file/{fid}").json()["file"]  # noqa: E731
    counts = lambda: {v["value"]: v["count"] for g in web.get("/api/browse/facets").json()["groups"] if g["name"] == "Other" for v in g["values"]}  # noqa: E731
    assert fid in files_for(web, "tags to write") and fid in files_for(web, "Komga to update")  # a new album: nothing was written or sent yet
    assert counts()["tags to write"] >= 1 and card()["owed"] == {"tags": True, "komga": True} and card()["written"] is None

    with Library.for_settings(settings) as lib:
        lib.mark_written([fid])
        lib.mark_komga([fid])
    assert fid not in files_for(web, "tags to write") and fid not in files_for(web, "Komga to update")
    assert card()["owed"] == {"tags": False, "komga": False} and card()["written"] and card()["komga"]

    time.sleep(0.005)
    with Library.for_settings(settings) as lib:
        lib.edit_album(album, {"title": "Un autre titre"})
    assert fid in files_for(web, "tags to write") and fid in files_for(web, "Komga to update")
    assert card()["owed"] == {"tags": True, "komga": True}
