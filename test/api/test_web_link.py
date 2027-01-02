"""Choosing the album of a file on the page: the album list search, the plan and the link of an address, a series, Comic Vine."""

import time
import types

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from api.test_web_more import FILE, HEADERS, client, env, wait  # noqa: E402,F401
from bdnex.api import link_api  # noqa: E402
from bdnex.importer import comicvine, registry  # noqa: E402
from bdnex.library import AlbumInfo, Library, SeriesInfo  # noqa: E402
from bdnex.library import review_batch as batch  # noqa: E402

NAINS = "https://www.bedetheque.com/BD-Nains-Tome-1-Redwin-de-la-Forge-245127.html"


@pytest.fixture(autouse=True)
def fresh_list():
    link_api._index.update(key=None, list=None)


def file_id(settings, path):
    with Library.for_settings(settings, readonly=True) as lib:
        return lib.get_file(path)["id"]


def test_the_album_list_is_searched_offline(env):
    settings, path, _ = env
    web = client(settings)
    resp = web.get("/api/albumlist/search", params={"q": "nains redwin"})
    assert resp.status_code == 200, resp.text
    found = resp.json()
    assert found["items"] and any(i["url"] == NAINS for i in found["items"])
    top = found["items"][0]
    assert top["label"] and top["id"] == top["url"]
    assert web.get("/api/albumlist/search", params={"q": ""}).status_code == 422


def test_the_likely_albums_of_a_file_come_with_their_evidence(env):
    settings, path, _ = env
    web = client(settings)
    got = web.get("/api/browse/candidates", params={"file_id": file_id(settings, path)}).json()
    assert got["items"] and "why_score" in got["items"][0] and "verdict" in got["items"][0]
    assert web.get("/api/browse/candidates", params={"file_id": 9999}).status_code == 404


def test_planning_an_address_shows_the_album_and_changes_nothing(env):
    settings, path, album = env
    web = client(settings, allow_changes=True)
    fid = file_id(settings, path)
    plan = web.post("/api/browse/link/plan", json={"file_ids": [fid], "text": NAINS}, headers=HEADERS)
    assert plan.status_code == 200, plan.text
    body = plan.json()
    assert body["source"] == "bedetheque" and body["rows"][0]["target"]["id"] == NAINS and "Nains" in body["rows"][0]["target"]["label"]
    with Library.for_settings(settings, readonly=True) as lib:
        assert lib.get_file(path)["album_id"] == album  # still the old album


def test_a_wrong_address_or_several_files_for_one_album_is_said(env):
    settings, path, _ = env
    web = client(settings, allow_changes=True)
    fid = file_id(settings, path)
    bad = web.post("/api/browse/link/plan", json={"file_ids": [fid], "text": "https://www.bedetheque.com/BD-Nope-Tome-1-9999999999.html"}, headers=HEADERS)
    assert bad.status_code in (200, 409)  # an address the list does not have is accepted (the person is looking at the page)
    two = web.post("/api/browse/link/plan", json={"file_ids": [fid, fid + 1], "text": NAINS}, headers=HEADERS)
    assert two.status_code in (404, 409)


def test_an_album_for_several_files_gives_the_albums_of_its_series(env, monkeypatch, make_cbz):
    settings, path, album = env
    web = client(settings, allow_changes=True)
    second = make_cbz("Nains - T02 - Ulrog.cbz", pages=2, directory=str(settings.collection_path))
    with Library.for_settings(settings) as lib:
        lib.add_file(second)
    one = types.SimpleNamespace(volume=1, url=NAINS, source_id="245127", name="Redwin")
    two = types.SimpleNamespace(volume=2, url="https://www.bedetheque.com/BD-Nains-Tome-2-Ulrog-245128.html", source_id="245128", name="Ulrog")
    found = types.SimpleNamespace(name="Nains", warning="", albums=[one, two], mapping={path: one, second: two})
    monkeypatch.setattr(batch, "propose_for_series", lambda source, candidate, paths: found)
    ids = [file_id(settings, path), file_id(settings, second)]
    plan = web.post("/api/browse/link/plan", json={"file_ids": ids, "text": NAINS}, headers=HEADERS)
    assert plan.status_code == 200, plan.text
    assert {r["file_id"]: r["target"]["id"] for r in plan.json()["rows"]} == {ids[0]: NAINS, ids[1]: two.url}
    assert "one album and you ticked 2 files" in plan.json()["note"]
    with Library.for_settings(settings, readonly=True) as lib:
        assert lib.get_file(path)["album_id"] == album  # a plan: nothing linked yet
    monkeypatch.setattr(batch, "propose_for_series", lambda source, candidate, paths: None)
    none = web.post("/api/browse/link/plan", json={"file_ids": ids, "text": NAINS}, headers=HEADERS)
    assert none.status_code == 409 and "could not be paired" in none.json()["detail"]


def test_applying_links_the_file_at_once_and_a_task_reads_the_page(env):
    settings, path, album = env
    web = client(settings, allow_changes=True)
    fid = file_id(settings, path)
    done = web.post("/api/browse/link/apply", json={"source": "bedetheque", "links": [{"file_id": fid, "target": NAINS}], "fetch": False}, headers=HEADERS)
    assert done.status_code == 200, done.text
    assert done.json()["linked"] == 1 and done.json()["job"] is None
    with Library.for_settings(settings, readonly=True) as lib:
        linked = lib.get_album(lib.get_file(path)["album_id"])
        assert linked["url"] == NAINS and linked["id"] != album
        assert (lib.get_file(path)["review"] or None) is None  # the doubt went with the old link


def test_a_series_page_links_each_file_by_its_volume(env, monkeypatch, make_cbz):
    settings, path, _ = env
    web = client(settings, allow_changes=True)
    second = make_cbz("Nains - T02 - Ulrog.cbz", pages=2, directory=str(settings.collection_path))
    with Library.for_settings(settings) as lib:
        lib.add_file(second)
    ids = [file_id(settings, path), file_id(settings, second)]
    one = types.SimpleNamespace(volume=1, url=NAINS, source_id="245127")
    two = types.SimpleNamespace(volume=2, url="https://www.bedetheque.com/BD-Nains-Tome-2-Ulrog-245128.html", source_id="245128")
    monkeypatch.setattr(batch, "read_series_address", lambda s, address: ("47467", "Nains", [one, two]))
    plan = web.post("/api/browse/link/plan", json={"file_ids": ids, "text": "https://www.bedetheque.com/serie-47467-BD-Nains.html"}, headers=HEADERS)
    assert plan.status_code == 200, plan.text
    rows = {r["name"]: r["target"] for r in plan.json()["rows"]}
    assert rows[FILE]["id"] == NAINS and rows["Nains - T02 - Ulrog.cbz"]["id"] == two.url
    assert "2 of 2" in plan.json()["note"]


def test_files_that_find_no_volume_are_told_so_and_can_still_be_matched_by_hand(env, monkeypatch, make_cbz):
    """A second cycle numbered 1 to 5 on the site, 6 to 10 in the file names: it used to be a 409, with no way to say which file is which."""
    settings, path, _ = env
    web = client(settings, allow_changes=True)
    second = make_cbz("Nains - T02 - Ulrog.cbz", pages=2, directory=str(settings.collection_path))
    with Library.for_settings(settings) as lib:
        lib.add_file(second)
    other = types.SimpleNamespace(volume=9, url=NAINS, source_id="1", name="Autre 9")
    monkeypatch.setattr(batch, "read_series_address", lambda s, address: ("1", "Autre série", [other]))
    ids = [file_id(settings, path), file_id(settings, second)]
    plan = web.post("/api/browse/link/plan", json={"file_ids": ids, "text": "https://www.bedetheque.com/serie-1-BD-Autre.html"}, headers=HEADERS)
    assert plan.status_code == 200, plan.text
    body = plan.json()
    assert [r["target"] for r in body["rows"]] == [None, None]  # nothing is guessed
    assert [c["id"] for c in body["choices"]] == [NAINS]
    assert "ask for 1 and 2" in body["note"] and "pick the album of each file yourself" in body["note"] and "Edit the 2 ticked" in body["note"]


def test_a_series_page_with_no_album_at_all_is_refused_in_words(env, monkeypatch):
    settings, path, _ = env
    web = client(settings, allow_changes=True)
    monkeypatch.setattr(batch, "read_series_address", lambda s, address: ("1", "Autre série", []))
    plan = web.post("/api/browse/link/plan", json={"file_ids": [file_id(settings, path)], "text": "https://www.bedetheque.com/serie-1-BD-Autre.html"}, headers=HEADERS)
    assert plan.status_code == 409 and "Autre série" in plan.json()["detail"]


def test_comicvine_without_a_key_says_what_to_put(env, monkeypatch):
    settings, path, _ = env
    monkeypatch.delenv("BDNEX_COMICVINE_API_KEY", raising=False)
    web = client(settings, allow_changes=True)
    got = web.get("/api/browse/sources/search", params={"source": "comicvine", "q": "batman"})
    assert got.status_code == 409 and "comicvine.api_key" in got.json()["detail"]
    listed = {s["name"]: s for s in web.get("/api/browse/sources").json()["items"]}
    assert list(listed)[0] == "bedetheque" and "comicvine.api_key" in listed["comicvine"]["missing"] and not listed["bdtheque"]["missing"]
    plan = web.post("/api/browse/link/plan", json={"file_ids": [file_id(settings, path)], "text": "https://comicvine.gamespot.com/x/4050-1234/"}, headers=HEADERS)
    assert plan.status_code == 409 and "comicvine.api_key" in plan.json()["detail"]
    monkeypatch.setenv("BDNEX_COMICVINE_API_KEY", "k")
    assert not {s["name"]: s for s in web.get("/api/browse/sources").json()["items"]}["comicvine"]["missing"]


def test_a_comicvine_volume_is_planned_with_its_issues_and_linked_one_by_one(env, monkeypatch):
    settings, path, _ = env
    web = client(settings, allow_changes=True)
    issue = lambda n, i: types.SimpleNamespace(id=i, number=str(n), name=f"Issue {n}")  # noqa: E731
    volume = types.SimpleNamespace(name="Batman", issues=[issue(1, 111), issue(2, 222)])
    monkeypatch.setattr(comicvine, "read_volume", lambda s, text, paths: comicvine.VolumeAnswer("Batman", volume, {paths[0]: volume.issues[0]}, []))
    fid = file_id(settings, path)
    plan = web.post("/api/browse/link/plan", json={"file_ids": [fid], "text": "https://comicvine.gamespot.com/batman/4050-1234/"}, headers=HEADERS).json()
    assert plan["source"] == "comicvine" and plan["rows"][0]["target"]["id"] == "111" and [c["id"] for c in plan["choices"]] == ["111", "222"]
    assert "200 requests" in plan["note"]
    from bdnex.library.models import AlbumInfo, SeriesInfo

    monkeypatch.setattr(comicvine, "read_issue", lambda s, text: AlbumInfo("comicvine", "111", "Year One", series=SeriesInfo("comicvine", "1234", "Batman"), volume=1, language="en"))
    monkeypatch.setattr(comicvine, "fetch_cover", lambda s, info: None)
    done = web.post("/api/browse/link/apply", json={"source": "comicvine", "links": [{"file_id": fid, "target": "111"}]}, headers=HEADERS)
    assert done.status_code == 200, done.text
    with Library.for_settings(settings, readonly=True) as lib:
        assert lib.get_album(lib.get_file(path)["album_id"])["source"] == "comicvine"


PLUGIN = """
from bdnex.importer.source import Hit, Offer, Proposal
from bdnex.library import AlbumInfo

class Shop:
    name = title = "shop"
    def __init__(self, settings): self.settings = settings
    def claims(self, text): return text.startswith("https://shop.test/")
    def canonical(self, text): return text
    def propose(self, text, paths): return Proposal("A book", {paths[0]: Offer(text, "A book")})
    def album(self, target, path): return AlbumInfo("shop", target.rsplit("/", 1)[-1], "A book", url=target)
    def search(self, text):
        if text == "boom": raise KeyError("no such page")
        return [Hit("https://shop.test/7", "A book", "2001"), Hit("https://shop.test/s/1", "Books", series=True), Hit("https://elsewhere.test/1", "Not ours")]

def create_addresses(settings):
    return Shop(settings)
"""


def test_a_file_in_the_plugins_folder_is_searched_planned_and_linked_like_a_built_in_source(env):
    settings, path, _ = env
    web = client(settings, allow_changes=True)
    assert [s["name"] for s in web.get("/api/browse/sources").json()["items"]] == ["bedetheque", "comicvine", "bnf", "gcd", "bdtheque"]
    registry.plugins_folder().mkdir(parents=True)
    (registry.plugins_folder() / "shop.py").write_text(PLUGIN)
    (registry.plugins_folder() / "bad.py").write_text("import nothing_like_this")
    got = web.get("/api/browse/sources").json()
    assert got["items"][-1] == {"name": "shop", "title": "shop", "search": True, "help": "", "missing": ""}
    assert len(got["problems"]) == 1 and got["problems"][0].startswith("bad.py can not be used: No module named")
    assert [s["name"] for s in got["items"] if s["search"]] == ["bedetheque", "comicvine", "bnf", "gcd", "shop"]  # bdtheque.com has no search
    found = web.get("/api/browse/sources/search", params={"source": "shop", "q": " a book "})
    assert [(i["url"], i["label"], i["about"], i["type"]) for i in found.json()["items"]] == [  # (an address it does not know is left out: it could not be linked)
        ("https://shop.test/7", "A book", "2001", "album"), ("https://shop.test/s/1", "Books", "", "series")]
    failed = web.get("/api/browse/sources/search", params={"source": "shop", "q": "boom"})
    assert failed.status_code == 409 and failed.json()["detail"] == "shop: 'no such page'"
    for other in ("bdtheque", "nope", "bedetheque"):
        assert web.get("/api/browse/sources/search", params={"source": other, "q": "x"}).status_code == 404, other
    fid = file_id(settings, path)
    plan = web.post("/api/browse/link/plan", json={"file_ids": [fid], "text": "https://shop.test/7"}, headers=HEADERS).json()
    assert plan["source"] == "shop"
    done = web.post("/api/browse/link/apply", json={"source": "shop", "links": [{"file_id": fid, "target": plan["rows"][0]["target"]["id"]}]}, headers=HEADERS)
    assert done.status_code == 200 and done.json()["linked"] == 1, done.text
    with Library.for_settings(settings, readonly=True) as lib:
        album = lib.get_album(lib.get_file(path)["album_id"])
    assert (album["source"], album["source_id"]) == ("shop", "7")


@pytest.mark.parametrize("entry", ["web", "cli"])
@pytest.mark.parametrize("case,expected", [("same", 100.0), ("different", "low"), ("off", None), ("missing", None),
                                            ("unreadable", None), ("bad-saved", None), ("no-opencv", None), ("error", None),
                                            ("relink", 100.0), ("other-album", None), ("changed-link", None)])
def test_address_link_compares_saved_cover(env, monkeypatch, entry, case, expected):
    import io
    import zipfile

    from bdnex.importer import covers
    from bdnex.ui import import_cmd
    from importer.test_covers import art, jpeg

    settings, path, _ = env
    settings.cover.check = case != "off"
    settings.cover.match_percentage = 40
    monkeypatch.setattr(covers, "opencv_installed", lambda: case != "no-opencv")
    picture = jpeg(art(1))
    if case == "error":
        def fail(*args):
            raise RuntimeError("comparison failed")
        monkeypatch.setattr(covers, "sift_similarity", fail)
    if case == "changed-link":
        def change_link(*args):
            with Library.for_settings(settings) as lib:
                another = lib.add_album(AlbumInfo("site", "2", "Another album"))
                lib.set_file_album(path, another)
            return 100.0
        monkeypatch.setattr(covers, "sift_similarity", change_link)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("page.jpg", b"broken" if case in ("unreadable", "relink", "other-album") else picture)
    address = "https://comicvine.gamespot.com/x/4000-111/"
    info = AlbumInfo("comicvine", "111", "Example", url=address)
    monkeypatch.setattr(comicvine, "read_issue", lambda settings, text: info)
    if case in ("relink", "other-album"):  # not comparable now: the score of the same album stays, one of another album goes
        with Library.for_settings(settings) as lib:
            album_id = lib.add_album(info if case == "relink" else AlbumInfo("site", "2", "Another album"))
            lib.set_file_album(path, album_id)
            lib.set_file_fields(path, cover_score=100.0)
    downloads = []

    def fetch_cover(settings, info):
        downloads.append(info.source_id)
        if case != "missing":
            saved = jpeg(art(2)) if case == "different" else picture
            kept = covers.save_cover(settings.cover_path, info.source, info.source_id, saved)
            if case == "bad-saved":
                (settings.cover_path / kept).write_bytes(b"broken")
            return kept
        return None

    monkeypatch.setattr(comicvine, "fetch_cover", fetch_cover)
    if entry == "web":
        web = client(settings, allow_changes=True)
        done = web.post("/api/browse/link/apply", json={"source": "comicvine", "links": [
            {"file_id": file_id(settings, path), "target": "111"}]}, headers=HEADERS)
        assert done.status_code == 200 and done.json()["linked"] == 1, done.text
    else:
        monkeypatch.setattr(import_cmd.context, "settings", lambda *a, **kw: settings)
        assert import_cmd.run(["--database-only", "--album", address, path], out=io.StringIO()) == 0
    assert downloads == ["111"]
    with Library.for_settings(settings, readonly=True) as lib:
        file = lib.get_file(path)
        assert lib.get_album(file["album_id"])["source"] == ("site" if case == "changed-link" else "comicvine")
        if expected == "low":
            assert 0 <= file["cover_score"] < settings.cover.match_percentage
        else:
            assert file["cover_score"] == expected
        assert not file["review"]


def test_linking_needs_the_same_gates_as_every_change(env):
    settings, path, _ = env
    fid = file_id(settings, path)
    body = {"source": "bedetheque", "links": [{"file_id": fid, "target": NAINS}]}
    assert client(settings).post("/api/browse/link/apply", json=body, headers=HEADERS).status_code == 403  # changes are off
    assert client(settings).post("/api/browse/link/plan", json={"file_ids": [fid], "text": NAINS}, headers=HEADERS).status_code == 403
    web = client(settings, allow_changes=True)
    assert web.post("/api/browse/link/apply", json=body).status_code == 403  # no header
    assert web.post("/api/browse/link/apply", json={"source": "x", "links": []}, headers=HEADERS).status_code == 422


def test_the_album_list_search_has_the_screens_two_tick_boxes_series_and_albums(env):
    settings, path, _ = env
    with Library.for_settings(settings) as lib:  # the letter index (`bdnex init`) lists the series
        lib.series_index_replace("bedetheque", [("2", "Nains", "nains", "https://www.bedetheque.com/serie-2-BD-Nains.html", "fr", "N")])
    web = client(settings)

    def kinds(**params):
        got = web.get("/api/albumlist/search", params={"q": "nains", **params}).json()
        return {(i["type"], i["url"]) for i in got["items"]}

    named = web.get("/api/albumlist/search", params={"q": "nains", "series": "true", "albums": "false"}).json()["items"][0]
    assert named["type"] == "series" and named["label"] == "Nains"  # the index's own name, not an album address read as an album
    both = kinds(series="true")
    assert ("series", "https://www.bedetheque.com/serie-2-BD-Nains.html") in both and ("album", NAINS) in both
    assert {t for t, _ in kinds()} == {"album"}  # as before: albums only unless asked
    assert {t for t, _ in kinds(series="true", albums="false")} == {"series"}
    assert kinds(series="false", albums="false") == set()


def test_linking_while_a_task_runs_waits_its_turn_instead_of_being_refused(env, monkeypatch):
    import threading
    import time

    from bdnex.api import jobs

    settings, path, album = env
    release = threading.Event()
    monkeypatch.setitem(jobs.SPECS, "slow", jobs.Spec("slow", False, lambda options, settings: (lambda out: release.wait(5) and 0, [])))
    web = client(settings, allow_changes=True)
    running = web.post("/api/jobs", json={"command": "slow"}).json()
    fid = file_id(settings, path)
    done = web.post("/api/browse/link/apply", json={"source": "bedetheque", "links": [{"file_id": fid, "target": NAINS}], "fetch": False}, headers=HEADERS)
    assert done.status_code == 200 and done.json()["queued"] and done.json()["linked"] == 0  # not "a task is running"
    with Library.for_settings(settings, readonly=True) as lib:
        assert lib.get_album(lib.get_file(path)["album_id"])["id"] == album  # nothing written yet
    release.set()
    wait(web, running["id"])
    for _ in range(100):
        job = web.get(f"/api/jobs/{done.json()['queued']}").json()
        if job["status"] not in ("queued", "running"):
            break
        time.sleep(0.05)
    assert job["status"] == "done" and job["result"]["linked"] == 1
    with Library.for_settings(settings, readonly=True) as lib:
        assert lib.get_album(lib.get_file(path)["album_id"])["url"] == NAINS  # linked when its turn came


def test_starting_the_server_builds_the_album_list_and_the_likely_albums_index_in_the_background(env):
    import time

    from bdnex.importer.bedetheque import bedetheque

    settings, path, _ = env
    bedetheque._SHARED.update(key=None, index=None, words=None, ids=None)
    assert link_api._index["list"] is None
    link_api.warm(settings)
    for _ in range(200):  # a thread of its own: the server answers at once
        if link_api._index["list"] is not None and all(bedetheque._SHARED[key] for key in ("index", "words", "ids")):  # (the thread sets them one after the other)
            break
        time.sleep(0.05)
    assert link_api._index["list"] is not None  # what the album search uses
    assert bedetheque._SHARED["index"] and bedetheque._SHARED["words"] and bedetheque._SHARED["ids"]  # what "Match with an album…" lists first


def test_warming_up_never_fails_when_there_is_no_album_list_or_no_library(tmp_path):
    from bdnex.config import build_settings

    settings = build_settings({"config_version": 2, "collection_path": str(tmp_path), "library": str(tmp_path / "none.sqlite")})[0]
    link_api.warm(settings)  # no library file: nothing to do, nothing raised


def test_the_plan_warns_before_a_file_would_become_the_spare_version_of_an_album_that_already_has_a_file(env, make_cbz):
    from bdnex.library import AlbumInfo, SeriesInfo

    settings, path, album = env
    web = client(settings, allow_changes=True)
    fid = file_id(settings, path)
    free = web.post("/api/browse/link/plan", json={"file_ids": [fid], "text": NAINS}, headers=HEADERS).json()["rows"][0]["target"]
    assert free["warn"] is False and free["detail"] == ""  # nobody holds the album yet
    with Library.for_settings(settings) as lib:  # another file already holds it
        held = lib.add_album(AlbumInfo("bedetheque", "245127", "Redwin de la forge", series=SeriesInfo("bedetheque", "47467", "Nains"), volume=1))
        holder = make_cbz("holder.cbz", pages=4, directory=str(settings.collection_path))
        lib.add_file(holder, held)
    warned = web.post("/api/browse/link/plan", json={"file_ids": [fid], "text": NAINS}, headers=HEADERS).json()["rows"][0]["target"]
    assert warned["warn"] is True and "already has holder.cbz" in warned["detail"] and "spare version" in warned["detail"]
    with Library.for_settings(settings, readonly=True) as lib:
        assert lib.get_file(path)["album_id"] == album  # (a plan changes nothing)


def test_the_album_list_is_built_again_when_the_stored_sitemaps_change_and_the_old_one_is_let_go(env, monkeypatch):
    """It was kept for good: after `bdnex init` or an import that fetched the sitemaps again the search missed the new albums, and the old list (hundreds of
    thousands of albums) stayed in memory beside the new one, which was most of what the server held."""
    import gc
    import weakref

    settings, path, _ = env
    monkeypatch.setattr(link_api, "SIGNATURE_EVERY", 0.0)  # (asked at every request here)
    first = link_api.album_list(settings)
    assert link_api.album_list(settings) is first  # the same sitemaps: the list in memory is the album list
    seen = weakref.ref(first)
    del first
    with Library.for_settings(settings) as lib:
        lib.conn.execute("UPDATE source_cache SET fetched = '2099-01-01 00:00:00' WHERE kind = 'sitemap' AND url = (SELECT MAX(url) FROM source_cache WHERE kind = 'sitemap')")
        lib.conn.commit()
    second = link_api.album_list(settings)
    gc.collect()
    assert seen() is None, "the old album list is still in memory"
    assert second is not None and link_api.album_list(settings) is second


def test_the_album_list_looks_at_the_sitemaps_only_now_and_then(env, monkeypatch):
    settings, path, _ = env
    first = link_api.album_list(settings)
    with Library.for_settings(settings) as lib:
        lib.conn.execute("UPDATE source_cache SET fetched = '2099-01-01 00:00:00' WHERE kind = 'sitemap'")
        lib.conn.commit()
    assert link_api.album_list(settings) is first  # (looked at a moment ago: a search is not a reading of the library)
    monkeypatch.setattr(link_api, "SIGNATURE_EVERY", 0.0)
    assert link_api.album_list(settings) is not first


def test_a_file_with_no_volume_against_a_series_page_offers_its_albums_instead_of_a_dead_end(env, monkeypatch, make_cbz):
    """`Jamais: its page lists 2 album(s), with the volumes 1 and 2; the files ask for no volume` used to be a 409 with nothing to do."""
    settings, path, _ = env
    web = client(settings, allow_changes=True)
    lone = make_cbz("Jamais.cbz", pages=2, directory=str(settings.collection_path))
    with Library.for_settings(settings) as lib:
        lib.add_file(lone)
    one = types.SimpleNamespace(volume=1, url=NAINS, source_id="1", name="Jamais 1")
    two = types.SimpleNamespace(volume=2, url="https://www.bedetheque.com/BD-Jamais-Tome-2-2.html", source_id="2", name="Jamais 2")
    monkeypatch.setattr(batch, "read_series_address", lambda s, address: ("5", "Jamais", [one, two]))
    plan = web.post("/api/browse/link/plan", json={"file_ids": [file_id(settings, lone)], "text": "https://www.bedetheque.com/serie-5-BD-Jamais.html"}, headers=HEADERS)
    assert plan.status_code == 200, plan.text
    body = plan.json()
    assert body["rows"][0]["target"] is None and len(body["choices"]) == 2  # nothing chosen for it, both albums to pick from
    assert "asks for no volume" in body["note"] and "Choose the album" in body["note"]


def _finished(web, job_id):
    for _ in range(200):
        job = web.get(f"/api/jobs/{job_id}?after=0", headers=HEADERS).json()
        if job["status"] not in ("queued", "running"):
            return job
        time.sleep(0.05)
    raise AssertionError("the task did not end")


def test_matching_ticked_files_again_leaves_out_the_ones_you_decided_about(env, monkeypatch, make_cbz):
    """The button of `import --force --database-only --auto=all`: `--force` alone would also match again a file you confirmed, or linked by hand."""
    from bdnex.library import AlbumInfo
    from bdnex.ui import import_cmd

    settings, path, _ = env
    names = ("nothing.cbz", "by the import.cbz", "confirmed.cbz", "by hand.cbz")
    paths = [make_cbz(name, pages=2, directory=str(settings.collection_path)) for name in names]
    with Library.for_settings(settings) as lib:
        lib.add_file(paths[0])
        for number, file in enumerate(paths[1:], 1):
            lib.add_file(file, lib.add_album(AlbumInfo("bedetheque", f"9{number}", f"Album {number}")))
        lib.log_import(str(paths[1]), "tagged", 95.0)
        lib.log_import(str(paths[2]), "tagged", 95.0)  # (the one by hand has no score)
    ids = [file_id(settings, p) for p in paths]
    web = client(settings, allow_changes=True)
    assert web.post(f"/api/review/{ids[2]}/decide", json={"action": "keep"}, headers=HEADERS).status_code == 200
    ran = []
    monkeypatch.setattr(import_cmd, "execute", lambda args, out=None: ran.append(args) or 0)
    started = web.post("/api/jobs", json={"command": "match-again", "query": ["fileid:" + ",".join(map(str, ids))], "preview": False}, headers=HEADERS)
    assert started.status_code == 200, started.text
    job = _finished(web, started.json()["id"])
    assert job["status"] == "done", job
    assert len(ran) == 1 and (ran[0].force, ran[0].database_only, ran[0].auto, ran[0].verbose, ran[0].paths) == (True, True, "all", 1, [])
    assert set(ran[0].select[0].removeprefix("fileid:").split(",")) == {str(ids[0]), str(ids[1])}  # not the confirmed one, not the one by hand
    assert "2 file(s) left as they are" in "\n".join(job["lines"])


def test_matching_again_never_runs_on_the_whole_library_and_needs_changes_allowed(env):
    settings, _, _ = env
    whole = client(settings, allow_changes=True).post("/api/jobs", json={"command": "match-again", "preview": False}, headers=HEADERS)
    assert whole.status_code == 400 and "never runs on the whole library" in whole.json()["detail"]
    refused = client(settings).post("/api/jobs", json={"command": "match-again", "query": ["fileid:1"], "preview": False}, headers=HEADERS)
    assert refused.status_code == 403


def test_a_search_result_says_who_wrote_it_once_its_page_was_read(env):
    settings, path, _ = env
    web = client(settings)
    before = next(i for i in web.get("/api/albumlist/search", params={"q": "nains redwin"}).json()["items"] if i["url"] == NAINS)
    assert before["about"] == ""  # nothing is read from the site to say it
    with Library.for_settings(settings) as lib:
        lib.add_album(AlbumInfo("bedetheque", "245127", "Redwin de la Forge", url=NAINS, year=2016, series=SeriesInfo("bedetheque", "47467", "Nains"),
                                credits={"Writer": ["Jarry, Nicolas"]}))
    after = next(i for i in web.get("/api/albumlist/search", params={"q": "nains redwin"}).json()["items"] if i["url"] == NAINS)
    assert "Jarry" in after["about"] and "2016" in after["about"]


FINDER = """
from bdnex.importer.source import Hit, Printed, Reading

class Finder:
    name, sends = "finder", "Finder Inc."
    title = "Finder"
    def __init__(self, settings): pass
    def look(self, page, name=""):
        if name == "boom.cbz": raise KeyError("gone")
        assert page
        return Reading("words", {"title": Printed("A", "A", True)}, [Hit("https://www.bedetheque.com/BD-Nains-Tome-1-Redwin-de-la-Forge-245127.html", "Nains"),
            Hit("https://comicvine.gamespot.com/fell/4050-18040/", "Fell", series=True), Hit("https://nobody.test/1", "?")], cost=0.01)

def create_cover_reader(settings):
    return Finder(settings)
"""


def test_a_plugin_that_looks_at_covers_is_offered_and_only_pages_bdnex_can_read_are_given(env):
    settings, path, album = env
    registry.plugins_folder().mkdir(parents=True)
    (registry.plugins_folder() / "finder.py").write_text(FINDER)
    (registry.plugins_folder() / "bad.py").write_text("import nothing_like_this")
    web = client(settings, allow_changes=True)
    got = web.get("/api/browse/sources").json()
    assert [c["name"] for c in got["covers"]] == ["ocr", "openai", "claude", "openai_find", "finder"] and got["covers"][-1]["sends"] == "Finder Inc."
    assert len(got["problems"]) == 1  # said once, though the file was tried as both kinds
    fid = file_id(settings, path)
    ask = lambda **body: web.post("/api/browse/cover/read", json={"file_id": fid, "service": "finder", **body}, headers=HEADERS)  # noqa: E731
    found = ask().json()
    assert [i["label"] for i in found["items"]] == ["Nains", "Fell"] and found["left_out"] == 1
    assert found["fields"] == {"title": {"value": "A", "printed": "A", "agrees": True, "source": ""}} and (found["words"], found["cost"]) == ("words", 0.01)
    assert ask(service="nope").status_code == 404 and ask(file_id=9999).status_code == 404
    off = ask(service="openai")
    assert off.status_code == 409 and "no API key" in off.json()["detail"]
    with Library.for_settings(settings, readonly=True) as lib:
        assert lib.get_file(path)["album_id"] == album  # nothing was linked


def test_a_cover_is_never_sent_when_changes_are_off_or_by_another_site(env):
    settings, path, _ = env
    body = {"file_id": file_id(settings, path), "service": "ocr"}
    assert client(settings).post("/api/browse/cover/read", json=body, headers=HEADERS).status_code == 403
    assert client(settings, allow_changes=True).post("/api/browse/cover/read", json=body).status_code == 403


@pytest.mark.parametrize("entry", ["web", "cli"])
def test_a_file_can_be_linked_by_isbn(env, monkeypatch, entry):
    import io

    from bdnex import net
    from bdnex.importer.bnf import Bnf
    from bdnex.ui import import_cmd
    from importer.test_bnf import answer

    settings, path, _ = env
    address = "isbn:978-0-306-40615-7"
    asked = []
    monkeypatch.setattr(net, "get", lambda url, **_: asked.append(url) or types.SimpleNamespace(
        status_code=200, content=answer(cb1q=[("200", "aExample")])))
    monkeypatch.setattr(Bnf, "cover", lambda self, info: None)
    if entry == "web":
        web = client(settings, allow_changes=True)
        fid = file_id(settings, path)
        response = web.post("/api/browse/link/plan", json={"file_ids": [fid], "text": address}, headers=HEADERS)
        assert response.status_code == 200, response.text
        plan = response.json()
        assert plan["source"] == "bnf" and plan["title"] == "Example"
        done = web.post("/api/browse/link/apply", json={"source": "bnf", "links": [
            {"file_id": fid, "target": plan["rows"][0]["target"]["id"]}]}, headers=HEADERS)
        assert done.status_code == 200 and done.json()["linked"] == 1, done.text
    else:
        monkeypatch.setattr(import_cmd.context, "settings", lambda *a, **kw: settings)
        assert import_cmd.run(["--database-only", "--album", address, path], out=io.StringIO()) == 0
    assert len(asked) == 1
    with Library.for_settings(settings, readonly=True) as lib:
        album = lib.get_album(lib.get_file(path)["album_id"])
        assert (album["source"], album["source_id"], album["title"]) == ("bnf", "cb1q", "Example")
