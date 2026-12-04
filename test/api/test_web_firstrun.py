"""The first run: the Overview says whether the album list is downloaded, and the page offers the three steps (checked for real in a browser)."""
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

from bdnex.api.app import create_app  # noqa: E402
from bdnex.config import build_settings  # noqa: E402
from bdnex.library import Library  # noqa: E402

STATIC = Path(__file__).resolve().parents[2] / "bdnex" / "api" / "static"


def test_the_overview_says_how_many_albums_the_downloaded_list_has(tmp_path):
    settings = build_settings({"config_version": 2, "collection_path": str(tmp_path / "c"), "library": str(tmp_path / "lib.sqlite")})[0]
    with Library.for_settings(settings) as lib:
        pass
    web = TestClient(create_app(settings), base_url="http://localhost")
    first = web.get("/api/overview").json()
    assert first["album_list"] == 0 and first["files"] == 0
    with Library.for_settings(settings) as lib:
        lib.set_meta("sitemap_albums", "370000")  # what `init` stores
    assert web.get("/api/overview").json()["album_list"] == 370000  # read at every call: the first answer is not kept


def test_the_first_run_dialog_has_its_steps_and_runs_real_jobs_with_a_progress_bar():
    app, css = (STATIC / "app.js").read_text(), (STATIC / "app.css").read_text()
    dialog = app[app.index("function firstRun()"):app.index("function askChoice")]
    assert "!o.album_list" in dialog  # the first step only when the list is missing
    assert 'command: "init", queue: true, preview: false' in dialog  # init has no preview: without it the job is refused
    assert 'steps: ["match"], auto: "all", files: "database_only"' in dialog and 'steps: ["fetch"]' in dialog  # no comic file changes; nothing is asked
    assert "<progress" in dialog.replace('el("progress"', "<progress") and "jobProgress(" in dialog and '"Skip"' in dialog and '"Not now"' in dialog
    assert "o.files === 0 && !o.busy && !skipped" in app and "app.firstRunAsked" in app  # an empty library, once, not while a job runs, not when closed before
    assert 'class: "panel setup"' in app and "dialog.firstrun" in css  # the Overview card opens it again
    assert "...(o.allow_changes ? [] :" in dialog  # a null child would print "null"


def test_the_progress_of_a_task_is_read_from_its_last_percent():
    import json
    import subprocess

    js = (STATIC / "app.js").read_text()
    start = js.index("function jobProgress(job)")
    code = js[start:js.index("function firstRun()")]
    script = code + 'console.log(JSON.stringify([jobProgress({lines: ["x", "Album list (bedetheque) [██░░░░] 30%  17/56", "Series index [█░] 120%"]}),' \
        ' jobProgress({lines: ["no percent here"]}), jobProgress({lines: []})]))'
    try:
        done = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=20)
    except FileNotFoundError:
        pytest.skip("node is not installed")
    got = json.loads(done.stdout)
    assert got[0] == {"percent": 100, "text": "Series index 120%"}  # the last one counts, and never more than 100
    assert got[1] == {"percent": None, "text": "no percent here"} and got[2] == {"percent": None, "text": ""}
