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
    assert web.get("/api/browse/files", params={"facet": "Size:big"}).status_code == 400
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


# ---------------------------------------------------------------- ticking files and editing them together


def ids_of(web, **params):
    return web.get("/api/browse/ids", params=params).json()


def test_a_whole_selection_can_be_ticked(shelf):
    settings, book, a, b = shelf
    web = client(settings)
    got = ids_of(web, folder="Series/Blueberry")
    assert got["count"] == 2 and len(got["ids"]) == 2 and not got["truncated"]
    assert ids_of(web, facet="Publisher:Dargaud")["count"] == 2


def test_the_form_shows_what_the_files_share(shelf):
    settings, book, a, b = shelf
    web = client(settings)
    ids = ids_of(web, folder="Series/Blueberry")["ids"]
    form = web.post("/api/browse/bulk/form", json={"file_ids": ids}).json()
    fields = {f["key"]: f for f in form["fields"]}
    assert fields["series"]["shared"] == "Blueberry" and fields["publisher"]["shared"] == "Dargaud"
    assert fields["year"]["shared"] == ""  # none has one
    assert form["kind"] == "series" and form["series_hint"] == "Blueberry"
    assert sorted(f["number"] for f in form["files"]) == ["1", "2"]
    assert web.post("/api/browse/bulk/form", json={"file_ids": [999999]}).status_code == 404
    assert web.post("/api/browse/bulk/form", json={"file_ids": []}).status_code == 422


def test_saving_the_form_sets_the_fields_on_every_ticked_file_and_confirms_only_when_asked(shelf):
    settings, book, a, b = shelf
    web = client(settings, allow_changes=True)
    headers = {"X-Requested-With": "bdnex"}
    ids = ids_of(web, folder="Series/Blueberry")["ids"]
    got = web.post("/api/browse/bulk", json={"file_ids": ids, "values": {"collection": "Blueberry intégrale", "year": "1965"}}, headers=headers)
    assert got.status_code == 200, got.json()
    assert got.json()["changed"] == 2
    with Library.for_settings(settings) as lib:
        albums = [lib.get_album(lib.file_by_id(i)["album_id"]) for i in ids]
    assert {a["collection"] for a in albums} == {"Blueberry intégrale"} and {a["year"] for a in albums} == {1965}
    assert got.json()["marked"] == 0  # a collection and a year say nothing about the match: not confirmed by an edit
    after = web.get("/api/browse/files", params={"folder": "Series/Blueberry"}).json()["items"]
    assert "cyan" in {i["level"] for i in after}
    asked = web.post("/api/browse/bulk", json={"file_ids": ids, "values": {"year": "1966"}, "mark": True}, headers=headers)
    assert asked.json()["marked"] == 2
    after = web.get("/api/browse/files", params={"folder": "Series/Blueberry"}).json()["items"]
    assert {i["level"] for i in after} == {"green"}  # confirmed, because it was asked for


def test_one_refused_value_writes_nothing_and_says_why(shelf):
    settings, book, a, b = shelf
    web = client(settings, allow_changes=True)
    headers = {"X-Requested-With": "bdnex"}
    ids = ids_of(web, folder="Series/Blueberry")["ids"]
    got = web.post("/api/browse/bulk", json={"file_ids": ids, "values": {"collection": "X", "year": "not a year"}}, headers=headers)
    assert got.status_code == 400 and "nothing written" in got.json()["detail"]
    with Library.for_settings(settings) as lib:
        assert lib.get_album(lib.file_by_id(ids[0])["album_id"])["collection"] is None


def test_the_volume_of_each_file_and_the_kind_can_be_set(shelf):
    settings, book, a, b = shelf
    web = client(settings, allow_changes=True)
    headers = {"X-Requested-With": "bdnex"}
    ids = ids_of(web, folder="Series/Blueberry")["ids"]
    first, second = sorted(ids)
    got = web.post("/api/browse/bulk", json={"file_ids": ids, "volumes": {str(first): 7}, "specials": {str(second): "HS 1"},
                                            "mark": False}, headers=headers)
    assert got.status_code == 200
    with Library.for_settings(settings) as lib:
        one, two = lib.get_album(lib.file_by_id(first)["album_id"]), lib.get_album(lib.file_by_id(second)["album_id"])
    assert one["volume"] == 7 and two["alternate_number"] == "HS 1"


def test_changing_needs_the_same_gates_as_every_change(shelf):
    settings, *_ = shelf
    body = {"file_ids": [1], "values": {"year": "2000"}}
    assert client(settings).post("/api/browse/bulk", json=body, headers={"X-Requested-With": "bdnex"}).status_code == 403  # changes are off
    web = client(settings, allow_changes=True)
    assert web.post("/api/browse/bulk", json=body).status_code == 403  # no header
    assert web.post("/api/browse/bulk", json=body, headers={"X-Requested-With": "bdnex", "Origin": "http://evil.example"}).status_code == 403


def test_the_review_list_and_count_leave_out_files_you_confirmed(shelf):
    settings, book, a, b = shelf
    with Library.for_settings(settings) as lib:
        lib.flag_review(b, "the cover differs from the album's (0% < 3%)")
        lib.flag_review(a, "an older flag")
        with lib.conn:  # a confirmation older versions left beside a flag
            lib.conn.execute("UPDATE files SET review = 'an older flag' WHERE path = ?", (lib._store(a),))
    web = client(settings)
    paths = [item["path"] for item in web.get("/api/review").json()["items"]]
    assert b in paths and a not in paths  # (the shared fixture flags a file of its own as well)
    assert web.get("/api/overview").json()["review"] == len(paths)


def test_find_files_by_a_few_letters(shelf):
    settings, book, a, b = shelf
    web = client(settings)
    got = web.get("/api/browse/find", params={"q": "blue t2"}).json()
    assert got["count"] >= 1 and got["items"][0]["name"] == "Blueberry - T02.cbz" and got["items"][0]["folder"] == "Series/Blueberry"
    assert got["folders"] == ["Series/Blueberry"]  # every folder that holds a match: the tree hides the others
    assert web.get("/api/browse/find", params={"q": "zzzz"}).json() == {"count": 0, "items": [], "folders": []}
    assert web.get("/api/browse/find", params={"q": "x", "limit": 0}).status_code == 422


def test_the_ticked_files_can_be_confirmed_or_unlinked_together(shelf):
    settings, book, a, b = shelf
    web = client(settings, allow_changes=True)
    headers = {"X-Requested-With": "bdnex"}
    ids = ids_of(web, folder="Series/Blueberry")["ids"]
    assert web.post("/api/browse/decide", json={"file_ids": ids, "action": "keep"}).status_code in (401, 403)  # no header: refused
    assert web.post("/api/browse/decide", json={"file_ids": ids, "action": "nope"}, headers=headers).status_code == 400
    got = web.post("/api/browse/decide", json={"file_ids": ids, "action": "keep"}, headers=headers)
    assert got.status_code == 200 and got.json() == {"done": 2}
    with Library.for_settings(settings) as lib:
        assert all(lib.attrs_of("file", i).get("checked") == "keep" for i in ids)
    got = web.post("/api/browse/decide", json={"file_ids": ids[:1], "action": "unlink"}, headers=headers)
    assert got.status_code == 200
    with Library.for_settings(settings) as lib:
        assert lib.file_by_id(ids[0]).get("album_id") is None
        assert lib.file_by_id(ids[1]).get("album_id") is not None
    assert web.post("/api/browse/decide", json={"file_ids": [999999], "action": "keep"}, headers=headers).status_code == 404


def test_a_letter_group_of_the_tree_is_a_selection_of_the_folders_that_start_with_that_letter():
    import sqlite3

    from bdnex.library import browse, folders

    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE files (path TEXT)")
    paths = ["OneShot/Alpha/a.cbz", "OneShot/apple/b.cbz", "OneShot/Äther/c.cbz", "OneShot/Beta/d.cbz", "OneShot/12 Days/e.cbz", "OneShot/_x/f.cbz",
             "OneShot2/Alpha/g.cbz", "OneShot/loose.cbz"]
    conn.executemany("INSERT INTO files VALUES (?)", [(p,) for p in paths])
    sep = folders.GROUP_SEP
    assert browse.expand_groups(conn, [f"OneShot{sep}A"]) == ["OneShot/Alpha", "OneShot/apple"]
    assert browse.expand_groups(conn, [f"OneShot{sep}Ä"]) == ["OneShot/Äther"]
    assert browse.expand_groups(conn, [f"OneShot{sep}#"]) == ["OneShot/12 Days", "OneShot/_x"]  # digits and signs: the # group
    assert browse.expand_groups(conn, ["Series/Nains", f"OneShot{sep}B"]) == ["Series/Nains", "OneShot/Beta"]  # a real folder stays
    assert folders.group_letter("apple") == "A" and folders.group_letter("12 Days") == "#" and folders.group_letter("") == "#"


def test_choosing_a_letter_group_lists_the_files_of_its_folders(shelf):
    from bdnex.library import folders

    web = client(shelf[0])
    items = web.get("/api/browse/files", params={"limit": 500}).json()["items"]
    blue = [i for i in items if "/Series/Blueberry/" in i["path"]]
    parent, _, child = blue[0]["folder"].rpartition("/")  # `.../Series` and `Blueberry`
    group = lambda letter: web.get("/api/browse/files", params={"folder": f"{parent}{folders.GROUP_SEP}{letter}", "limit": 500}).json()
    assert group(child[0].upper())["count"] == len(blue) == 2  # the letter of Blueberry: its two files, not the other file of the library
    assert group("Z")["count"] == 0  # another letter lists nothing, and is not the whole library


def test_a_category_alone_changes_only_the_category_confirms_nothing_and_leaves_files_with_no_album_alone(shelf, make_cbz):
    settings, book, a, b = shelf
    web = client(settings, allow_changes=True)
    HEADERS = {"X-Requested-With": "bdnex"}
    with Library.for_settings(settings) as lib:
        loose = make_cbz("Loose - 01.cbz", pages=2, directory=str(settings.collection_path))
        lib.add_file(loose)  # a file with no album in the same selection
        ids = [lib.get_file(p)["id"] for p in (a, b, loose)]
        before = {p: lib.get_album(lib.get_file(p)["album_id"]) for p in (a, b)}
        lib.set_attr("file", ids[1], "checked", "unlink")  # a decision of yours, which an edit must not turn into a confirmation
    ask = {"file_ids": ids, "values": {"category": "Manga"}, "kind": None, "volumes": {}, "specials": {}, "restore": []}  # (no `mark`: left to the server)
    done = web.post("/api/browse/bulk", json=ask, headers=HEADERS)
    assert done.status_code == 200, done.text  # not "nothing written" after writing
    assert done.json()["changed"] == 2 and done.json()["marked"] == 0 and done.json()["skipped"] == 1 and done.json()["skipped_names"] == ["Loose - 01.cbz"]
    with Library.for_settings(settings, readonly=True) as lib:
        for path in (a, b):
            album = lib.get_album(lib.get_file(path)["album_id"])
            assert album["category"] == "Manga"
            for key in ("title", "series", "volume", "year", "publisher", "kind", "summary", "language", "genres", "credits", "collection", "cycle", "subseries"):
                assert album.get(key) == before[path].get(key), key  # nothing else moved
        assert lib.attrs_of("file", ids[1]).get("checked") == "unlink"  # still your decision
        assert lib.get_file(loose)["album_id"] is None
    explicit = web.post("/api/browse/bulk", json={**ask, "file_ids": ids[:1], "values": {"category": "Comics"}, "mark": True}, headers=HEADERS)
    assert explicit.json()["marked"] == 1  # confirming is there when you ask for it
    identity = web.post("/api/browse/bulk", json={**ask, "file_ids": ids[:1], "values": {"title": "Fort Navajo 2"}}, headers=HEADERS)
    assert identity.json()["marked"] == 1  # a title says which album it is: that is a review
    only_loose = web.post("/api/browse/bulk", json={**ask, "file_ids": ids[2:], "values": {"writer": "Moebius", "category": "Manga"}}, headers=HEADERS)
    assert only_loose.status_code == 200 and only_loose.json()["created"] == 1 and only_loose.json()["skipped"] == 0  # nothing else to edit: it gets an album, not a refusal
    with Library.for_settings(settings, readonly=True) as lib:
        made = lib.get_album(lib.get_file(loose)["album_id"])
    assert made["title"] == "Loose - 01" and made["credits"]["Writer"] == ["Moebius"] and made["category"] == "Manga"
    form = web.post("/api/browse/bulk/form", json={"file_ids": ids[:1]}).json()
    assert form["without_album"] == 0
    assert web.post("/api/browse/bulk/form", json={"file_ids": ids[2:]}).json()["without_album"] == 0  # (it has one now)


def test_the_form_offers_the_version_names_and_makes_the_files_versions_of_their_album(shelf, make_cbz):
    settings, book, a, b = shelf
    web = client(settings, allow_changes=True)
    headers = {"X-Requested-With": "bdnex"}
    with Library.for_settings(settings) as lib:
        first = lib.get_file(a)["album_id"]
        loose = make_cbz("Loose - 02.cbz", pages=2, directory=str(settings.collection_path))
        lib.add_file(loose)
        ids = [lib.get_file(a)["id"], lib.get_file(loose)["id"]]
    form = web.post("/api/browse/bulk/form", json={"file_ids": ids[:1]}).json()
    assert "Noir et blanc" in form["version_labels"]
    done = web.post("/api/browse/bulk", json={"file_ids": ids, "values": {}, "version": "Noir et blanc"}, headers=headers)
    assert done.status_code == 200, done.text
    assert done.json()["versions"] == 1 and len(done.json()["version_failed"]) == 1  # the file with no album is said, not a crash
    with Library.for_settings(settings, readonly=True) as lib:
        new = lib.get_file(a)["album_id"]
        assert new != first and lib.get_album(new)["title"] == "Fort Navajo (Noir et blanc)"  # its own album, named by the version
        assert lib.get_album(first)["title"] == "Fort Navajo"  # the first one is as it was


def test_the_form_of_one_album_shows_every_field_and_counts_the_files_that_share_it(shelf):
    settings, book, a, b = shelf
    web = client(settings)
    ids = ids_of(web, folder="Series/Blueberry")["ids"]
    one = web.post("/api/browse/bulk/form", json={"file_ids": ids[:1]}).json()
    keys = [f["key"] for f in one["fields"]]
    assert {"title", "isbn", "pages", "month", "day"} <= set(keys) and "volume" not in keys and "shared_with" in one
    many = web.post("/api/browse/bulk/form", json={"file_ids": ids}).json()
    assert "isbn" not in [f["key"] for f in many["fields"]]  # a value on many albums would be a mistake


def wait_for_checks(web):
    import time

    for _ in range(100):
        got = web.get("/api/browse/tree").json()
        if not got["checking"]:
            return got
        time.sleep(0.05)
    raise AssertionError("the folders to check were not worked out")


def find_node(node, path):
    if node["path"] == path and not node["group"]:
        return node
    for child in node["children"]:
        found = find_node(child, path)
        if found:
            return found
    return None


def test_a_folder_holding_two_series_is_marked_to_check_with_its_reason_and_can_be_said_fine(shelf, monkeypatch):
    from api.test_web_features import HEADERS, client as make_client
    from bdnex.api.browse_api import CheckCache

    monkeypatch.setattr(CheckCache, "MIN_GAP", 0.0)  # (the wait between two answers is tested on its own: here the next one is wanted at once)

    settings, book, a, b = shelf
    with Library.for_settings(settings) as lib:
        one = lib.add_album(AlbumInfo("bedetheque", "51", "Un", series=SeriesInfo("bedetheque", "s-x", "Série X"), volume=1))
        two = lib.add_album(AlbumInfo("bedetheque", "52", "Deux", series=SeriesInfo("bedetheque", "s-y", "Série Y"), volume=1))
        folder = f"{settings.collection_path}/Mixed"
        os.makedirs(folder)
        for name, album in (("x1.cbz", one), ("y1.cbz", two)):
            open(f"{folder}/{name}", "wb").write(b"x")
            lib.add_file(f"{folder}/{name}", album)
    web = make_client(settings, allow_changes=True)
    first = web.get("/api/browse/tree").json()
    assert "checking" in first  # answered at once; the destinations are worked out in the background
    got = wait_for_checks(web)
    node = find_node(got, "Mixed")
    assert node["check"].startswith("2 series names") and node["series"] == ["Série X", "Série Y"] and node["fine"] is False
    assert got["to_check"] == 1 and node["below_check"] == 1 and find_node(got, "Series/Blueberry")["check"] == ""
    assert web.get("/api/overview").json()["to_check"] == 1
    assert make_client(settings).post("/api/browse/folder-fine", json={"folder": "Mixed", "fine": True}, headers=HEADERS).status_code == 403
    assert web.post("/api/browse/folder-fine", json={"folder": "Mixed", "fine": True}, headers=HEADERS).json() == {"folder": "Mixed", "fine": True}
    after = wait_for_checks(web)
    assert find_node(after, "Mixed")["fine"] is True and after["to_check"] == 0  # still marked, no longer counted
    assert web.get("/api/overview").json()["to_check"] == 0


def test_a_version_name_can_be_remembered_listed_in_the_forms_and_forgotten(shelf):
    from api.test_web_features import HEADERS, client as make_client

    settings, book, a, b = shelf
    web = make_client(settings, allow_changes=True)
    ids = [web.get("/api/browse/files", params={"folder": "Series/Blueberry"}).json()["items"][0]["file_id"]]
    form = web.post("/api/browse/bulk/form", json={"file_ids": ids}).json()
    assert "Autres couleurs" in form["version_labels"] and form["version_labels_remembered"] == []  # the default list has colours now
    assert make_client(settings).post("/api/version-labels", json={"name": "Édition 2012"}, headers=HEADERS).status_code == 403
    assert web.post("/api/version-labels", json={"name": "   "}, headers=HEADERS).status_code == 400
    got = web.post("/api/version-labels", json={"name": "Édition 2012"}, headers=HEADERS).json()
    assert got["added"] is True and got["labels"][-1] == "Édition 2012" and got["remembered"] == ["Édition 2012"]
    assert web.post("/api/version-labels", json={"name": "édition 2012"}, headers=HEADERS).json()["added"] is False
    again = web.post("/api/browse/bulk/form", json={"file_ids": ids}).json()
    assert again["version_labels"][-1] == "Édition 2012" and again["version_labels_remembered"] == ["Édition 2012"]
    assert web.get("/api/dupes").json()["version_labels_remembered"] == ["Édition 2012"]
    assert web.post("/api/version-labels/forget", json={"name": "Édition 2012"}, headers=HEADERS).json()["forgotten"] is True
    assert web.post("/api/version-labels/forget", json={"name": "Dossier"}, headers=HEADERS).json()["forgotten"] is False


def test_a_series_page_plan_lets_each_file_be_given_any_album_by_hand_even_when_the_guard_matched_none():
    """Files numbered like a magazine's issues (up to 89) against a page of 15 volumes: nothing is matched by number, but every album of the page is a choice."""
    from bdnex.api import link_api
    from bdnex.importer.bedetheque import Candidate
    from bdnex.importer.folders import SeriesProposal

    albums = [Candidate(str(n), f"https://www.bedetheque.com/BD-Cahiers-Tome-{n}-{n}.html", "Cahiers", n) for n in range(1, 4)]
    found = SeriesProposal("Cahiers", "1", albums=albums, warning="Cahiers: these look like chapters, not volumes, so no file is matched by its number.")
    files = [{"file_id": 1, "name": "Cahiers - 084.cbz", "path": "/x/Cahiers - 084.cbz"}]
    plan = link_api.series_plan(files, found)
    assert plan["rows"][0]["target"] is None and "chapters" in plan["note"]
    assert [c["id"] for c in plan["choices"]] == [a.url for a in albums]  # the page's select offers every album


def test_a_files_card_says_what_it_is_linked_to_from_both_sides(shelf, make_cbz):
    from api.test_web_features import client as make_client

    settings, book, a, b = shelf
    web = make_client(settings)
    with Library.for_settings(settings) as lib:
        album = lib.get_file(a)["album_id"]
        extra = make_cbz("Blueberry - T01 scan.cbz", pages=5, directory=os.path.dirname(a))
        lib.add_file(extra, album)
        lib.set_file_fields(extra, spare=1)  # a spare version of the same album
        ids = {"main": lib.get_file(a)["id"], "spare": lib.get_file(extra)["id"], "alone": lib.get_file(b)["id"]}
    main = web.get(f"/api/browse/file/{ids['main']}").json()["same_album"]
    assert [(f["name"], f["spare"], f["current"]) for f in main["files"]] == [("Blueberry - T01.cbz", False, True), ("Blueberry - T01 scan.cbz", True, False)]
    assert main["album"]["id"] == album and main["files"][1]["folder"] == "Series/Blueberry" and main["files"][1]["file_id"] == ids["spare"]  # what "Open" needs
    spare = web.get(f"/api/browse/file/{ids['spare']}").json()["same_album"]
    assert [f["current"] for f in spare["files"]] == [False, True]  # the way back, from the spare file
    assert web.get(f"/api/browse/file/{ids['alone']}").json()["same_album"]["files"][0]["current"] is True  # alone: the page shows nothing (no other file, no link)


# ------------------------------------------------------------------ the folders to check are not worked out afresh at every commit
def test_the_folders_to_check_wait_after_the_last_answer_in_proportion_to_its_cost_and_the_front_page_never_asks(tmp_path):
    from bdnex.api.browse_api import CheckCache
    from bdnex.config import build_settings

    settings = build_settings({"config_version": 2, "collection_path": str(tmp_path / "c"), "library": str(tmp_path / "lib.sqlite")})[0]
    now, worked = [1000.0], []
    cache = CheckCache(clock=lambda: now[0])

    def work(_settings, stamp):  # (what it works out is tested elsewhere: here only when it is asked to)
        worked.append(stamp)
        cache.known, cache.stamp, cache.running, cache.finished = True, stamp, False, now[0]

    cache.work = work
    library = tmp_path / "lib.sqlite"
    library.write_bytes(b"1")
    cache.get(settings, wait=True)
    assert len(worked) == 1 and cache.get(settings)[1] is True  # nothing changed since: the answer stands
    library.write_bytes(b"22")  # an import commits
    now[0] += 2
    assert cache.get(settings)[1] is False and len(worked) == 1  # two seconds later: the last answer is served, nothing is started
    now[0] += 10
    assert cache.get(settings, refresh=False)[1] is False and len(worked) == 1  # the front page never asks for a new one
    cache.took = 20.0  # a slow host: the last answer cost 20 s, so the next waits four times as long
    now[0] += 60
    assert cache.get(settings)[1] is False and len(worked) == 1
    now[0] += 30  # 90 s since the last one ended: over 4 x 20
    cache.get(settings, wait=True)  # the Library tree, after the wait
    assert len(worked) == 2 and cache.get(settings)[1] is True


def test_the_front_page_asks_for_the_first_answer_but_never_for_another(tmp_path):
    from bdnex.api.browse_api import CheckCache
    from bdnex.config import build_settings

    settings = build_settings({"config_version": 2, "collection_path": str(tmp_path / "c"), "library": str(tmp_path / "lib.sqlite")})[0]
    cache, worked = CheckCache(), []
    cache.work = lambda s, stamp: (worked.append(stamp), setattr(cache, "running", False))
    (tmp_path / "lib.sqlite").write_bytes(b"1")
    cache.get(settings, refresh=False)  # nothing is known yet: this one starts (in its own thread)
    import threading

    for thread in threading.enumerate():
        if thread.name == "bdnex-to-check":
            thread.join(2)
    assert len(worked) == 1


def test_every_row_of_the_library_says_the_kind_of_its_file_so_the_page_can_badge_it(shelf):
    # (cbz / cbr / pdf are told apart at a glance by a coloured badge: the page needs the format of each row)
    settings = shelf[0]
    got = client(settings).get("/api/browse/files").json()["items"]
    assert got and all(row["format"] in ("cbz", "cbr", "pdf") for row in got)


def test_one_file_with_no_album_can_be_given_a_title_as_a_one_shot(shelf, make_cbz):
    # (after an unlink, with nothing online: the form had no title box for it, so a one-shot could not be named)
    settings, book, a, b = shelf
    loose = make_cbz("Mon album.cbz", pages=2, directory=str(settings.collection_path))
    with Library.for_settings(settings) as lib:
        lib.add_file(loose)
        fid = lib.get_file(loose)["id"]
    web = client(settings, allow_changes=True)
    form = web.post("/api/browse/bulk/form", json={"file_ids": [fid]}).json()
    assert "title" in {f["key"] for f in form["fields"]} and form["kind"] is None
    two = web.post("/api/browse/bulk/form", json={"file_ids": [fid, ids_of(web, folder="Series/Blueberry")["ids"][0]]}).json()
    assert "title" not in {f["key"] for f in two["fields"]}  # (one title for different books would be a mistake)
    done = web.post("/api/browse/bulk", json={"file_ids": [fid], "values": {"title": "Mon album"}, "kind": "oneshot"}, headers={"X-Requested-With": "bdnex"})
    assert done.status_code == 200 and done.json()["created"] == 1
    with Library.for_settings(settings, readonly=True) as lib:
        assert lib.get_album(lib.get_file(loose)["album_id"])["title"] == "Mon album"


def test_the_tree_and_the_overview_are_kept_until_the_library_changes(env, monkeypatch):
    """The front page asks for both every couple of seconds while a task runs: each answer reads every file, so it is kept until something is written."""
    import time

    from api.test_web_features import client
    from bdnex.api import browse_api
    from bdnex.library import Library

    settings, book, album = env
    path = str(settings.library_path)

    def age():  # the library file as it is when nothing has touched it for a while
        for suffix in ("", "-wal"):
            if os.path.exists(path + suffix):
                old = time.time() - 60
                os.utime(path + suffix, (old, old))

    built = []
    real = browse_api.tree
    monkeypatch.setattr(browse_api, "tree", lambda *a, **k: built.append(1) or real(*a, **k))
    monkeypatch.setattr(browse_api, "ANSWERS", browse_api.StampCache())
    web = client(settings)

    web.get("/api/browse/tree")
    web.get("/api/browse/tree")
    assert len(built) == 2  # the file was written a moment ago: not trusted yet

    age()
    first = web.get("/api/browse/tree").json()
    assert len(built) == 3
    assert web.get("/api/browse/tree").json() == first and len(built) == 3  # kept

    kept = web.get("/api/overview").json()
    with Library.for_settings(settings) as lib:
        lib.set_meta("something", "new")
    age()
    after = web.get("/api/overview").json()
    assert after["files"] == kept["files"] and web.get("/api/browse/tree").json() and len(built) == 4  # written: worked out again
    assert web.get("/api/overview").json()["busy"] is False  # what is not about the library is never kept


def test_a_letter_with_a_thousand_folders_lists_its_files(env, make_cbz):
    """The letter L of the one-shots is every `L'`, `La` and `Le`: SQLite refuses a condition of a thousand ORs ("Expression tree is too large"),
    and the page then kept showing the files of the folder chosen before."""
    from bdnex.library import folders

    settings, book, album = env
    comics = str(settings.collection_path)
    source = make_cbz("one.cbz", pages=2)
    with Library.for_settings(settings) as lib:
        for n in range(1100):
            folder = f"{comics}/OneShot/L{n:04d}"
            os.makedirs(folder)
            os.link(source, f"{folder}/a.cbz")
            lib.add_file(f"{folder}/a.cbz", None)
        os.makedirs(f"{comics}/OneShot/Mars")
        os.link(source, f"{comics}/OneShot/Mars/b.cbz")
        lib.add_file(f"{comics}/OneShot/Mars/b.cbz", None)
        os.makedirs(f"{comics}/Manga/Death Note")
        os.link(source, f"{comics}/Manga/Death Note/c.cbz")
        lib.add_file(f"{comics}/Manga/Death Note/c.cbz", None)
    web = client(settings)
    got = web.get("/api/browse/files", params={"folder": f"OneShot{folders.GROUP_SEP}L", "limit": 1}).json()
    assert got["count"] == 1100  # (the album of the fixture and the other files are not in it)
    chosen = web.get("/api/browse/files", params={"folder": [f"OneShot{folders.GROUP_SEP}L", "OneShot/L0001", "Manga/Death Note"], "limit": 1}).json()
    assert chosen["count"] == 1101  # a folder inside the group, chosen too, is counted once; another folder adds its own file


def test_many_folders_select_the_same_files_as_a_few(env):
    import sqlite3

    from bdnex.library import browse

    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE files (id INTEGER PRIMARY KEY, path TEXT)")
    paths = [f"S/{name}/{n}.cbz" for name in ("a", "ab", "b", "b/c") for n in range(3)] + ["S/b.cbz", "T/a/x.cbz", "S/a/deep/er/y.cbz"]
    conn.executemany("INSERT INTO files(path) VALUES (?)", [(p,) for p in paths])

    def chosen(folders, many):
        browse.ALTERNATIVES = 0 if many else 50
        params: list = []
        where = browse._in_folders(conn, folders, params)
        return sorted(r[0] for r in conn.execute(f"SELECT f.path FROM files f WHERE {where}", params))

    try:
        for folders in (["S/a"], ["S/a", "S/b"], ["S/a", "S/a/deep", "S/b/c"], ["S/b", "S/b/c"], ["T/a", "S/ab"], ["S/zzz"]):
            assert chosen(folders, many=True) == chosen(folders, many=False), folders
    finally:
        browse.ALTERNATIVES = 50


def test_the_background_look_at_the_folders_waits_while_a_task_runs(env, monkeypatch):
    """It is pure Python and takes the interpreter from the page and from the task (the link dialog took seconds while an import ran): the first tree
    after the task asks for it."""
    import threading

    from api.test_web_features import client
    from bdnex.api import browse_api, jobs

    settings, book, album = env
    asked = []
    real = browse_api.CHECKS.get
    monkeypatch.setattr(browse_api.CHECKS, "get", lambda settings_, wait=False, refresh=True: asked.append(refresh) or real(settings_, wait, refresh))
    release = threading.Event()
    monkeypatch.setitem(jobs.SPECS, "slow", jobs.Spec("slow", False, lambda options, settings_: (lambda out: release.wait(5) and 0, [])))
    web = client(settings, allow_changes=True)
    web.get("/api/browse/tree")
    assert asked == [True]  # nothing runs: the look may start
    web.post("/api/jobs", json={"command": "slow"})
    asked.clear()
    web.get("/api/browse/tree")
    assert asked == [False]  # a task runs: the last answer will do
    release.set()
    import time

    for _ in range(100):
        if not web.get("/api/overview").json()["busy"]:
            break
        time.sleep(0.05)
    asked.clear()
    web.get("/api/browse/tree")
    assert asked == [True]


def test_the_facts_of_the_known_albums_are_read_once_until_the_library_file_changes(env, monkeypatch):
    import os
    import time

    from bdnex.importer.bedetheque import bedetheque
    from bdnex.library import Library

    settings, book, album = env
    path = str(settings.library_path)
    calls = []
    real = Library.known_facts
    monkeypatch.setattr(Library, "known_facts", lambda self, source: calls.append(source) or real(self, source))
    bedetheque._FACTS.clear()

    def age():
        old = time.time() - 60
        for suffix in ("", "-wal"):
            if os.path.exists(path + suffix):
                os.utime(path + suffix, (old, old))

    with Library.for_settings(settings, readonly=True) as lib:
        bedetheque._kept_facts(lib)
        bedetheque._kept_facts(lib)
    assert len(calls) == 2  # the file was written a moment ago: nothing is kept yet
    age()
    with Library.for_settings(settings, readonly=True) as lib:
        bedetheque._kept_facts(lib)
        bedetheque._kept_facts(lib)
    with Library.for_settings(settings, readonly=True) as lib:  # (another connection, the same file)
        bedetheque._kept_facts(lib)
    assert len(calls) == 3  # read once, then kept
    with Library.for_settings(settings) as lib:
        lib.set_meta("something", "new")
    age()
    with Library.for_settings(settings, readonly=True) as lib:
        bedetheque._kept_facts(lib)
    assert len(calls) == 4  # written: read again


def test_a_search_of_the_albums_lists_the_files_of_the_albums_it_finds(shelf):
    """The Albums page is the Library with a search: the same words as `bdnex ls`, combined with folders and filters, and the ids to tick."""
    settings, book, a, b = shelf
    web = client(settings)
    got = web.get("/api/browse/files", params={"q": "series:blueberry volume:2"}).json()
    assert got["count"] == 1 and names(got) == ["Blueberry - T02.cbz"]
    both = web.get("/api/browse/files", params={"q": "series:blueberry"}).json()
    assert both["count"] == 2
    assert web.get("/api/browse/files", params={"q": "series:blueberry", "facet": "Colour:red"}).json()["count"] <= 2
    assert web.get("/api/browse/files", params={"q": "series:blueberry", "folder": "Manga"}).json()["count"] == 0  # (a search narrows a folder)
    ids = web.get("/api/browse/ids", params={"q": "series:blueberry volume:1"}).json()
    assert ids["count"] == 1 and len(ids["ids"]) == 1 and not ids["truncated"] and ids["ids"][0] != got["items"][0]["file_id"]  # (the first volume, not the second)
    assert web.get("/api/browse/files", params={"q": "series:nothingatall"}).json()["count"] == 0
    assert web.get("/api/browse/files", params={"q": "  "}).json()["count"] == 3  # (an empty search is no search)


def test_a_search_that_cannot_be_read_is_a_400_not_a_crash(shelf):
    settings, book, a, b = shelf
    web = client(settings)
    assert web.get("/api/browse/files", params={"q": '"series:blue'}).status_code == 400
    assert web.get("/api/browse/files", params={"q": "year:abc..def"}).status_code == 400
    assert web.get("/api/browse/ids", params={"q": '"open'}).status_code == 400


def test_an_apostrophe_inside_a_word_is_a_letter_in_the_library_search(shelf):
    settings, book, a, b = shelf
    web = client(settings)
    for q in ("bout d'homme", "l'oiseau du temps", "d'homme series:blueberry"):
        assert web.get("/api/browse/files", params={"q": q}).status_code == 200, q
        assert web.get("/api/browse/ids", params={"q": q}).status_code == 200, q
    assert web.get("/api/browse/files", params={"q": "'open"}).status_code == 400  # a quote at the start of a word still has to close


@pytest.mark.parametrize("folder", ["", "Series", "Series/Blueberry", "Series/Giroud-Louis/Giroud-Louis la Guigne - 1997"])
def test_the_folder_of_a_file_is_the_one_the_tree_knows_however_deep(shelf, make_cbz, folder):
    # the card's folder link: the last two folders of the path only (what the terminal's table shows) listed nothing for a deeper file
    settings, book, a, b = shelf
    directory = os.path.join(str(settings.collection_path), folder)
    os.makedirs(directory, exist_ok=True)
    path = make_cbz("La Guigne.cbz", pages=2, directory=directory)
    with Library.for_settings(settings) as lib:
        lib.add_file(path, None)
    web = client(settings)
    item = next(i for i in web.get("/api/browse/files", params={"folder": "", "limit": 100}).json()["items"] if i["name"] == "La Guigne.cbz")
    assert item["folder"] == folder
    assert "La Guigne.cbz" in names(web.get("/api/browse/files", params={"folder": item["folder"], "limit": 100}).json())


def test_a_damaged_archive_is_marked_in_the_list_and_on_its_card(shelf):
    settings, book, a, b = shelf
    with Library.for_settings(settings) as lib:
        lib.conn.execute("UPDATE files SET corrupted = 1 WHERE path = ?", (lib._store(a),))
        lib.conn.commit()
        damaged_id = lib.get_file(a)["id"]
        fine_id = lib.get_file(b)["id"]
    web = client(settings)
    by = {item["name"]: item for item in web.get("/api/browse/files", params={"folder": "Series/Blueberry"}).json()["items"]}
    assert by["Blueberry - T01.cbz"]["corrupted"] is True and by["Blueberry - T02.cbz"]["corrupted"] is False
    assert web.get(f"/api/browse/file/{damaged_id}").json()["file"]["corrupted"] is True
    assert web.get(f"/api/browse/file/{fine_id}").json()["file"]["corrupted"] is False
    assert [i["name"] for i in web.get("/api/browse/files", params={"facet": "Other:damaged"}).json()["items"]] == ["Blueberry - T01.cbz"]  # (the filter already existed)


def test_every_view_that_draws_a_file_draws_the_damaged_mark():
    """The page has no test runner for its scripts: the mark is checked where it is drawn (a view that forgot it would show a damaged file as fine)."""
    static = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "bdnex", "api", "static")
    library = open(os.path.join(static, "library.js"), encoding="utf-8").read()
    assert library.count("item.corrupted ? brokenMark()") == 3  # the large icons' pair, the icon grid, the list
    assert 'item.corrupted ? el("p", { class: "broken-note" }' in library  # the card
    assert "brokenMark()" in open(os.path.join(static, "dupes.js"), encoding="utf-8").read()
    assert "const brokenMark = " in open(os.path.join(static, "app.js"), encoding="utf-8").read()  # (the one mark the views above and the imports page draw)


def test_the_categories_in_use_are_listed_with_their_albums_most_used_first(shelf):
    settings, book, a, b = shelf
    web = client(settings, allow_changes=True)
    assert web.get("/api/categories").json() == {"categories": []}  # none set yet: the box offers only "Add"
    with Library.for_settings(settings) as lib:
        ids = [lib.get_file(p)["album_id"] for p in (a, b)]
    assert web.post("/api/browse/bulk", json={"file_ids": [lib_id for lib_id in _file_ids(settings, (a, b))], "values": {"category": "Manga"}, "kind": None,
                                              "volumes": {}, "specials": {}, "restore": []}, headers={"X-Requested-With": "bdnex"}).status_code == 200
    with Library.for_settings(settings) as lib:
        lib.conn.execute("UPDATE albums SET category = 'manga' WHERE id = ?", (ids[1],))  # (a second spelling: both are listed, so the page can warn)
        lib.conn.commit()
    got = web.get("/api/categories").json()["categories"]
    assert sorted((c["value"], c["albums"]) for c in got) == [("Manga", 1), ("manga", 1)]
    with Library.for_settings(settings) as lib:
        lib.conn.execute("UPDATE albums SET category = 'Manga' WHERE id = ?", (ids[1],))
        lib.conn.commit()
    assert web.get("/api/categories").json()["categories"] == [{"value": "Manga", "albums": 2}]  # most used first, an empty one is not a category


def _file_ids(settings, paths):
    with Library.for_settings(settings, readonly=True) as lib:
        return [lib.get_file(p)["id"] for p in paths]


def test_the_search_box_suggests_series_albums_and_people_from_what_is_typed(shelf):
    settings, book, a, b = shelf
    web = client(settings)
    got = web.get("/api/suggest", params={"q": "blueb"}).json()
    assert set(got) == {"series", "albums", "people"}
    assert any("lueberry" in x["label"] for x in got["series"] + got["albums"])
    assert web.get("/api/suggest", params={"q": "b"}).json() == {"series": [], "albums": [], "people": []}  # one letter matches thousands
    assert web.get("/api/suggest", params={"q": "bout d'homme"}).status_code == 200  # an apostrophe is a letter
    assert web.get("/api/suggest", params={"q": "zzzzqq"}).json() == {"series": [], "albums": [], "people": []}  # (no noise when nothing looks like it)


def test_big_answers_are_compressed_for_a_browser_that_accepts_it(shelf):
    settings, book, a, b = shelf
    web = client(settings)
    plain = web.get("/static/app.js", headers={"Accept-Encoding": "identity"})
    assert "content-encoding" not in plain.headers
    packed = web.get("/static/app.js", headers={"Accept-Encoding": "gzip"})
    assert packed.headers["content-encoding"] == "gzip" and packed.content == plain.content  # (the client undoes it)
    assert packed.num_bytes_downloaded < len(plain.content) / 2  # (what crossed the network)
    assert web.get("/healthz", headers={"Accept-Encoding": "gzip"}).json() == web.get("/healthz", headers={"Accept-Encoding": "identity"}).json()  # (an API answer reads the same)
    book_file = web.get("/api/browse/files").json()["items"][0]["file_id"]
    sent = web.get(f"/api/files/{book_file}/download", headers={"Accept-Encoding": "gzip"})
    assert sent.status_code == 200 and "content-encoding" not in sent.headers  # (a comic file is already compressed, and a reader wants its size)
    tree = web.get("/api/browse/tree", headers={"Accept-Encoding": "gzip"})
    assert tree.status_code == 200 and tree.json()["total"] == 3


def test_the_suggestions_mark_an_album_with_no_file_as_missing(shelf):
    """An album the library knows (wishlist, a page read) but holds no file of is flagged, so the drop-down can show it is not in the collection."""
    from bdnex.library import AlbumInfo, SeriesInfo

    settings, book, a, b = shelf
    with Library.for_settings(settings) as lib:
        lib.add_album(AlbumInfo("bedetheque", "7777", "Le Grimoire Absent", series=SeriesInfo("bedetheque", "8888", "Grimoire"), volume=2))
    from bdnex.api import suggest_api

    suggest_api.KEEPERS.clear()
    got = client(settings).get("/api/suggest", params={"q": "grimoire absent"}).json()
    (hit,) = [a for a in got["albums"] if a["label"] == "Le Grimoire Absent"]
    assert hit["missing"] is True
    with Library.for_settings(settings, readonly=True) as lib:
        title = lib.get_file(a)["album_id"] and lib.conn.execute("SELECT title FROM albums WHERE id = ?", (lib.get_file(a)["album_id"],)).fetchone()[0]
    kept = [x for x in client(settings).get("/api/suggest", params={"q": title}).json()["albums"] if x["label"] == title]
    assert kept and not any(x.get("missing") for x in kept)  # albums with a file are not flagged
