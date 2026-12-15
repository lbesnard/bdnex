"""The menu at the top right: back up the library now, when the last copy was made, Settings, Paths, Log out."""
import os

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
