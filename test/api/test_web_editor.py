"""The metadata editor of the web page: the same edits as `bdnex edit`, with the same checks."""

import threading
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from api.test_web_features import HEADERS, client, env  # noqa: E402,F401
from bdnex.api import jobs  # noqa: E402
from bdnex.library import AlbumInfo, Library, SeriesInfo  # noqa: E402


def edit(web, album, preview=True, headers=HEADERS, **fields):
    return web.post(f"/api/albums/{album}/edit", json={"preview": preview, "fields": fields}, headers=headers)


def stored(settings, album):
    with Library.for_settings(settings, readonly=True) as lib:
        return lib.get_album(album)


def test_a_preview_shows_the_changes_and_stores_nothing(env):
    settings, book, album = env
    web = client(settings)  # changes are not even allowed: a preview needs no permission
    shown = edit(web, album, title="Un autre titre", year=2001, genres=["Humour"], credits={"Writer": ["Uderzo", "Goscinny"]})
    assert shown.status_code == 200 and shown.json()["changed"] is True and shown.json()["stored"] is False
    text = "\n".join(shown.json()["changes"])
    assert "Un autre titre" in text and "Writer" in text and "2001" in text
    assert stored(settings, album)["title"] == "Redwin"


def test_a_real_edit_needs_permission_the_header_and_an_idle_server(env, monkeypatch):
    settings, book, album = env
    assert edit(client(settings), album, preview=False, title="X").status_code == 403  # changes are off
    web = client(settings, allow_changes=True)
    assert edit(web, album, preview=False, headers={}, title="X").status_code == 403  # no X-Requested-With
    assert edit(web, album, preview=False, headers={**HEADERS, "Origin": "http://evil.example"}, title="X").status_code == 403
    release = threading.Event()
    monkeypatch.setitem(jobs.SPECS, "slow", jobs.Spec("slow", False, lambda options, settings: (lambda out: release.wait(5) and 0, [])))
    running = web.post("/api/jobs", json={"command": "slow"}).json()
    assert edit(web, album, preview=False, title="X").status_code == 409  # one writer at a time
    release.set()
    assert stored(settings, album)["title"] == "Redwin"


def test_a_real_edit_is_stored_and_kept_like_a_hand_edit(env):
    settings, book, album = env
    web = client(settings, allow_changes=True)
    done = edit(web, album, preview=False, title="Le titre juste", publisher="Soleil", volume=3, month=5,
                genres=["Humour", "Aventure"], credits={"Writer": ["Uderzo"], "Colorist": ["Leonardo"]})
    assert done.status_code == 200 and done.json()["stored"] is True
    now = stored(settings, album)
    assert now["title"] == "Le titre juste" and now["publisher"] == "Soleil" and now["volume"] == 3 and now["month"] == 5
    assert sorted(now["genres"]) == ["Aventure", "Humour"] and now["credits"]["Writer"] == ["Uderzo"]
    assert now["extra"]["edits"]["title"] == "Le titre juste"  # recorded as an edit: a re-import does not undo it
    assert done.json()["album"]["title"] == "Le titre juste"


def test_an_unchanged_form_changes_nothing_and_a_role_can_be_removed(env):
    settings, book, album = env
    web = client(settings, allow_changes=True)
    assert edit(web, album, preview=False, title="Redwin").json()["changed"] is False
    edit(web, album, preview=False, credits={"Writer": ["Uderzo"]})
    removed = edit(web, album, preview=False, credits={"Writer": []})
    assert removed.json()["changed"] is True and "Writer" not in stored(settings, album)["credits"]


def test_bad_values_are_refused_with_the_reason_and_nothing_is_stored(env):
    settings, book, album = env
    web = client(settings, allow_changes=True)
    for fields in ({"month": 13}, {"year": "soon"}, {"volume": -1}, {"title": ["a"]}, {"nonsense": 1}, {"credits": ["x"]}):
        refused = edit(web, album, preview=False, **fields)
        assert refused.status_code == 400, fields
    assert edit(web, 9999, title="x").status_code == 404
    assert stored(settings, album)["title"] == "Redwin"


def test_renaming_the_series_renames_it_for_all_its_albums(env):
    settings, book, album = env
    with Library.for_settings(settings) as lib:
        other = lib.add_album(AlbumInfo("bedetheque", "11", "Bran", series=SeriesInfo("bedetheque", "1", "Nains"), volume=2, language="fr"))
    web = client(settings, allow_changes=True)
    shown = edit(web, album, series="Les Nains")
    assert "renames the series for all its albums" in "\n".join(shown.json()["changes"])
    edit(web, album, preview=False, series="Les Nains")
    assert stored(settings, other)["series"] == "Les Nains"


def test_the_id_query_term_finds_one_album(env):
    settings, book, album = env
    with Library.for_settings(settings, readonly=True) as lib:
        assert [r["id"] for r in lib.query([f"id:{album}"])] == [album]
        assert lib.query(["id:99999"]) == []


def test_a_bulk_edit_previews_then_applies_to_every_album_of_a_query(env):
    settings, book, album = env
    with Library.for_settings(settings) as lib:
        other = lib.add_album(AlbumInfo("bedetheque", "11", "Bran", series=SeriesInfo("bedetheque", "1", "Nains"), volume=2, language="fr"))
    web = client(settings, allow_changes=True)
    body = {"q": "series:nains", "set": ["publisher=Soleil", "genres=Fantasy; Humour", "credits.Writer=Jarry"]}
    shown = web.post("/api/edit", json=body).json()
    assert shown["matched"] == 2 and shown["changed"] == 2 and shown["stored"] is False
    assert stored(settings, album)["publisher"] in (None, "")
    done = web.post("/api/edit", json={**body, "preview": False}, headers=HEADERS).json()
    assert done["stored"] is True
    assert stored(settings, album)["publisher"] == "Soleil" and stored(settings, other)["publisher"] == "Soleil"
    assert sorted(stored(settings, other)["genres"]) == ["Fantasy", "Humour"]


def test_a_bulk_edit_refuses_an_empty_query_and_bad_terms(env):
    settings, book, album = env
    web = client(settings, allow_changes=True)
    assert web.post("/api/edit", json={"q": "  ", "set": ["publisher=X"]}).status_code == 400  # every album: never
    assert web.post("/api/edit", json={"q": "series:nains", "set": []}).status_code == 400
    assert web.post("/api/edit", json={"q": "series:nains", "set": ["colour=red"]}).status_code == 400
    assert web.post("/api/edit", json={"q": "volume:abc", "set": ["publisher=X"]}).status_code == 400
    assert web.post("/api/edit", json={"q": "series:nains", "set": ["month=13"]}).status_code == 400
    assert web.post("/api/edit", json={"q": "series:nains", "set": ["publisher=X"], "preview": False}).status_code == 403


def test_an_emptied_series_is_refused_and_the_kind_takes_an_album_out_of_a_series_or_into_one(env):
    settings, book, album = env
    web = client(settings, allow_changes=True)
    assert stored(settings, album)["kind"] == "series"
    refused = edit(web, album, preview=False, series="")
    assert refused.status_code == 400 and "series can not be empty" in refused.json()["detail"] and "one-shot" in refused.json()["detail"]
    ask = {"preview": True, "fields": {"title": "Tome trois"}, "kind": "oneshot"}
    shown = web.post(f"/api/albums/{album}/edit", json=ask, headers=HEADERS).json()
    assert shown["changed"] and shown["stored"] is False and "becomes a one-shot" in "\n".join(shown["changes"])
    assert stored(settings, album)["kind"] == "series"  # a preview stores nothing
    done = web.post(f"/api/albums/{album}/edit", json={**ask, "preview": False}, headers=HEADERS)
    assert done.status_code == 200 and done.json()["stored"] is True
    after = stored(settings, album)
    assert after["kind"] == "oneshot" and after["title"] == "Tome trois"
    nameless = web.post(f"/api/albums/{album}/edit", json={"preview": False, "fields": {"series": " "}, "kind": "series"}, headers=HEADERS)
    assert nameless.status_code == 400 and "name of the series" in nameless.json()["detail"]
    joined = web.post(f"/api/albums/{album}/edit", json={"preview": False, "fields": {"series": "Ma série"}, "kind": "series"}, headers=HEADERS)
    assert joined.status_code == 200 and stored(settings, album)["kind"] == "series" and stored(settings, album)["series"] == "Ma série"
    assert web.post(f"/api/albums/{album}/edit", json={"preview": True, "fields": {}, "kind": "trilogy"}, headers=HEADERS).status_code == 400


def test_a_field_is_cleared_by_an_empty_value_and_restore_puts_back_the_sites_value_and_forgets_the_edit(env):
    settings, book, album = env
    web = client(settings, allow_changes=True)
    shown = web.get(f"/api/albums/{album}").json()
    assert isinstance(shown["site"], dict) and "in_use" in shown  # what the form's Restore buttons use
    assert edit(web, album, preview=False, collection="Aventures").status_code == 200
    assert web.get(f"/api/albums/{album}").json()["in_use"]["collection"] == "Aventures"
    assert edit(web, album, preview=False, collection=None).status_code == 200  # an empty box clears it
    assert web.get(f"/api/albums/{album}").json()["in_use"]["collection"] == ""
    assert edit(web, album, preview=False, publisher="Mon éditeur").status_code == 200
    asked = web.post(f"/api/albums/{album}/edit", json={"preview": True, "fields": {}, "restore": ["nonsense"]}, headers=HEADERS)
    assert asked.status_code == 400 and "nonsense" in asked.json()["detail"]
    if shown["site"]:  # an album from the site with its page stored: back to the site's value
        back = web.post(f"/api/albums/{album}/edit", json={"preview": False, "fields": {}, "restore": ["publisher"]}, headers=HEADERS)
        assert back.status_code == 200 and back.json()["stored"] is True and "back to what the site says" in "\n".join(back.json()["changes"])
        assert stored(settings, album)["publisher"] != "Mon éditeur"
    else:  # nothing to go back to: said
        assert web.post(f"/api/albums/{album}/edit", json={"preview": False, "fields": {}, "restore": ["publisher"]}, headers=HEADERS).status_code == 400


def test_a_volume_typed_for_one_of_three_files_of_an_album_changes_only_that_file(env):
    settings, book, album = env
    web = client(settings, allow_changes=True)
    with Library.for_settings(settings) as lib:
        first = lib.files_for_album(album)[0]
        extra = Path(book).parent / "extra.cbz"
        extra.write_bytes(Path(book).read_bytes())
        lib.add_file(str(extra), album)
        second = lib.get_file(str(extra))
    body = {"preview": False, "fields": {"volume": 2}, "only_file": second["id"]}
    seen = web.post(f"/api/albums/{album}/edit", json={**body, "preview": True}, headers=HEADERS).json()
    assert "album of its own" in seen["changes"][0] and stored(settings, album)["volume"] != 2  # the preview says it and stores nothing
    assert web.post(f"/api/albums/{album}/edit", json=body, headers=HEADERS).status_code == 200
    with Library.for_settings(settings, readonly=True) as lib:
        mine, theirs = lib.get_file(str(extra))["album_id"], lib.get_file(first["path"])["album_id"]
        assert mine != album and theirs == album  # this file moved to a copy, the other stays
        assert lib.get_album(mine)["volume"] == 2 and lib.get_album(album)["volume"] != 2
    wrong = web.post(f"/api/albums/{album}/edit", json={**body, "only_file": 99999}, headers=HEADERS)
    assert wrong.status_code == 404
