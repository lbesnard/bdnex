"""The People page can change people: a name, or two spellings made one person. Each is one step Undo takes back, and it waits behind a running task."""

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from api.test_web_features import HEADERS, client, env  # noqa: E402,F401
from bdnex.library import AlbumInfo, Library, SeriesInfo  # noqa: E402


@pytest.fixture
def twin(env):
    settings, book, album = env
    with Library.for_settings(settings) as lib:
        lib.add_album(AlbumInfo("bedetheque", "501", "Morbus Gravis", series=SeriesInfo("bedetheque", "7", "Druuna"), volume=1,
                                credits={"Writer": ["Serpieri, Paolo Eleuteri"]}))
        lib.add_album(AlbumInfo("bedetheque", "502", "Druuna", series=SeriesInfo("bedetheque", "7", "Druuna"), volume=2, credits={"Writer": ["Serpieri"]}))
    return settings


def people(web, q="Serpieri"):
    return {p["name"]: p for p in web.get("/api/people", params={"q": q}).json()["items"]}


def test_merging_two_spellings_from_the_page_and_taking_it_back(twin):
    web = client(twin, allow_changes=True)
    got = people(web)
    keep, other = got["Serpieri, Paolo Eleuteri"]["id"], got["Serpieri"]["id"]
    done = web.post("/api/people/merge", json={"keep_id": keep, "ids": [other]}, headers=HEADERS)
    assert done.status_code == 200 and done.json() == {"merged": 1, "credits": 1}
    after = people(web)
    assert list(after) == ["Serpieri, Paolo Eleuteri"] and after["Serpieri, Paolo Eleuteri"]["albums"] == 2
    assert after["Serpieri, Paolo Eleuteri"]["also"] == ["Serpieri"]
    assert web.get("/api/overview").json()["undo"]["label"] == "Merge 1 people"
    assert web.post("/api/undo", headers=HEADERS).status_code == 200
    assert sorted(people(web)) == ["Serpieri", "Serpieri, Paolo Eleuteri"]


def test_renaming_a_person_from_the_page(twin):
    web = client(twin, allow_changes=True)
    pid = people(web)["Serpieri"]["id"]
    done = web.post("/api/people/rename", json={"id": pid, "name": "Paolo Serpieri"}, headers=HEADERS)
    assert done.json() == {"id": pid, "name": "Paolo Serpieri", "merged": False}
    assert "Paolo Serpieri" in people(web) and people(web)["Paolo Serpieri"]["also"] == ["Serpieri"]
    taken = web.post("/api/people/rename", json={"id": pid, "name": "Serpieri, Paolo Eleuteri"}, headers=HEADERS)
    assert taken.json()["merged"] is True and list(people(web)) == ["Serpieri, Paolo Eleuteri"]


def test_a_bad_request_says_what_is_wrong_and_changes_nothing(twin):
    web = client(twin, allow_changes=True)
    pid = people(web)["Serpieri"]["id"]
    assert web.post("/api/people/rename", json={"id": pid, "name": "   "}, headers=HEADERS).status_code == 400
    assert web.post("/api/people/rename", json={"id": 99999, "name": "X"}, headers=HEADERS).status_code == 404
    assert web.post("/api/people/merge", json={"keep_id": pid, "ids": [99999]}, headers=HEADERS).status_code == 404
    assert web.post("/api/people/merge", json={"keep_id": pid, "ids": []}, headers=HEADERS).status_code == 400
    assert web.post("/api/people/merge", json={"keep_id": pid, "ids": [pid]}, headers=HEADERS).status_code == 400
    assert sorted(people(web)) == ["Serpieri", "Serpieri, Paolo Eleuteri"]


def test_changing_people_needs_permission(twin):
    web = client(twin)  # changes not allowed
    pid = people(web)["Serpieri"]["id"]
    assert web.post("/api/people/rename", json={"id": pid, "name": "X"}, headers=HEADERS).status_code in (401, 403)
    assert "Serpieri" in people(web)


def test_a_change_made_while_a_task_runs_waits_behind_it(twin, monkeypatch):
    import threading
    import time

    from bdnex.api import jobs

    web = client(twin, allow_changes=True)
    got = people(web)
    release = threading.Event()
    monkeypatch.setitem(jobs.SPECS, "slow", jobs.Spec("slow", False, lambda options, settings: (lambda out: release.wait(5) and 0, [])))
    web.post("/api/jobs", json={"command": "slow"})
    queued = web.post("/api/people/merge", json={"keep_id": got["Serpieri, Paolo Eleuteri"]["id"], "ids": [got["Serpieri"]["id"]]}, headers=HEADERS)
    assert queued.status_code == 200 and queued.json()["queued"]
    assert "Serpieri" in people(web)  # nothing yet
    release.set()
    for _ in range(200):
        if web.get(f"/api/jobs/{queued.json()['queued']}").json()["status"] not in ("queued", "running"):
            break
        time.sleep(0.05)
    assert list(people(web)) == ["Serpieri, Paolo Eleuteri"]


@pytest.fixture
def joined(env):
    settings, book, album = env
    with Library.for_settings(settings) as lib:
        lib.add_album(AlbumInfo("bedetheque", "601", "Incal", series=SeriesInfo("bedetheque", "8", "Incal"), volume=1, credits={"Writer": ["Moebius, Giraud", "Jodorowsky"]}))
        lib.add_album(AlbumInfo("bedetheque", "602", "Autre", series=SeriesInfo("bedetheque", "9", "Autre"), volume=1, credits={"Writer": ["Moebius", "Giraud", "Roca, Paco"]}))
    return settings


def test_splitting_a_person_from_the_page_and_taking_it_back(joined):
    web = client(joined, allow_changes=True)
    who = people(web, "Moebius, Giraud")["Moebius, Giraud"]["id"]
    done = web.post("/api/people/split", json={"id": who, "names": ["Moebius", "Giraud, Jean"]}, headers=HEADERS)
    assert done.status_code == 200 and [p["name"] for p in done.json()["people"]] == ["Moebius", "Giraud, Jean"]
    after = people(web, "")
    assert "Moebius, Giraud" not in after and after["Moebius"]["albums"] == 2 and after["Giraud, Jean"]["albums"] == 1
    assert web.get("/api/overview").json()["undo"]["label"] == "Split a person into 2"
    assert web.post("/api/undo", headers=HEADERS).status_code == 200
    assert "Moebius, Giraud" in people(web, "")


def test_a_split_that_is_not_one_is_a_400_and_a_missing_person_a_404(joined):
    web = client(joined, allow_changes=True)
    who = people(web, "Moebius, Giraud")["Moebius, Giraud"]["id"]
    assert web.post("/api/people/split", json={"id": who, "names": ["Moebius"]}, headers=HEADERS).status_code == 400
    assert web.post("/api/people/split", json={"id": who, "names": []}, headers=HEADERS).status_code == 400
    assert web.post("/api/people/split", json={"id": 99999, "names": ["A", "B"]}, headers=HEADERS).status_code == 404
    assert "Moebius, Giraud" in people(web, "")


def test_the_forms_ask_which_typed_names_look_like_two_people(joined):
    web = client(joined)
    ask = lambda *names: web.get("/api/people/joined", params=[("name", n) for n in names]).json()["joined"]  # noqa: E731
    assert ask("Moebius, Jodorowsky") == {"Moebius, Jodorowsky": ["Moebius", "Jodorowsky"]}  # (not anyone's; both parts are)
    assert ask("Moebius, Giraud", "Roca, Paco", "Nobody, Moebius", "Moebius") == {}  # (someone's, someone's, one part unknown, no comma)
    assert ask() == {}
