"""One method says how many processes every tool starts (`bdnex.parallel.workers_for`), and it looks at what the whole machine has free."""

import os
import re
from pathlib import Path

from bdnex import parallel
from bdnex.importer import pipeline


def _host(monkeypatch, tmp_path, available_mb):
    meminfo = tmp_path / "meminfo"
    meminfo.write_text(f"MemAvailable:   {available_mb * 1024} kB\n")
    monkeypatch.setattr(pipeline, "_MEMINFO", str(meminfo))
    monkeypatch.setattr(pipeline, "_CGROUP", str(tmp_path / "no-container"))
    monkeypatch.setattr(os, "cpu_count", lambda: 8)


def test_the_common_method_counts_the_file_and_what_a_worker_holds_besides(monkeypatch, tmp_path):
    _host(monkeypatch, tmp_path, 4000)
    assert parallel.workers_for(0) == 7  # no file known: the CPUs less one, the memory (4000 - 500) // 300 allows 11
    assert parallel.workers_for(0, 100 * 2 ** 20) == 7 and parallel.workers_for(0, 100 * 2 ** 20, copies=3) == 5  # 300 + 300 = 600 MB each
    assert parallel.workers_for(0, 1000 * 2 ** 20, copies=3) == 1  # 3.3 GB each
    assert parallel.workers_for(3, 1000 * 2 ** 20, copies=3) == 3  # a number you set is yours
    _host(monkeypatch, tmp_path, 518)
    assert parallel.workers_for(0) == 1 and parallel.workers_for(0, 5 * 2 ** 20) == 1  # a host with 0.5 GB left: one at a time, whatever the files


def test_check_quality_counts_the_files_it_reads_and_the_machine(monkeypatch, tmp_path):
    """`check --quality` called auto_workers() with no files: it never lowered the number for memory."""
    from bdnex.organizer import organizer as org

    _host(monkeypatch, tmp_path, 518)
    monkeypatch.setattr(org.os, "cpu_count", lambda: 8)
    assert org.auto_workers() == 4  # (nothing known of the files: the usual, as before)
    assert org.auto_workers([{"size": 10 * 2 ** 20}] * 6) == 1


def test_the_cover_hashes_of_the_duplicates_follow_the_machine_unless_you_set_a_number(monkeypatch, tmp_path):
    from bdnex.library import AlbumInfo, Library, health

    seen = []
    monkeypatch.setattr(parallel, "map_ordered", lambda function, items, workers: seen.append(workers) or iter(()))
    _host(monkeypatch, tmp_path, 518)
    lib = Library(tmp_path / "l.sqlite", root=str(tmp_path))
    try:
        album = lib.add_album(AlbumInfo("bedetheque", "1", "Un", language="fr"))
        for n in range(5):
            path = tmp_path / f"{n}.cbz"
            path.write_bytes(b"x" * 50)
            lib.add_file(str(path), album)
        health.duplicates(lib, compute_covers=True, workers=4, fit_memory=True)  # (workers=4: what the CPUs say)
        health.duplicates(lib, compute_covers=True, workers=4, fit_memory=False)  # a number you set: used as it is
    finally:
        lib.close()
    assert seen == [1, 4]


def test_no_tool_counts_the_processes_to_start_on_its_own():
    """A tool that forks workers asks `parallel.workers_for`; `resolve_workers` is only called by it, by the import's matching (which knows what its model weighs)
    and by the pipeline itself."""
    root = Path(pipeline.__file__).resolve().parents[1]
    allowed = {"importer/pipeline.py", "parallel.py", "importer/session.py"}
    offenders = []
    for path in root.rglob("*.py"):
        relative = path.relative_to(root).as_posix()
        if relative in allowed:
            continue
        if re.search(r"\bresolve_workers\(", path.read_text()):
            offenders.append(relative)
    assert offenders == []
