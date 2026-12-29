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


def test_a_decision_made_while_a_task_runs_waits_in_the_queue_instead_of_being_refused(twins, monkeypatch):
    # (it was "a task is running: wait for it to finish, or cancel it": like linking and confirming, the decision waits behind the task and is made after it)
    import threading
    import time

    from bdnex.api import jobs

    settings, album, paths, ids = twins
    release = threading.Event()
    monkeypatch.setitem(jobs.SPECS, "slow", jobs.Spec("slow", False, lambda options, settings: (lambda out: release.wait(5) and 0, [])))
    web = client(settings, allow_changes=True)
    running = web.post("/api/jobs", json={"command": "slow"}).json()
    key = web.get("/api/dupes").json()["items"][0]["key"]
    body = {"key": key, "choices": [{"file_id": ids[0], "action": "spare", "note": ""}, {"file_id": ids[1], "action": "keep", "note": ""}]}
    queued = web.post("/api/dupes/resolve", json=body, headers=HEADERS)
    assert queued.status_code == 200 and queued.json()["queued"] and "resolved" not in queued.json()
    with Library.for_settings(settings, readonly=True) as lib:
        assert not lib.get_file(paths[0])["spare"]  # nothing is written while the task runs
    release.set()
    for _ in range(200):
        job = web.get(f"/api/jobs/{queued.json()['queued']}").json()
        if job["status"] not in ("queued", "running"):
            break
        time.sleep(0.05)
    assert job["status"] == "done" and job["result"]["resolved"] is True
    with Library.for_settings(settings, readonly=True) as lib:
        assert lib.get_file(paths[0])["spare"]  # made when its turn came
    # a refusal that only comes at its turn fails the job and says why (the group is not a group any more)
    assert web.get("/api/dupes", params={"state": "resolved"}).json()["counts"]["open"] == 0


def test_deciding_the_same_group_again_while_it_waits_in_the_queue_queues_nothing_more(twins, monkeypatch):
    """The page used to list a group again (the decision was not made yet) and the same pair was decided twice: 43 jobs waited. The second answer is the first job."""
    import threading
    import time

    from bdnex.api import jobs

    settings, album, paths, ids = twins
    release = threading.Event()
    monkeypatch.setitem(jobs.SPECS, "slow", jobs.Spec("slow", False, lambda options, settings: (lambda out: release.wait(5) and 0, [])))
    web = client(settings, allow_changes=True)
    web.post("/api/jobs", json={"command": "slow"})
    key = web.get("/api/dupes").json()["items"][0]["key"]
    body = {"key": key, "choices": [{"file_id": ids[0], "action": "spare", "note": ""}, {"file_id": ids[1], "action": "keep", "note": ""}]}
    first = web.post("/api/dupes/resolve", json=body, headers=HEADERS).json()
    second = web.post("/api/dupes/resolve", json=body, headers=HEADERS).json()
    assert second["queued"] == first["queued"] and second.get("already") is True
    assert len([j for j in web.get("/api/jobs").json()["items"] if j["status"] == "queued"]) == 1  # (one waiting, not two)
    release.set()
    for _ in range(200):
        if web.get(f"/api/jobs/{first['queued']}").json()["status"] not in ("queued", "running"):
            break
        time.sleep(0.05)
    third = web.post("/api/dupes/resolve", json=body, headers=HEADERS)
    assert third.status_code in (200, 409) and not third.json().get("already")  # (decided now: a new answer is a new question, not the old job)


def test_a_group_whose_decision_waits_in_the_queue_is_not_listed_as_open(twins, monkeypatch):
    """Whatever the page does (it was left and opened again, another device), a pair decided and waiting its turn is not offered again. The queue is in memory:
    a server that restarts drops the waiting decision, and the group is back, still to decide."""
    import threading

    from bdnex.api import jobs

    settings, album, paths, ids = twins
    release = threading.Event()
    monkeypatch.setitem(jobs.SPECS, "slow", jobs.Spec("slow", False, lambda options, settings: (lambda out: release.wait(5) and 0, [])))
    web = client(settings, allow_changes=True)
    web.post("/api/jobs", json={"command": "slow"})
    listed = web.get("/api/dupes").json()
    key = listed["items"][0]["key"]
    body = {"key": key, "choices": [{"file_id": ids[0], "action": "spare", "note": ""}, {"file_id": ids[1], "action": "keep", "note": ""}]}
    assert web.post("/api/dupes/resolve", json=body, headers=HEADERS).json()["queued"]
    after = web.get("/api/dupes").json()
    assert key not in [item["key"] for item in after["items"]] and after["total"] == listed["total"] - 1 and after["counts"]["open"] == listed["counts"]["open"] - 1
    release.set()


def test_trashing_the_copy_that_is_not_on_the_disk_only_removes_its_record(twins):
    """A library row whose file is gone (moved by hand, an import that never moved it) made the whole decision fail with `[Errno 2] No such file or directory`."""
    settings, album, paths, ids = twins
    os.remove(paths[1])
    web = client(settings, allow_changes=True)
    key = web.get("/api/dupes").json()["items"][0]["key"]
    body = {"key": key, "choices": [{"file_id": ids[0], "action": "keep", "note": ""}, {"file_id": ids[1], "action": "trash", "note": ""}]}
    got = web.post("/api/dupes/resolve", json=body, headers=HEADERS)
    assert got.status_code == 200 and got.json()["trashed"] == 1 and got.json()["missing"] == 1
    with Library.for_settings(settings, readonly=True) as lib:
        assert lib.get_file(paths[1]) is None and lib.get_file(paths[0])["spare"] == 0  # the record is gone, the other file is the main one
    assert web.get("/api/trash").json()["count"] == 0  # (there was nothing to put in the trash)


def test_the_staged_filter_lists_only_pairs_with_a_file_waiting_in_the_holding_folder(twins):
    settings, album, paths, ids = twins
    web = client(settings)
    assert len(web.get("/api/dupes").json()["items"]) == 1
    assert web.get("/api/dupes", params={"staged": "true"}).json()["items"] == []  # nothing waits: no pair
    with Library.for_settings(settings) as lib:
        lib.conn.execute("INSERT INTO staged_files(file_id, origin) VALUES (?, ?)", (ids[0], "@inbox/T05.cbz"))
        lib.conn.commit()
    got = web.get("/api/dupes", params={"staged": "true"}).json()
    assert [sorted(f["file_id"] for f in i["files"]) for i in got["items"]] == [sorted(ids)]


def test_unlink_is_an_answer_of_the_page_and_undo_takes_it_back(twins):
    settings, album, paths, ids = twins
    web = client(settings, allow_changes=True)
    key = web.get("/api/dupes").json()["items"][0]["key"]
    body = {"key": key, "choices": [{"file_id": ids[0], "action": "unlink"}, {"file_id": ids[1], "action": "keep"}]}
    done = web.post("/api/dupes/resolve", json=body, headers=HEADERS)
    assert done.status_code == 200 and done.json()["unlinked"] == 1 and done.json()["trashed"] == 0
    assert all(os.path.exists(p) for p in paths)  # an unlink moves and deletes nothing
    with Library.for_settings(settings, readonly=True) as lib:
        assert lib.get_file(paths[0])["album_id"] is None and lib.get_file(paths[1])["album_id"] == album
    assert web.post("/api/undo", headers=HEADERS).status_code == 200
    with Library.for_settings(settings, readonly=True) as lib:
        assert lib.get_file(paths[0])["album_id"] == album  # back on its album


def test_the_duplicates_of_one_album_can_be_asked_for_alone(twins, make_cbz):
    settings, album, paths, ids = twins
    with Library.for_settings(settings) as lib:  # another album with its own pair
        other = lib.add_album(AlbumInfo("bedetheque", "32", "Autre", volume=1))
        for name, pages in (("A.cbz", 3), ("B.cbz", 5)):
            path = os.path.join(os.path.dirname(paths[0]), name)
            shutil.copy(make_cbz(name, pages=pages), path)
            lib.add_file(path, other)
    web = client(settings)
    everything = web.get("/api/dupes").json()
    assert everything["total"] == 2
    mine = web.get("/api/dupes", params={"album": album}).json()
    assert mine["total"] == 1 and {f["file_id"] for f in mine["items"][0]["files"]} == set(ids)
    assert web.get("/api/dupes", params={"album": other}).json()["total"] == 1
    assert web.get("/api/dupes", params={"album": 99999}).json()["total"] == 0


def test_the_staged_filter_also_lists_a_spare_version_matched_by_hand_in_the_holding_folder(twins):
    """A file the watch could not match is parked in the holding folder with no album and never staged; matching it by hand to an album that has a file makes it a
    spare version. The pair is open on the page, and the button for the imported files must show it too."""
    settings, album, paths, ids = twins
    web = client(settings)
    held = f"{settings.collection_path}/{settings.import_.unsorted}"
    os.makedirs(held, exist_ok=True)
    with Library.for_settings(settings) as lib:
        moved = f"{held}/T05 bis.cbz"
        shutil.move(paths[1], moved)
        lib.repoint_file(paths[1], moved)  # (in the holding folder; no row in staged_files)
        lib.set_file_fields(moved, spare=1)
    assert len(web.get("/api/dupes").json()["items"]) == 1  # the pair is open
    got = web.get("/api/dupes", params={"staged": "true"}).json()
    assert [sorted(f["file_id"] for f in i["files"]) for i in got["items"]] == [sorted(ids)]
    assert got["items"][0]["why"] == "spare version"


def test_a_library_view_limits_the_pairs_to_those_with_a_file_in_it(twins):
    """`Duplicates of this view`: the Library's own folder / search words narrow the groups; a view with no file of the pair lists none."""
    settings, album, paths, ids = twins
    web = client(settings)
    assert len(web.get("/api/dupes", params={"folder": "Klezmer"}).json()["items"]) == 1
    assert len(web.get("/api/dupes", params={"q": "Klezmer"}).json()["items"]) == 1
    assert web.get("/api/dupes", params={"folder": "Elsewhere"}).json()["items"] == []
    assert web.get("/api/dupes", params={"q": "nothing like it zzz"}).json()["items"] == []
    assert web.get("/api/dupes", params={"q": '"open'}).status_code == 400  # a quote left open is refused, as in the Library
    assert len(web.get("/api/dupes").json()["items"]) == 1  # no view: everything


def test_the_ai_list_is_applied_only_for_the_groups_named_and_only_as_it_was_shown(twins, monkeypatch):
    from bdnex.library import dupes_ai

    settings, album, paths, ids = twins
    for name in ("BDNEX_AI_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    web = client(settings, allow_changes=True)
    with Library.for_settings(settings) as lib:  # the better scan has 4 pages, the other one 7: a person looks, the AI is not asked
        lib.conn.executemany("UPDATE files SET dpi = ? WHERE id = ?", [(300, ids[0]), (50, ids[1])])
        lib.conn.commit()
    first = web.get("/api/dupes/ai").json()
    assert first["to_ask"] == 0 and first["yours"] == {"another file has over 10% more pages": 1}
    with Library.for_settings(settings) as lib:
        lib.conn.execute("UPDATE files SET dpi = NULL")
        lib.conn.commit()
    with Library.for_settings(settings) as lib:
        lib.conn.execute("UPDATE files SET page_count = 7 WHERE id = ?", (ids[0],))
        lib.conn.commit()
    got = web.get("/api/dupes/ai").json()
    assert got["off"].startswith("no AI is set") and got["ready"] == [] and got["prompt"].startswith("You help to tidy") and got["to_ask"] == 1
    settings.ai.provider, settings.ai.api_key, settings.ai.hints = "claude", "sk-ant-made-up", "my advice"
    got = web.get("/api/dupes/ai")
    assert got.json()["off"] == "" and got.json()["cost"] > 0 and got.json()["prompt"].endswith("my advice") and "sk-ant" not in got.text
    key = "-".join(map(str, sorted(ids)))
    with Library.for_settings(settings) as lib:
        (group,) = dupes_ai.groups(lib, settings)
        dupes_ai.Kept(settings).add({"key": key, "state": group.state, "by": "model", "with": [], "answer": "same", "why": "the same names"})
    (ready,) = web.get("/api/dupes/ai").json()["ready"]
    assert (ready["key"], ready["keep"], ready["trash"], ready["why"]) == (key, "T05 bis.cbz", ["T05.cbz"], "the same names")
    assert web.post("/api/dupes/ai/apply", json={"keys": [key]}).status_code == 403  # (without the page's header)
    os.utime(paths[0], (1, 1))  # the file is not the one that was shown
    refused = web.post("/api/dupes/ai/apply", json={"keys": [key]}, headers=HEADERS).json()
    assert refused["trashed"] == 0 and "changed" in refused["failed"][0] and all(map(os.path.exists, paths))
    with Library.for_settings(settings) as lib:
        (group,) = dupes_ai.groups(lib, settings)
        dupes_ai.Kept(settings).add({"key": key, "state": group.state, "by": "model", "with": [], "answer": "same", "why": "the same names"})
    done = web.post("/api/dupes/ai/apply", json={"keys": [key]}, headers=HEADERS).json()
    assert done == {"groups": 1, "trashed": 1, "failed": []} and not os.path.exists(paths[0]) and os.path.exists(paths[1])
