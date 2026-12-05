"""The Library view's Actions menu: tasks limited to the ticked files or to the view (the `fileid:` term every task already takes)."""
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from test_web_more import client, env, wait  # noqa: E402,F401

STATIC = Path(__file__).resolve().parents[2] / "bdnex" / "api" / "static"


@pytest.mark.parametrize("command, extra, preview", [
    ("write", {}, True), ("move", {}, True), ("repair", {}, True), ("convert", {"formats": ["pdf"]}, True),
    ("komga-show", {}, False), ("komga-push", {"only": "books"}, True), ("reparse", {}, True), ("update", {}, True),
])
def test_every_action_of_the_menu_is_a_task_that_takes_the_files_as_a_query(env, command, extra, preview):
    settings, _, _ = env
    web = client(settings, allow_changes=True)
    got = web.post("/api/jobs", json={"command": command, "query": ["fileid:3,5"], **extra})
    assert got.status_code == 200, got.text
    arguments = got.json()["arguments"]
    assert arguments.count("fileid:3,5") == 1 and ("-n" in arguments) == preview  # a preview unless the task only reads
    wait(web, got.json()["id"])


def test_the_menu_lists_only_tasks_the_server_has_and_the_album_window_has_a_komga_button():
    script = (STATIC / "library.js").read_text()
    from bdnex.api.jobs import SPECS

    commands = [c for c in __import__("re").findall(r'\{ command: "([a-z-]+)"', script) if c != "trash"]  # (the trash is not a task: its own route, `/api/browse/trash`)
    assert commands and all(c in SPECS and "query" in SPECS[c].fields for c in commands)
    assert 'command: "trash"' in script and "/api/browse/trash" in script
    assert "komgaButton(f.id)" in (STATIC / "app.js").read_text()
