"""What the review of the web API found: rebinding, the forwarded address, previews, cancels, the config file's mode, the API docs."""

import os
import stat
import threading

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

from api.test_web_settings import conf, env  # noqa: E402,F401
from bdnex.api import jobs, settings_api  # noqa: E402
from bdnex.api.app import create_app  # noqa: E402
from bdnex.config import build_settings  # noqa: E402
from helpers import api_routes  # noqa: E402


def settings_for(tmp_path, **api):
    user = {"config_version": 2, "collection_path": str(tmp_path / "comics"), "library": str(tmp_path / "lib.sqlite")}
    if api:
        user["api"] = api
    return build_settings(user)[0]


def named(settings, name, **kw):
    return TestClient(create_app(settings, **kw), base_url=f"http://{name}")


# ------------------------------------------------------------------------------------------------ DNS rebinding
@pytest.mark.parametrize("name, status", [("localhost:8765", 200), ("127.0.0.1:8765", 200), ("[::1]:8765", 200), ("localhost", 200),
                                          ("evil.example:8765", 400), ("evil.example", 400)])
def test_a_server_on_this_machine_answers_only_to_this_machines_names(tmp_path, name, status):
    assert named(settings_for(tmp_path), name).get("/healthz").status_code == status


def test_allowed_hosts_add_names_and_a_reachable_server_answers_to_any_name_unless_they_are_listed(tmp_path):
    local = settings_for(tmp_path, allowed_hosts=["bdnex.home"])
    assert named(local, "bdnex.home:8765").get("/healthz").status_code == 200 and named(local, "evil.example").get("/healthz").status_code == 400
    assert named(local, "localhost").get("/healthz").status_code == 200  # its own names stay
    open_server = settings_for(tmp_path, host="0.0.0.0")
    assert named(open_server, "anything.example").get("/healthz").status_code == 200  # it cannot know its names
    fenced = settings_for(tmp_path, host="0.0.0.0", allowed_hosts=["bdnex.home"])
    assert named(fenced, "bdnex.home").get("/healthz").status_code == 200 and named(fenced, "evil.example").get("/healthz").status_code == 400


@pytest.mark.parametrize("listed", ["bdnex.example.org", "https://bdnex.example.org/", "BDNEX.example.org:443", "http://bdnex.example.org/some/path"])
def test_an_address_pasted_in_allowed_hosts_works_like_its_name(tmp_path, listed):
    web = named(settings_for(tmp_path, host="0.0.0.0", allowed_hosts=[listed]), "bdnex.example.org")
    assert web.get("/healthz").status_code == 200
    other = named(settings_for(tmp_path, host="0.0.0.0", allowed_hosts=[listed]), "evil.example:8765").get("/healthz")
    assert other.status_code == 400 and "`evil.example`" in other.text and "without https://" in other.text


# ------------------------------------------------------------------------------------------------ the forwarded address
def test_behind_a_proxy_the_last_forwarded_address_is_the_client_so_a_spoofed_first_one_does_not_reset_the_lockout(tmp_path):
    settings = settings_for(tmp_path, behind_proxy=True)
    web = named(settings, "localhost", password="s3cret", username="me")
    wrong = {"Authorization": "Basic bWU6d3Jvbmc="}  # me:wrong
    statuses = [web.get("/api/health", headers={**wrong, "X-Forwarded-For": f"10.0.0.{n}, 203.0.113.9"}).status_code for n in range(7)]
    assert statuses[:5] == [401] * 5 and statuses[5:] == [429, 429]  # one client (the proxy's last entry), however it signs itself


# ------------------------------------------------------------------------------------------------ the body
def test_a_chunked_body_and_a_bad_length_are_refused_not_buffered(tmp_path):
    web = named(settings_for(tmp_path), "localhost")
    assert web.post("/api/login", content=b"{}", headers={"Transfer-Encoding": "chunked", "Content-Length": "2"}).status_code == 411
    assert web.post("/api/login", content=b"{}", headers={"Content-Length": "abc"}).status_code == 400


# ------------------------------------------------------------------------------------------------ the API docs
def test_the_schema_and_the_docs_need_the_login_like_everything_else(tmp_path):
    web = named(settings_for(tmp_path), "localhost", password="s3cret", username="me")
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert web.get(path).status_code == 401, path
    basic = {"Authorization": "Basic bWU6czNjcmV0"}  # me:s3cret
    assert web.get("/openapi.json", headers=basic).status_code == 200 and "/api/albums" in web.get("/openapi.json", headers=basic).json()["paths"]
    assert web.get("/docs", headers=basic).status_code == 200


# ------------------------------------------------------------------------------------------------ jobs
def test_check_fix_as_a_preview_runs_the_check_that_changes_nothing(tmp_path):
    spec = jobs.SPECS["check-fix"]
    assert spec.build({"preview": True}, None)[1] == []  # `check` alone: the command has no -n, this is its preview
    assert spec.build({"preview": False}, None)[1] == ["--fix"]
    assert spec.build({}, None)[1] == []  # a preview is the default


def test_a_batch_name_cannot_be_a_flag():
    spec = jobs.SPECS["undo"]
    for flag in ("--yes", "-n", "-"):
        with pytest.raises(jobs.JobError):
            spec.build({"batch": flag}, None)
    assert "last" in spec.build({"batch": "last"}, None)[1]


def test_a_cancel_is_refused_once_the_run_is_over_and_a_late_one_cannot_leave_the_slot_taken(tmp_path):
    manager = jobs.JobManager(settings_for(tmp_path), store=tmp_path / "jobs.json")
    job = jobs.Job(1, "check", "Check", [])
    job.thread_id = threading.get_ident()
    manager.jobs[1] = job
    job.finishing = True
    assert manager.cancel(1) is False  # nothing is injected into a thread that is putting things away

    class Log:
        calls = 0

        def flush(self):
            Log.calls += 1
            if Log.calls == 1:
                raise KeyboardInterrupt  # a cancel that was already on its way when the run ended

    assert manager._running["library"].acquire(blocking=False)
    job.finishing = False
    manager._finish(job, Log(), "done")
    assert job.status == "done" and job.finished  # the status is not left at "running"
    assert manager._running["library"].acquire(blocking=False)  # and the slot was freed (it is not "busy" for ever)


# ------------------------------------------------------------------------------------------------ the config file
def test_the_settings_editor_keeps_the_mode_of_the_file_and_gives_its_copy_the_same(env, conf):
    settings, book, album = env
    conf.chmod(0o600)  # it holds passwords and tokens
    settings_api.change(settings, conf, {"write.pdf": "tag"}, apply=True)
    assert "pdf: tag" in conf.read_text()
    for path in (conf, conf.with_name(conf.name + ".bak")):
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600, path
    assert not conf.with_name(conf.name + ".tmp").exists()


# ------------------------------------------------------------------------------------------------ no writing route forgets the change guard
def _minimal_body(route):
    """A body that has every required field, so that the request gets past validation to the handler (and its guard)."""
    import typing

    field = getattr(route, "body_field", None)
    if field is None:
        return None
    model = getattr(field, "type_", None) or field.field_info.annotation
    body = {}
    for name, info in model.model_fields.items():
        if not info.is_required():
            continue
        kind = typing.get_origin(info.annotation) or info.annotation
        if kind is typing.Union or str(kind).endswith("UnionType"):
            kind = (lambda a: typing.get_origin(a[0]) or a[0])([a for a in typing.get_args(info.annotation) if a is not type(None)])
        body[name] = {str: "x", int: 1, bool: False, float: 1.0, list: [], dict: {}}.get(kind, "x")
    return body


# What may answer something else than 403 with changes off: previews (they change nothing, so they need no permission) and requests that
# a handler refuses for their content before it comes to the guard. Everything else is a change and must say 403.
NOT_REFUSED_FOR_CHANGES = {"/api/trash/delete", "/api/imports/trash", "/api/albums/{album_id}/edit", "/api/edit", "/api/settings", "/api/paths/preview", "/api/browse/link/plan",
                           "/api/browse/link/apply", "/api/marks", "/api/browse/bulk/form", "/api/browse/after", "/api/browse/decide", "/api/browse/bulk", "/api/browse/trash",
                           "/api/dupes/identical", "/api/jobs"}


def test_every_writing_route_refuses_while_changes_are_off(tmp_path):
    """The guard is asked by each handler (a preview skips it), so a new POST route that forgets would be open to any page that reaches the
    server. This calls every one with a body that validates and changes switched off: it must be 403, except the listed previews."""
    import re

    from bdnex.library import Library

    settings = settings_for(tmp_path)
    Library.for_settings(settings).close()  # a library that exists, so that a handler gets as far as its guard
    app = create_app(settings, allow_changes=False)
    web = TestClient(app, base_url="http://localhost")
    answers, seen = {}, 0
    for route in api_routes(app):
        methods = (getattr(route, "methods", None) or set()) - {"GET", "HEAD", "OPTIONS"}
        if not methods or not hasattr(route, "dependant") or route.path in ("/api/login", "/api/logout"):
            continue
        seen += 1
        path = re.sub(r"\{[^}]+\}", "1", route.path)
        for method in methods:
            answers[route.path] = web.request(method, path, headers={"X-Requested-With": "bdnex"}, json=_minimal_body(route)).status_code
    assert seen >= 40  # (all of them, not the few an unfinished walk would find)
    forgot = {path: code for path, code in answers.items() if code != 403 and path not in NOT_REFUSED_FOR_CHANGES}
    assert not forgot, f"these writing routes did not refuse while changes are off (a missing `can_change`?): {forgot}"


# ------------------------------------------------------------------------------------------------ a busy library
def test_a_locked_library_answers_busy_and_try_again_not_a_server_error(tmp_path, monkeypatch):
    import sqlite3

    from bdnex.library import Library

    settings = settings_for(tmp_path)
    Library.for_settings(settings).close()
    web = TestClient(create_app(settings), base_url="http://localhost")

    def locked(self):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(Library, "stats", locked)
    answer = web.get("/api/overview")
    assert answer.status_code == 503 and "busy" in answer.json()["detail"] and answer.headers["retry-after"] == "5"
    monkeypatch.setattr(Library, "stats", lambda self: (_ for _ in ()).throw(sqlite3.OperationalError("no such table: nothing")))
    with pytest.raises(sqlite3.OperationalError, match="no such table"):  # any other database error is still an error, never hidden as "busy"
        web.get("/api/overview")
