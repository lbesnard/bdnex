"""The API keys: what each right opens, revoking and ending, how they are sent, and what is kept of them."""

import base64
import json
import re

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


READ = [right for right in auth.RIGHTS if right.endswith(":read")]
KINDS = {"opds": ["opds:read"], "read": READ, "change": READ + ["library:write", "tasks:write"], "settings": ["settings:write"], "full": auth.RIGHTS}


def make(web, name="tablet", access="read", days=None, by=ME):
    return web.post("/api/keys", json={"name": name, "rights": KINDS[access] if isinstance(access, str) else access, "days": days}, headers={**PAGE, **by})


@pytest.fixture
def web(library):
    return web_for(library)


@pytest.fixture
def keys(web):
    return {access: make(web, access, access).json()["key"] for access in KINDS}


def test_a_key_is_shown_once_and_only_its_hash_is_kept(web, library):
    made = make(web).json()
    assert auth.KEY_SHAPE.fullmatch(made["key"]) and made["rights"] == READ and made["expires"] is None
    path = library.library_path.with_name(library.library_path.name + ".api-keys.json")
    assert made["key"] not in path.read_text() and oct(path.stat().st_mode & 0o777) == "0o600"
    listed = web.get("/api/keys", headers=ME)
    assert made["key"] not in listed.text and auth._digest(made["key"]) not in listed.text
    assert [(k["name"], k["hint"], k["used"]) for k in listed.json()["items"]] == [("tablet", made["key"][-4:], None)]
    assert made["key"] not in web.get("/api/history", headers=ME).text


def test_what_each_kind_of_key_may_change(web, keys):
    label, trash = ("/api/version-labels", {"name": "Autres couleurs"}), ("/api/trash/delete", {"ids": [999]})
    options, tasks = ("/api/settings", {"changes": {"import.workers": 2}, "preview": False}), ("/api/jobs", {"command": "nope", "preview": False})
    expected = {"opds": (403, 403, 403, 403), "read": (403, 403, 403, 403), "change": (200, 403, 403, 400), "settings": (403, 403, 409, 403),
                "full": (200, 200, 409, 400)}  # (409: no configuration file here; 400: no such task: both are past the guard)
    for kind, codes in expected.items():
        sent = {**PAGE, **bearer(keys[kind])}
        assert tuple(web.post(url, json=body, headers=sent).status_code for url, body in (label, trash, options, tasks)) == codes, kind
    refused = web.post(label[0], json=label[1], headers={**PAGE, **bearer(keys["read"])}).json()["detail"]
    assert "`library:write`" in refused


def test_a_key_for_a_reading_app_opens_the_catalogue_and_what_it_links_to_and_nothing_else(web, keys):
    sent = basic("tablet", keys["opds"])
    listing = web.get("/opds/series", headers=sent)
    assert listing.status_code == 200
    feed = web.get("/opds/recent", headers=sent).text
    links = {link for link in re.findall(r'href="([^"]+)"', feed) if link.startswith("/")}
    assert any(link.endswith("/download") for link in links) and any("/cover" in link for link in links)
    assert all(web.get(link.replace("&amp;", "&"), headers=sent).status_code != 403 for link in links)
    for url in ("/api/stats", "/api/files", "/api/albums/1", "/api/overview", "/api/settings", "/api/jobs", "/api/keys", "/api/history"):
        assert web.get(url, headers=sent).status_code == 403, url


def test_every_route_is_in_an_area_and_a_key_with_no_right_there_is_refused(web, keys):
    """A new route that nobody put in an area is closed to every key (`auth.area_of`): name it in `auth.WHERE`."""
    def routes(items):
        for item in items:
            if hasattr(item, "methods"):
                yield item.path
            elif hasattr(item, "original_router"):
                yield from routes(item.original_router.routes)
    paths = set(routes(web.app.routes)) - {"/healthz", "/api/login", "/api/logout"}
    assert len(paths) > 80 and {path for path in paths if path not in auth.ANY and auth.area_of(path) is None} == set()
    assert auth.area_of("/api/brand-new") is None and not auth.may_read(frozenset(auth.RIGHTS), "/api/brand-new")
    assert set(auth.ALSO) <= paths and set(auth.WHERE.values()) | {"delete"} == set(auth.AREAS)


def test_reading_is_by_area_too(web, keys):
    settings_key = bearer(keys["settings"])
    assert web.get("/api/settings", headers=settings_key).json()["allow_changes"] is True
    assert web.get("/api/stats", headers=settings_key).status_code == 403
    library_key = bearer(make(web, "lib", ["library:write"]).json()["key"])
    assert web.get("/api/stats", headers=library_key).status_code == 200 and web.get("/api/settings", headers=library_key).status_code == 403
    assert web.get("/api/jobs", headers=library_key).status_code == 403 and web.get("/api/jobs/99", headers=library_key).status_code == 404  # its own queued change


def test_writing_brings_reading_and_the_rights_are_kept_in_order():
    assert auth.rights_of(["tasks:write", "library:write", "opds:read"]) == ["opds:read", "library:read", "library:write", "tasks:read", "tasks:write"]


def test_only_a_login_or_a_key_with_that_right_sees_makes_and_revokes_keys(web, keys):
    for access in ("read", "change", "settings"):
        sent = {**PAGE, **bearer(keys[access])}
        assert web.get("/api/keys", headers=sent).status_code == 403
        assert make(web, "more", "opds", by=bearer(keys[access])).status_code == 403
        assert all(web.delete(f"/api/keys/{key['id']}", headers=sent).status_code == 403 for key in web.get("/api/keys", headers=ME).json()["items"])
    assert make(web, "more", "full", by=bearer(keys["full"])).status_code == 200


def test_a_key_makes_no_key_that_may_do_more_than_itself(web):
    maker = bearer(make(web, "maker", ["keys:write", "library:read"]).json()["key"])
    assert make(web, "a", ["library:read"], by=maker).status_code == 200
    refused = make(web, "b", ["library:write"], by=maker)
    assert refused.status_code == 403 and "`library:write`" in refused.json()["detail"]


@pytest.mark.parametrize("body", [{"command": "trash-empty"}, {"command": "reset"}, {"command": "restore", "backup": "x"}, {"command": "convert", "erase_originals": True}])
def test_a_task_that_cannot_be_taken_back_needs_that_right_too(web, keys, body):
    answer = web.post("/api/jobs", json={**body, "preview": False}, headers={**PAGE, **bearer(keys["change"])})
    assert answer.status_code == 403 and "`delete:write`" in answer.json()["detail"]
    alone = bearer(make(web, "alone", ["delete:write"]).json()["key"])
    assert "`tasks:read`" in web.post("/api/jobs", json={**body, "preview": False}, headers={**PAGE, **alone}).json()["detail"]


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
    assert (seen["allow_changes"], seen["changes_on"], seen["rights"], seen["login_required"]) == (True, True, sorted(KINDS["change"]), False)
    assert web.get("/api/overview", headers=bearer(keys["read"])).json()["allow_changes"] is False
    assert web.get("/api/settings", headers=bearer(keys["change"])).json()["allow_changes"] is False
    mine = web.get("/api/overview", headers=ME).json()
    assert (mine["allow_changes"], mine["rights"], mine["login_required"]) == (True, sorted(auth.RIGHTS), True)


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


@pytest.mark.parametrize("name, access, days", [(" ", "read", None), ("x" * 61, "read", None), ("a", ["root"], None), ("a", [], None), ("a", "read", 0), ("a", "read", 3651), ("TABLET", "read", None)])
def test_a_bad_key_is_refused(web, name, access, days):
    make(web)
    assert make(web, name, access, days).status_code == 400
    assert len(web.get("/api/keys", headers=ME).json()["items"]) == 1


# ------------------------------------------------------------------ the store alone
def test_a_key_ends_on_its_day(tmp_path):
    now = [1000.0]
    keys = auth.Keys(tmp_path / "k.json", clock=lambda: now[0])
    value, key = keys.create("a", ["library:read"], days=30)
    assert key["expires"] == 1000 + 30 * 86400
    now[0] = key["expires"] - 1
    assert keys.find(value) and not keys.listed()[0]["expired"]
    now[0] += 1
    assert keys.find(value) is None and keys.listed()[0]["expired"]


def test_last_used_is_known_at_once_and_written_now_and_then(tmp_path):
    now, path = [1000.0], tmp_path / "k.json"
    keys = auth.Keys(path, clock=lambda: now[0])
    value, _ = keys.create("a", ["library:read"])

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
        keys.create("a", ["library:read"])
    assert not keys and keys.listed() == []


def test_revoking_holds_even_when_it_cannot_be_saved(tmp_path, monkeypatch):
    keys = auth.Keys(tmp_path / "k.json")
    value, key = keys.create("a", ["library:read"])
    monkeypatch.setattr(auth, "_keep", lambda *a: (_ for _ in ()).throw(OSError("full")))
    with pytest.raises(OSError):
        keys.revoke(key["id"])
    assert keys.find(value) is None


@pytest.mark.parametrize("text", ["{", "[]", '{"x": 1}', '{"x": {"rights": ["opds:read"]}}', '{"x": {"id": "1", "name": "a", "hint": "x", "created": 1, "expires": null, "used": null, "rights": ["root"]}}'])
def test_a_damaged_file_opens_nothing_and_does_not_stop_the_server(tmp_path, text, caplog):
    path = tmp_path / "k.json"
    path.write_text(text)
    assert not auth.Keys(path) and "could not be read" in caplog.text


@pytest.mark.parametrize("days", [1, 3650])
def test_the_shortest_and_longest_ends_are_accepted(tmp_path, days):
    assert auth.Keys(tmp_path / "k.json").create("a", ["library:read"], days)[1]["expires"]
