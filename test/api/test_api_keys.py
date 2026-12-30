"""The API keys: what each level may do, revoking and ending, how they are sent, and what is kept of them."""

import base64
import json

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

from api.test_api import library, settings  # noqa: E402,F401
from bdnex.api import auth  # noqa: E402
from bdnex.api.app import create_app  # noqa: E402

PAGE = {"X-Requested-With": "bdnex"}
PASSWORD = "s3cret"


def web_for(settings, **kw):
    kw = {"password": PASSWORD, "username": "me", "allow_changes": True, **kw}
    return TestClient(create_app(settings, **kw), base_url="http://localhost")


def basic(name, secret):
    return {"Authorization": "Basic " + base64.b64encode(f"{name}:{secret}".encode()).decode()}


def bearer(value):
    return {"Authorization": "Bearer " + value}


ME = basic("me", PASSWORD)


def make(web, name="tablet", access="read", days=None, by=ME):
    return web.post("/api/keys", json={"name": name, "access": access, "days": days}, headers={**PAGE, **by})


@pytest.fixture
def web(library):
    return web_for(library)


@pytest.fixture
def keys(web):
    return {access: make(web, access, access).json()["key"] for access in auth.ACCESS}


def test_a_key_is_shown_once_and_only_its_hash_is_kept(web, library):
    made = make(web).json()
    assert auth.KEY_SHAPE.fullmatch(made["key"]) and made["access"] == "read" and made["expires"] is None
    path = library.library_path.with_name(library.library_path.name + ".api-keys.json")
    assert made["key"] not in path.read_text() and oct(path.stat().st_mode & 0o777) == "0o600"
    listed = web.get("/api/keys", headers=ME)
    assert made["key"] not in listed.text and auth._digest(made["key"]) not in listed.text
    assert [(k["name"], k["hint"], k["used"]) for k in listed.json()["items"]] == [("tablet", made["key"][-4:], None)]
    assert made["key"] not in web.get("/api/history", headers=ME).text


def test_what_each_level_may_do(web, keys):
    trash, settings_change = ("/api/trash/delete", {"ids": [999]}), ("/api/settings", {"changes": {"import.workers": 2}, "preview": False})
    label = ("/api/version-labels", {"name": "Autres couleurs"})
    expected = {"read": (403, 403, 403), "change": (200, 403, 403), "full": (200, 200, 409)}  # (409: no configuration file here, past the guard)
    for access, codes in expected.items():
        sent = {**PAGE, **bearer(keys[access])}
        assert web.get("/api/stats", headers=sent).status_code == 200
        assert tuple(web.post(url, json=body, headers=sent).status_code for url, body in (label, trash, settings_change)) == codes, access
    refused = web.post(label[0], json=label[1], headers={**PAGE, **bearer(keys["read"])}).json()["detail"]
    assert "`read`" in refused and "`change`" in refused


def test_only_a_full_key_or_a_login_sees_makes_and_revokes_keys(web, keys):
    for access in ("read", "change"):
        sent = {**PAGE, **bearer(keys[access])}
        assert web.get("/api/keys", headers=sent).status_code == 403
        assert make(web, "more", "full", by=bearer(keys[access])).status_code == 403
        assert all(web.delete(f"/api/keys/{key['id']}", headers=sent).status_code == 403 for key in web.get("/api/keys", headers=ME).json()["items"])
    assert make(web, "more", "read", by=bearer(keys["full"])).status_code == 200


@pytest.mark.parametrize("body", [{"command": "trash-empty"}, {"command": "reset"}, {"command": "restore", "backup": "x"}, {"command": "convert", "erase_originals": True}])
def test_a_task_that_cannot_be_taken_back_needs_a_full_key(web, keys, body):
    run = {**body, "preview": False}
    answer = web.post("/api/jobs", json=run, headers={**PAGE, **bearer(keys["change"])})
    assert answer.status_code == 403 and "`full`" in answer.json()["detail"]


def test_a_key_opens_no_more_than_the_server_allows(library):
    key = make(web_for(library), access="full").json()["key"]
    closed = web_for(library, allow_changes=False)
    assert closed.post("/api/version-labels", json={"name": "x"}, headers={**PAGE, **bearer(key)}).status_code == 403
    assert closed.get("/api/overview", headers=bearer(key)).json()["allow_changes"] is False
    web = web_for(library)
    assert web.post("/api/version-labels", json={"name": "x"}, headers=bearer(key)).status_code == 403  # the page's header: a proxy that adds a key adds it for other sites' pages too
    assert web.post("/api/version-labels", json={"name": "x"}, headers={**PAGE, **bearer(key), "Origin": "https://evil.example"}).status_code == 403


def test_a_key_works_after_a_restart_until_it_is_revoked(web, library):
    made = make(web).json()
    again = web_for(library)
    assert again.get("/api/stats", headers=bearer(made["key"])).status_code == 200
    assert again.delete(f"/api/keys/{made['id']}", headers={**PAGE, **ME}).json() == {"revoked": "tablet"}
    assert again.get("/api/stats", headers=bearer(made["key"])).status_code == 401
    assert web_for(library).get("/api/stats", headers=bearer(made["key"])).status_code == 401
    assert again.delete(f"/api/keys/{made['id']}", headers={**PAGE, **ME}).status_code == 404


def test_a_revoked_key_still_sent_by_a_script_locks_nobody_out_but_a_wrong_token_does(web):
    made = make(web).json()
    web.delete(f"/api/keys/{made['id']}", headers={**PAGE, **ME})
    for sent in (bearer(made["key"]), basic("x", made["key"])):
        assert [web.get("/api/stats", headers=sent).status_code for _ in range(auth.MAX_FAILURES + 1)] == [401] * (auth.MAX_FAILURES + 1)
    assert web.get("/api/stats", headers=ME).status_code == 200
    for _ in range(auth.MAX_FAILURES):
        web.get("/api/stats", headers=bearer("guess"))
    assert web.get("/api/stats", headers=ME).status_code == 429


def test_a_reading_app_sends_its_key_as_a_password(library):
    web = web_for(library, password=None, token="tok")
    assert web.get("/opds").headers["www-authenticate"] == "Bearer"
    key = make(web, by=bearer("tok")).json()["key"]
    assert web.get("/opds").headers["www-authenticate"].startswith("Basic")
    assert web.get("/api/stats").headers["www-authenticate"] == "Bearer"
    assert web.get("/opds", headers=basic("anyone", key)).status_code == 200


def test_a_proxy_that_adds_a_key_opens_the_page_with_no_second_login(web, keys):
    """What `docs/guides/docker.md` tells to do behind Authelia: the browser sends nothing, the proxy adds the header to every request."""
    html = {"Accept": "text/html"}
    assert "Log in" in web.get("/", headers=html).text
    page = web.get("/", headers={**html, **bearer(keys["change"])})
    assert page.status_code == 200 and "Log in" not in page.text
    seen = web.get("/api/overview", headers=bearer(keys["change"])).json()
    assert (seen["allow_changes"], seen["access"], seen["login_required"]) == (True, "change", False)
    assert web.get("/api/overview", headers=bearer(keys["read"])).json()["allow_changes"] is False
    assert web.get("/api/settings", headers=bearer(keys["change"])).json()["allow_changes"] is False
    mine = web.get("/api/overview", headers=ME).json()
    assert (mine["allow_changes"], mine["access"], mine["login_required"]) == (True, "full", True)


def test_a_key_is_not_widened_by_the_cookie_of_a_login(web, keys):
    assert web.post("/api/login", json={"username": "me", "password": PASSWORD}, headers=PAGE).status_code == 200
    assert web.get("/api/keys").status_code == 200
    assert web.get("/api/keys", headers=bearer(keys["read"])).status_code == 403


def test_the_history_names_the_key(web, keys):
    web.post("/api/version-labels", json={"name": "Autres couleurs"}, headers={**PAGE, **bearer(keys["change"])})
    who = [item["who"].split("@")[0] for item in web.get("/api/history", headers=ME).json()["items"]]
    assert who[0] == "key change" and who[1] == "me"


def test_a_server_with_no_login_makes_no_key(library):
    web = web_for(library, password=None)
    assert web.get("/api/keys").json()["login"] is False
    answer = make(web, by={})
    assert answer.status_code == 409 and "api.password" in answer.json()["detail"]


@pytest.mark.parametrize("name, access, days", [(" ", "read", None), ("x" * 61, "read", None), ("a", "root", None), ("a", "read", 0), ("a", "read", 3651), ("TABLET", "read", None)])
def test_a_bad_key_is_refused(web, name, access, days):
    make(web)
    assert make(web, name, access, days).status_code == 400
    assert len(web.get("/api/keys", headers=ME).json()["items"]) == 1


# ------------------------------------------------------------------ the store alone
def test_a_key_ends_on_its_day(tmp_path):
    now = [1000.0]
    keys = auth.Keys(tmp_path / "k.json", clock=lambda: now[0])
    value, key = keys.create("a", "read", days=30)
    assert key["expires"] == 1000 + 30 * 86400
    now[0] = key["expires"] - 1
    assert keys.find(value) and not keys.listed()[0]["expired"]
    now[0] += 1
    assert keys.find(value) is None and keys.listed()[0]["expired"]


def test_last_used_is_known_at_once_and_written_now_and_then(tmp_path):
    now, path = [1000.0], tmp_path / "k.json"
    keys = auth.Keys(path, clock=lambda: now[0])
    value, _ = keys.create("a", "read")

    def written():
        return next(iter(json.loads(path.read_text()).values()))["used"]
    keys.find(value)
    assert written() == 1000
    now[0] += auth.USED_EVERY - 1
    keys.find(value)
    assert written() == 1000 and keys.listed()[0]["used"] == now[0]
    now[0] += 1
    keys.find(value)
    assert written() == now[0]


def test_a_key_that_cannot_be_saved_is_not_made(tmp_path):
    keys = auth.Keys(tmp_path / "gone" / "k.json")
    with pytest.raises(OSError):
        keys.create("a", "read")
    assert not keys and keys.listed() == []


def test_revoking_holds_even_when_it_cannot_be_saved(tmp_path, monkeypatch):
    keys = auth.Keys(tmp_path / "k.json")
    value, key = keys.create("a", "read")
    monkeypatch.setattr(auth, "_keep", lambda *a: (_ for _ in ()).throw(OSError("full")))
    with pytest.raises(OSError):
        keys.revoke(key["id"])
    assert keys.find(value) is None


@pytest.mark.parametrize("text", ["{", "[]", '{"x": 1}', '{"x": {"access": "root"}}', '{"x": {"access": "full"}}'])
def test_a_damaged_file_opens_nothing_and_does_not_stop_the_server(tmp_path, text, caplog):
    path = tmp_path / "k.json"
    path.write_text(text)
    assert not auth.Keys(path) and "could not be read" in caplog.text


def test_the_levels_are_in_order():
    assert [[auth.covers(a, b) for b in auth.ACCESS] for a in auth.ACCESS] == [[True, False, False], [True, True, False], [True, True, True]]


@pytest.mark.parametrize("days", [1, 3650])
def test_the_shortest_and_longest_ends_are_accepted(tmp_path, days):
    assert auth.Keys(tmp_path / "k.json").create("a", "read", days)[1]["expires"]
