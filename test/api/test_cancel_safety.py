"""Cancel in the middle of a big move + convert: afterwards every file is either untouched or finished, the library agrees with the disk, and nothing
is still working when the task says it is cancelled."""

import multiprocessing
import os
import time
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from conftest import make_image_bytes  # noqa: E402
from helpers import rar4  # noqa: E402

from bdnex.api.jobs import JobManager  # noqa: E402
from bdnex.config import load_config  # noqa: E402
from bdnex.library import AlbumInfo, Library, SeriesInfo  # noqa: E402
from bdnex.library.hashing import file_md5  # noqa: E402
from bdnex.organizer.organizer import Organizer  # noqa: E402
from bdnex.parallel import can_fork  # noqa: E402

pytestmark = pytest.mark.skipif(not can_fork(), reason="workers are forked")
FILES = 90


def setup(tmp_path, monkeypatch, workers):
    comics = tmp_path / "comics"
    (comics / "inbox").mkdir(parents=True)
    conf = tmp_path / "bdnex.yaml"
    conf.write_text(f"config_version: 2\ncollection_path: {comics}\nlibrary: {tmp_path / 'lib.sqlite'}\nwrite:\n  workers: {workers}\n  delete_original: 'yes'\nbackup:\n  enabled: false\napi:\n  allow_changes: true\n")
    monkeypatch.setenv("BDNEX_CONFIG", str(conf))
    settings = load_config().settings
    settings.api.allow_changes = True
    originals = {}
    with Library.for_settings(settings) as lib:
        series = SeriesInfo("bedetheque", "1", "Nains")
        for n in range(1, FILES + 1):
            path = comics / "inbox" / f"nains {n:03d}.cbr"
            path.write_bytes(rar4([(f"{page}.png", make_image_bytes((n, page * 60, 30))) for page in range(3)]))
            album = lib.add_album(AlbumInfo("bedetheque", str(n), f"Tome {n}", series=series, volume=n, language="fr"))
            lib.add_file(str(path), album)
            originals[n] = (str(path), file_md5(str(path)))
    return settings, originals


def wait_for(condition, seconds=120):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "it never happened"
        time.sleep(0.05)


def converted(settings):
    return len(list(Path(settings.collection_path, "Series").rglob("*.cbz"))) if Path(settings.collection_path, "Series").exists() else 0


def check_every_file(settings, originals, job):
    """Each file is wholly one thing or wholly the other, on disk and in the library."""
    out = "\n".join(job.lines[-30:])
    assert job.status == "cancelled", out
    on_disk = {str(p) for p in Path(settings.collection_path).rglob("*") if p.is_file() and ".bdnex-trash" not in p.parts}
    with Library.for_settings(settings, readonly=True) as lib:
        rows = {row["volume"]: row for row in lib.query([], files=True)}
        assert len(rows) == FILES
        untouched = finished = 0
        wrong = []
        for n, (old, md5) in originals.items():
            row = rows[n]
            if row["path"] == old:
                untouched += 1
                if not os.path.exists(old) or file_md5(old) != md5:
                    wrong.append(f"{n}: the library has the original, the disk does not")
            else:
                finished += 1
                if not row["path"].endswith(".cbz") or not os.path.exists(row["path"]):
                    wrong.append(f"{n}: the library has {row['path']}, which is not a CBZ on the disk")
                elif os.path.exists(old):
                    wrong.append(f"{n}: converted, but the original was not put away")
                elif not lib.get_file(row["path"]).get("written_at"):
                    wrong.append(f"{n}: converted, but not noted as written")
        known = {row["path"] for row in rows.values()}
        wrong += [f"on the disk, unknown to the library: {path}" for path in sorted(on_disk - known)]
    assert wrong == [], f"{len(wrong)} problem(s):\n" + "\n".join(wrong[:15]) + "\n--- task output\n" + out
    return untouched, finished


def over(job):
    wait_for(lambda: job.status not in ("queued", "running"))


def test_cancel_halfway_through_90_files_with_two_workers(tmp_path, monkeypatch):
    settings, originals = setup(tmp_path, monkeypatch, workers=2)
    real = Organizer._build

    def slower(self, *args, **kwargs):  # (the workers are forked: they have this too)
        time.sleep(0.15)
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Organizer, "_build", slower)
    jobs = JobManager(settings)
    job = jobs.start("move", {"preview": False}, allow_changes=True)
    wait_for(lambda: converted(settings) >= 30 or job.status not in ("queued", "running"))
    assert jobs.cancel(job.id)
    over(job)
    assert not multiprocessing.active_children()
    untouched, finished = check_every_file(settings, originals, job)
    assert untouched > 0 and finished >= 30


def test_pressing_cancel_again_does_not_leave_workers_converting(tmp_path, monkeypatch):
    settings, originals = setup(tmp_path, monkeypatch, workers=2)
    real = Organizer._build

    def slow(self, *args, **kwargs):
        time.sleep(1.5)
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Organizer, "_build", slow)
    jobs = JobManager(settings)
    job = jobs.start("move", {"preview": False}, allow_changes=True)
    wait_for(lambda: converted(settings) >= 2 or job.status not in ("queued", "running"))
    assert jobs.cancel(job.id)
    time.sleep(0.8)  # nothing seems to happen (the files in progress take a while): the button is pressed again
    jobs.cancel(job.id)
    over(job)
    still = multiprocessing.active_children()
    count = converted(settings)
    wait_for(lambda: not multiprocessing.active_children())
    assert not still, f"the task said cancelled while {len(still)} worker(s) were still running ({count} files done then, {converted(settings)} now)"
    check_every_file(settings, originals, job)


def test_cancel_between_the_new_file_and_the_library_update(tmp_path, monkeypatch):
    """One worker: the worst moment. The CBZ is in place and the library does not know yet."""
    settings, originals = setup(tmp_path, monkeypatch, workers=1)
    real = Organizer._update_library
    calls, there = [], []

    def held(self, *args, **kwargs):
        calls.append(1)
        if len(calls) == 5:
            there.append(1)
            for _ in range(40):  # in small steps: a cancel can arrive in here
                time.sleep(0.02)
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Organizer, "_update_library", held)
    jobs = JobManager(settings)
    job = jobs.start("move", {"preview": False}, allow_changes=True)
    wait_for(lambda: there or job.status not in ("queued", "running"))
    assert jobs.cancel(job.id)
    over(job)
    check_every_file(settings, originals, job)


def test_a_cancel_does_not_wait_for_an_answer_that_will_never_come():
    """A file that asks a question is half done too, as far as the cancel knows: the question gives up."""
    import threading

    from bdnex import stopping
    from bdnex.api.jobs import Job

    job = Job(1, "move", "Move", [])
    ended = []

    def task():
        try:
            with stopping.finish_first():
                job.ask({"kind": "select", "message": "Keep which one?"})
        except KeyboardInterrupt:
            ended.append("cancelled")

    thread = threading.Thread(target=task, daemon=True)
    thread.start()
    wait_for(lambda: job.question is not None, 10)
    stopping.interrupt(thread.ident)
    thread.join(10)
    assert ended == ["cancelled"] and job.question is None
    assert not stopping.asked() and thread.ident not in stopping._waiting and thread.ident not in stopping._inside
