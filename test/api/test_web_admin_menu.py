"""The menu at the top right: back up the library now, when the last copy was made, Settings, Paths, Log out."""
import os
import time

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from api.test_web_features import HEADERS, client, env, wait  # noqa: E402,F401
from bdnex.library import backup  # noqa: E402

from pathlib import Path  # noqa: E402

STATIC = Path(__file__).resolve().parents[2] / "bdnex" / "api" / "static"


def test_the_copies_of_the_library_are_listed_newest_first_with_what_backup_says(env):
    settings, book, album = env
    folder = backup.folder_of(settings)
    folder.mkdir(parents=True, exist_ok=True)
    for n, name in enumerate(("bdnex-20261201-000000.sqlite.gz", "bdnex-20261202-000000.sqlite.gz")):
        copy = folder / name
        copy.write_bytes(b"x" * (1000 + n))
        os.utime(copy, (1_700_000_000 + n * 86400, 1_700_000_000 + n * 86400))
    (folder / "bdnex-20261203-000000.sqlite.tmp-wal").write_bytes(b"not a copy")  # what a copy in the making leaves: never listed
    got = client(settings).get("/api/backups").json()
    assert [c["name"] for c in got["copies"]] == ["bdnex-20261202-000000.sqlite.gz", "bdnex-20261201-000000.sqlite.gz"]
    assert got["copies"][0]["size"] == 1001 and got["folder"] == str(folder)
    assert got["enabled"] is True and got["every_hours"] == settings.backup.every_hours and got["keep_days"] == settings.backup.keep_days and got["error"] is None


def test_a_backup_is_a_task_the_page_can_start_and_a_read_only_server_refuses_it(env):
    settings, book, album = env
    web = client(settings)
    refused = web.post("/api/jobs", json={"command": "backup", "preview": False}, headers=HEADERS)
    assert refused.status_code == 403 and "api.allow_changes" in refused.json()["detail"]  # it writes a file: not on a read-only server
    allowed = client(settings, allow_changes=True)
    started = allowed.post("/api/jobs", json={"command": "backup", "preview": False, "queue": True}, headers=HEADERS)
    assert started.status_code == 200
    job = wait(allowed, started.json()["id"])
    assert job["status"] == "done" and job["arguments"] == []  # (a library this small is "nothing to protect": it says so, and fails nothing)


def test_the_menu_holds_the_backup_settings_paths_and_log_out_and_the_side_bar_no_longer_lists_the_two_pages():
    page, script, css = ((STATIC / n).read_text() for n in ("index.html", "app.js", "app.css"))
    assert 'id="admin-menu"' in page and 'id="admin-items"' in page and 'id="logout-top"' not in page
    for item in ("Back up the library now", "Database", 'class: "admin-sub"', 'href: "#/settings"', 'href: "#/paths"', "Log out"):
        assert item in script
    assert 'MENU_VIEWS = ["settings", "paths"]' in script and "filter(([id]) => !MENU_VIEWS.includes(id))" in script  # still routes, no longer in the side bar
    assert 'command: "backup", queue: true, preview: false' in script and 'api("/api/backups")' in script
    assert ".admin-menu .menu {" in css


def test_the_backup_button_shows_a_wheel_while_it_runs_a_tick_when_done_and_is_free_again():
    script, css = (STATIC / "app.js").read_text(), (STATIC / "app.css").read_text()
    assert 'phase === "running" ? [el("span", { class: "spin"' in script and 'class: "tick"' in script and "backupState" in script
    assert 'disabled: phase === "running"' in script and 'if (backupState.phase === "running") return;' in script  # not twice at once, and again as soon as it is over
    assert 'top.classList.toggle("busy"' in script and ".admin-menu > summary.busy::after" in css and ".admin-menu > summary.done::after" in css  # the gear shows it with the menu closed
    assert 'setTimeout(() => setBackup("idle"), 9000)' in script


def test_restore_is_a_task_that_takes_only_the_name_of_a_copy_runs_alone_and_a_read_only_server_refuses_it(env):
    from bdnex.api import jobs

    settings, book, album = env
    name = "bdnex-20261201-000000.sqlite.gz"
    assert jobs.SPECS["restore"].exclusive is True and jobs.SPECS["restore"].listed is False
    _, argv = jobs.SPECS["restore"].build({"backup": name}, settings)
    assert argv == ["--restore", name, "--force"]
    for bad in ("", "../../etc/passwd", "--list", None):
        with pytest.raises(jobs.JobError):
            jobs.SPECS["restore"].build({"backup": bad}, settings)
    refused = client(settings).post("/api/jobs", json={"command": "restore", "backup": name, "preview": False}, headers=HEADERS)
    assert refused.status_code == 403
    allowed = client(settings, allow_changes=True)
    started = allowed.post("/api/jobs", json={"command": "restore", "backup": name, "preview": False, "queue": True}, headers=HEADERS)
    assert started.status_code == 200
    job = wait(allowed, started.json()["id"])
    assert job["status"] == "failed"  # (there is no such copy: said, and nothing changed)


def test_the_restore_button_is_always_in_the_database_menu_grey_until_there_is_a_copy_and_it_asks_first():
    script = (STATIC / "app.js").read_text()
    assert 'class: "admin-restore", disabled: true' in script and 'el("option", { value: "" }, "No copy yet")' in script
    assert 'el("div", { class: "admin-restore-box" }, pick, go)' in script  # drawn whatever the state of the backup button
    assert "restore.pick.disabled = restore.go.disabled = !canChange();" in script
    assert script.index("await askYes(`Put the library back") < script.index('command: "restore"')
