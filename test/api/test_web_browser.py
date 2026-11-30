"""The library browser of the page: the folder tree, the filters, the files of a selection."""

import os

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from api.test_web_features import client, env  # noqa: E402,F401
from bdnex.library import AlbumInfo, Library, SeriesInfo  # noqa: E402


@pytest.fixture
def shelf(env, make_cbz):
    settings, book, album = env
    comics = str(settings.collection_path)
    os.makedirs(f"{comics}/Series/Blueberry")
    with Library.for_settings(settings) as lib:
        series = SeriesInfo("bedetheque", "2", "Blueberry")
        two = lib.add_album(AlbumInfo("bedetheque", "21", "Fort Navajo", series=series, volume=1, language="fr", publisher="Dargaud",
                                      genres=["Western"]))
        three = lib.add_album(AlbumInfo("bedetheque", "22", "Tonnerre", series=series, volume=2, language="fr", publisher="Dargaud"))
        a = make_cbz("Blueberry - T01.cbz", pages=2, directory=f"{comics}/Series/Blueberry")
        b = make_cbz("Blueberry - T02.cbz", pages=2, directory=f"{comics}/Series/Blueberry")
        lib.add_file(a, two)
        lib.add_file(b, three)
        lib.set_attr("file", lib.get_file(a)["id"], "checked", "keep")
    return settings, book, a, b


def names(payload):
    return sorted(item["name"] for item in payload["items"])


def test_the_tree_counts_what_each_folder_needs(shelf):
    settings, book, a, b = shelf
    web = client(settings)
    root = web.get("/api/browse/tree").json()
    assert root["total"] == 3 and root["confirmed"] == 1
    folder = next(c for c in root["children"] if c["name"] == "Series")
    blue = folder["children"][0]
    assert blue["name"] == "Blueberry" and blue["total"] == 2 and blue["confirmed"] == 1 and blue["status"] in ("auto", "medium", "problem")
    assert root["files"] == 1  # the file of the fixture sits at the top of the collection


def test_the_files_of_a_folder_carry_a_colour_and_what_you_decided(shelf):
    settings, book, a, b = shelf
    web = client(settings)
    got = web.get("/api/browse/files", params={"folder": "Series/Blueberry"}).json()
    assert got["count"] == 2 and names(got) == ["Blueberry - T01.cbz", "Blueberry - T02.cbz"]
    by = {item["name"]: item for item in got["items"]}
    assert by["Blueberry - T01.cbz"]["level"] == "green" and by["Blueberry - T01.cbz"]["review"] == "keep"
    assert by["Blueberry - T02.cbz"]["level"] != "green" and by["Blueberry - T02.cbz"]["album"].startswith("Blueberry")


def test_filters_combine_and_a_group_lists_its_values(shelf):
    settings, book, a, b = shelf
    web = client(settings)
    red = web.get("/api/browse/files", params={"facet": "Colour:red"}).json()
    assert [i["name"] for i in red["items"]] == ["one.cbz"]  # flagged: red
    both = web.get("/api/browse/files", params={"facet": ["Publisher:Dargaud", "Review:confirmed"]}).json()
    assert names(both) == ["Blueberry - T01.cbz"]
    groups = {g["name"]: g for g in web.get("/api/browse/facets").json()["groups"]}
    assert groups["Colour"]["described"] and {v["value"]: v["count"] for v in groups["Colour"]["values"]}["green"] == 1
    narrowed = web.get("/api/browse/facets", params={"group": "Publisher", "q": "darg"}).json()["groups"]
    assert len(narrowed) == 1 and [v["value"] for v in narrowed[0]["values"]] == ["Dargaud"]


def test_a_bad_filter_is_refused(shelf):
    settings, *_ = shelf
    web = client(settings)
    assert web.get("/api/browse/files", params={"facet": "nonsense"}).status_code == 400
    assert web.get("/api/browse/files", params={"facet": "Nope:x"}).status_code == 400
    assert web.get("/api/browse/facets", params={"group": "Nope"}).status_code == 400


def test_paging_and_the_login(shelf):
    settings, *_ = shelf
    web = client(settings, token="s3cret")
    assert web.get("/api/browse/tree").status_code == 401
    auth = {"Authorization": "Bearer s3cret"}
    page = web.get("/api/browse/files", params={"limit": 1, "offset": 1}, headers=auth).json()
    assert page["count"] == 3 and len(page["items"]) == 1 and page["offset"] == 1


def test_deciding_a_file_changes_its_colour_and_the_tree(shelf):
    settings, book, a, b = shelf
    web = client(settings, allow_changes=True)
    headers = {"X-Requested-With": "bdnex"}
    item = web.get("/api/browse/files", params={"facet": "Colour:red"}).json()["items"][0]
    assert web.post(f"/api/review/{item['file_id']}/decide", json={"action": "keep"}, headers=headers).status_code == 200
    after = web.get("/api/browse/files", params={"folder": ""}).json()
    assert {i["name"]: i["level"] for i in after["items"]}["one.cbz"] == "green"
    assert web.get("/api/browse/tree").json()["confirmed"] == 2
