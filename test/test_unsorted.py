"""The holding folder (files of a source that nothing could be matched to) and clearing the import folders of what was copied."""

import os
import shutil
import time
from pathlib import Path
import zipfile

import pytest
import yaml

pytest.importorskip("fastapi")

from api.test_web_features import env  # noqa: E402,F401
from api.test_web_more import HEADERS, client  # noqa: E402
from bdnex import trash  # noqa: E402
from bdnex.config import build_settings  # noqa: E402
from bdnex.importer import unsorted  # noqa: E402
from bdnex.importer.session import ImportSession  # noqa: E402
from bdnex.importer.session_types import SKIPPED, ImportReport, ImportResult  # noqa: E402
from bdnex.library import Library  # noqa: E402


def world(settings, tmp_path, mode, unsorted_name="_unsorted", monkeypatch=None):
    inbox = tmp_path / "inbox"
    inbox.mkdir(exist_ok=True)
    user = {"config_version": 2, "collection_path": str(settings.collection_path), "library": str(settings.library_path),
            "import": {"sources": [{"path": str(inbox), "mode": mode, "name": "nas"}], "unsorted": unsorted_name}}
    if monkeypatch is not None:  # the tasks of the page run the command, which reads the configuration file
        conf = tmp_path / "with-source.yaml"
        conf.write_text(yaml.safe_dump(user))
        monkeypatch.setenv("BDNEX_CONFIG", str(conf))
    return build_settings(user)[0], inbox


def comic(folder, name, text="page"):
    folder.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(folder / name, "w") as z:
        z.writestr("1.jpg", text.encode() * 20)
    return folder / name


def test_a_file_of_a_move_source_is_moved_to_the_holding_folder_and_recorded_without_an_album(env, tmp_path):
    settings, _, _ = env
    on, inbox = world(settings, tmp_path, "move")
    stuck = comic(inbox / "Some series", "mystery.cbz")
    with Library.for_settings(on) as lib:
        put = unsorted.park(lib, on, str(stuck))
        assert put["how"] == "moved" and put["path"] == str(Path(on.collection_path) / "_unsorted" / "nas" / "Some series" / "mystery.cbz")
        assert os.path.exists(put["path"]) and not stuck.exists()
        assert not (inbox / "Some series").exists()  # the folder it left empty goes, the source itself stays
        assert inbox.exists()
        row = lib.get_file(put["path"])
        assert row is not None and row["album_id"] is None


def test_a_file_of_a_copy_source_is_copied_and_the_original_stays_and_is_remembered(env, tmp_path):
    settings, _, _ = env
    on, inbox = world(settings, tmp_path, "copy")
    stuck = comic(inbox, "mystery.cbz")
    before = stuck.read_bytes()
    with Library.for_settings(on) as lib:
        put = unsorted.park(lib, on, str(stuck))
        assert put["how"] == "copied" and stuck.read_bytes() == before  # the original is not touched
        assert lib.get_origin(str(stuck))["path"] == put["path"]  # so the source is not read again
        with pytest.raises(unsorted.Refused):
            unsorted.park(lib, on, str(stuck))  # already copied


def test_nothing_is_parked_without_a_holding_folder_outside_a_source_or_for_a_missing_file(env, tmp_path):
    settings, _, _ = env
    on, inbox = world(settings, tmp_path, "move", unsorted_name="")
    stuck = comic(inbox, "a.cbz")
    with Library.for_settings(on) as lib:
        with pytest.raises(unsorted.Refused, match="no holding folder"):
            unsorted.park(lib, on, str(stuck))
    on, inbox = world(settings, tmp_path, "move")
    elsewhere = comic(tmp_path / "elsewhere", "b.cbz")
    with Library.for_settings(on) as lib:
        with pytest.raises(unsorted.Refused, match="not under an import source"):
            unsorted.park(lib, on, str(elsewhere))
        with pytest.raises(unsorted.Refused, match="not a comic file"):
            unsorted.park(lib, on, str(inbox / "missing.cbz"))
    assert elsewhere.exists() and stuck.exists()
    on, _ = world(settings, tmp_path, "move", unsorted_name="../outside")
    assert unsorted.folder(on) is None  # a holding folder can not climb out of the collection


def test_an_unattended_run_parks_what_it_skipped_but_not_what_is_still_being_written(env, tmp_path):
    settings, _, _ = env
    on, inbox = world(settings, tmp_path, "move")
    skipped, writing, outside = comic(inbox, "skipped.cbz"), comic(inbox, "writing.cbz"), comic(tmp_path / "x", "o.cbz")
    with Library.for_settings(on) as lib:
        session = ImportSession(lib, source=None, settings=on, park=True)
        session._unsettled.add(str(writing))
        report = ImportReport(results=[ImportResult(str(p), SKIPPED) for p in (skipped, writing, outside)])
        session._park_skipped(report)
        assert not skipped.exists() and writing.exists() and outside.exists()
        assert "moved to the holding folder" in report.results[0].note and report.results[1].note == ""
        for kwargs in ({"park": False}, {"park": True, "pretend": True}, {"park": True, "files_untouched": True}):  # (a preview, --database-only, a run that asks)
            again = comic(inbox, "again.cbz")
            ImportSession(lib, source=None, settings=on, **kwargs)._park_skipped(ImportReport(results=[ImportResult(str(again), SKIPPED)]))
            assert again.exists()


def test_clearing_moves_only_the_originals_that_are_unchanged_since_their_copy_to_the_trash(env, tmp_path):
    settings, _, _ = env
    on, inbox = world(settings, tmp_path, "copy")
    done, changed, fresh, lost = comic(inbox, "done.cbz", "a"), comic(inbox, "changed.cbz", "b"), comic(inbox / "sub", "fresh.cbz", "c"), comic(inbox, "lost.cbz", "d")
    with Library.for_settings(on) as lib:
        copies = {}
        for original in (done, changed, lost):
            copy = tmp_path / "comics" / original.name
            copy.parent.mkdir(exist_ok=True)
            copy.write_bytes(original.read_bytes())
            lib.add_file(str(copy))
            stat = os.stat(original)
            lib.record_origin(str(copy), str(original), stat.st_size, stat.st_mtime)
            copies[original.name] = copy
        os.utime(changed, (time.time() + 100, time.time() + 100))  # edited at the source after it was copied
        copies["lost.cbz"].unlink()  # the copy is not on disk any more
        said = []
        assert unsorted.clear_sources(lib, on, said.append, pretend=True) == {"cleared": 1, "kept": 3, "failed": 0}
        assert done.exists() and any("would clear" in line for line in said)  # a preview moves nothing
        assert unsorted.clear_sources(lib, on, said.append) == {"cleared": 1, "kept": 3, "failed": 0}
        assert not done.exists() and changed.exists() and fresh.exists() and lost.exists()  # the others are never touched
        entries = lib.trash_entries()
        assert len(entries) == 1 and entries[0]["path"].endswith("done.cbz") and os.path.exists(entries[0]["trash_path"])
        assert trash.restore(lib, entries[0]["id"], on) == str(done) and done.exists()  # and it comes back where it was
        assert lib.get_file(str(done)) is None  # as a file of the source, not of the library


def test_the_park_and_clear_tasks_of_the_page(env, tmp_path, monkeypatch):
    settings, _, _ = env
    on, inbox = world(settings, tmp_path, "copy", monkeypatch=monkeypatch)
    stuck, imported = comic(inbox, "stuck.cbz", "s"), comic(inbox, "imported.cbz", "i")
    with Library.for_settings(on) as lib:
        copy = tmp_path / "comics" / "imported.cbz"
        copy.parent.mkdir(exist_ok=True)
        copy.write_bytes(imported.read_bytes())
        lib.add_file(str(copy))
        stat = os.stat(imported)
        lib.record_origin(str(copy), str(imported), stat.st_size, stat.st_mtime)
    web = client(on, allow_changes=True)

    def run(command, **options):
        job = web.post("/api/jobs", json={"command": command, "queue": True, "preview": False, **options}, headers=HEADERS)
        assert job.status_code == 200, job.text
        for _ in range(200):
            status = web.get(f"/api/jobs/{job.json()['id']}").json()
            if status["status"] not in ("queued", "running"):
                return status
            time.sleep(0.05)
        raise AssertionError("did not finish")

    first = run("park", paths=[str(stuck)])
    assert first["status"] == "done", first["lines"]
    assert stuck.exists() and (Path(on.collection_path) / "_unsorted" / "nas" / "stuck.cbz").exists()  # a copy source: copied, the original stays
    got = web.get("/api/imports").json()["counts"]
    assert got["clearable"] == 2  # both originals have a copy now
    assert run("clear-sources")["status"] == "done"
    assert not stuck.exists() and not imported.exists()
    assert web.post("/api/jobs", json={"command": "park", "preview": False, "paths": ["/etc/hostname"]}, headers=HEADERS).status_code == 400


def test_emptied_folders_go_up_to_but_never_including_the_source_and_a_real_file_stops_it(tmp_path):
    root = tmp_path / "inbox"
    deep = root / "a" / "b"
    deep.mkdir(parents=True)
    (deep / ".DS_Store").write_bytes(b"x")  # system leftovers do not keep a folder
    (root / "a" / "._x").write_bytes(b"x")
    unsorted.prune(str(deep), str(root))
    assert root.exists() and not (root / "a").exists()
    keep = root / "k" / "sub"
    keep.mkdir(parents=True)
    (root / "k" / "real.txt").write_bytes(b"x")  # a real file in a parent: it stays, and so does everything above it
    unsorted.prune(str(keep), str(root))
    assert not keep.exists() and (root / "k").exists()
    outside = tmp_path / "other"
    outside.mkdir()
    unsorted.prune(str(outside), str(root))  # not under the root: left alone
    assert outside.exists()


def test_an_original_is_cleared_only_when_its_size_and_date_are_those_the_copy_recorded(env, tmp_path):
    settings, _, _ = env
    on, inbox = world(settings, tmp_path, "copy")
    original = comic(inbox, "x.cbz", "x")
    copy = tmp_path / "comics" / "x.cbz"
    copy.parent.mkdir(exist_ok=True)
    copy.write_bytes(original.read_bytes())
    source = on.import_.sources[0]
    with Library.for_settings(on) as lib:
        lib.add_file(str(copy))
        stat = os.stat(original)
        lib.record_origin(str(copy), str(original), stat.st_size, stat.st_mtime + 1.5)  # a second and a half apart: the same file (clocks of two disks)
        assert unsorted.clearable(lib, source, str(original)) is not None
        lib.record_origin(str(copy), str(original), stat.st_size, stat.st_mtime + 5)  # five seconds: it changed
        assert unsorted.clearable(lib, source, str(original)) is None
        lib.record_origin(str(copy), str(original), stat.st_size + 1, stat.st_mtime)  # another size, the same date: it changed
        assert unsorted.clearable(lib, source, str(original)) is None
        assert unsorted.clearable(lib, on.import_.sources[0].__class__(path=str(inbox), mode="move", name="nas"), str(original)) is None  # a move source: nothing is cleared


def test_a_damaged_file_is_never_parked_and_the_imports_list_names_it_as_corrupted(env, tmp_path):
    from bdnex.importer import arrivals

    settings, _, _ = env
    on, inbox = world(settings, tmp_path, "move")
    broken = inbox / "broken.cbz"
    broken.write_bytes(b"PK\x03\x04 this is not a whole archive")
    fine = comic(inbox, "fine.cbz")
    with Library.for_settings(on) as lib:
        with pytest.raises(unsorted.Refused, match="damaged"):
            unsorted.park(lib, on, str(broken))
        assert broken.exists() and lib.get_file(str(broken)) is None  # left where it is, recorded nowhere
        session = ImportSession(lib, source=None, settings=on, park=True)
        report = ImportReport(results=[ImportResult(str(p), SKIPPED) for p in (broken, fine)])
        session._park_skipped(report)
        assert broken.exists() and not fine.exists() and "holding folder" not in report.results[0].note
        for name in ("broken.cbz", "again.cbz"):
            path = inbox / name
            if not path.exists():
                path.write_bytes(b"PK\x03\x04 nope")
            lib.log_import(str(path), "skipped" if name == "broken.cbz" else "failed")
        got = arrivals.look(lib, on, settle=0)
        assert got["counts"]["corrupted"] == 2 and {f["name"] for f in got["files"]["corrupted"]} == {"broken.cbz", "again.cbz"}
        assert got["counts"]["skipped"] == 0 and got["files"]["corrupted"][0]["problem"]


def test_a_missing_rar_reader_is_not_damage_but_a_file_that_does_not_open_is(env, tmp_path, monkeypatch):
    import rarfile

    from bdnex import rartool

    fake = tmp_path / "fine.cbr"
    fake.write_bytes(b"Rar!\x1a\x07\x00 whatever")

    def no_tool(path):
        raise rarfile.RarCannotExec("no unrar")
    monkeypatch.setattr(rartool, "RarFile", no_tool)
    assert unsorted.damage(str(fake)) is None  # the file may be fine: this machine just cannot read it, so it is not called corrupted

    def broken(path):
        raise rarfile.BadRarFile("not a rar")
    other = tmp_path / "broken.cbr"
    other.write_bytes(b"Rar!\x1a\x07\x00 cut short")
    monkeypatch.setattr(rartool, "RarFile", broken)
    assert "can not be opened" in unsorted.damage(str(other))
    plain = tmp_path / "plain.cbz"
    plain.write_bytes(b"not an archive at all")
    assert unsorted.damage(str(plain)) == "not a CBZ, CBR or PDF file"


def test_an_unattended_run_also_parks_the_files_an_earlier_run_skipped(env, tmp_path):
    """The files a run of an older version left in the inbox ("skipped earlier") are put in the holding folder by the next unattended run, whole run included."""
    settings, _, _ = env
    on, inbox = world(settings, tmp_path, "move")
    old = comic(inbox, "left earlier.cbz")
    with Library.for_settings(on) as lib:
        lib.log_import(str(old), SKIPPED)  # (what an import without the holding folder left behind)
        from helpers import FakeSource

        source = FakeSource(lib, {})
        source.prepare()
        report = ImportSession(lib, source=source, settings=on, park=True, steps={"match"}).run([str(inbox)])
        assert not old.exists(), [(r.path, r.outcome, r.note) for r in report.results]
        assert (Path(on.collection_path) / "_unsorted" / "nas" / "left earlier.cbz").exists()
        assert any("holding folder" in r.note for r in report.results)


def test_a_file_found_in_the_library_earlier_is_not_matched_again_and_not_parked(env, tmp_path):
    """Asking again every 15 minutes about the same duplicates found the same thing each time (and filled the log): a duplicate is remembered like a skip, and stays in its folder."""
    settings, _, _ = env
    on, inbox = world(settings, tmp_path, "move")
    dup = comic(inbox, "twin.cbz")
    with Library.for_settings(on) as lib:
        lib.log_import(str(dup), "duplicate")
        from helpers import FakeSource

        source = FakeSource(lib, {})
        source.prepare()
        before = lib.conn.execute("SELECT COUNT(*) FROM import_log").fetchone()[0]
        report = ImportSession(lib, source=source, settings=on, park=True, steps={"match"}).run([str(inbox)])
        assert [r.outcome for r in report.results] == ["duplicate"] and dup.exists()  # not parked: it is in the library already
        assert lib.conn.execute("SELECT COUNT(*) FROM import_log").fetchone()[0] == before  # and nothing new logged
        from bdnex.importer import arrivals

        seen = arrivals.look(lib, on, 0)
        assert seen["counts"]["duplicate"] == 1 and seen["counts"]["new"] == 0 and seen["files"]["duplicate"][0]["name"] == "twin.cbz"


def _linked(lib, path, title="Tome"):
    """A file registered at ``path`` and linked to an album: what an import has done just before the file is placed."""
    from bdnex.library import AlbumInfo, SeriesInfo

    album = lib.add_album(AlbumInfo("fake", f"s-{title}", title, series=SeriesInfo("fake", "ser", "Serie"), volume=1))
    lib.add_file(str(path), album)
    return album


@pytest.mark.parametrize("mode", ["move", "copy"])
def test_a_matched_file_is_staged_in_the_holding_folder_with_its_album_and_waits_to_be_accepted(env, tmp_path, mode):
    settings, _, _ = env
    on, inbox = world(settings, tmp_path, mode)
    book = comic(inbox / "Serie", "serie t1.cbz")
    with Library.for_settings(on) as lib:
        album = _linked(lib, book)
        put = unsorted.stage(lib, on, str(book))
        assert put["path"] == str(Path(on.collection_path) / "_unsorted" / "nas" / "Serie" / "serie t1.cbz")
        row = lib.get_file(put["path"])
        assert row["album_id"] == album  # (linked: a check is of a match, not of a blank file)
        assert lib.get_file(str(book)) is None
        assert [f["path"] for f in lib.staged_files()] == [put["path"]]  # waits to be moved into the collection
        if mode == "move":
            assert not book.exists()
        else:
            assert book.exists() and lib.get_origin(str(book))["path"] == put["path"]  # the original stays, and is remembered as copied


def test_the_watch_stages_what_it_matched_and_leaves_the_rest_alone(env, tmp_path):
    from bdnex.ui import import_cmd

    settings, _, _ = env
    on, inbox = world(settings, tmp_path, "move")
    book, other = comic(inbox, "matched.cbz"), comic(inbox, "unmatched.cbz")
    with Library.for_settings(on) as lib:
        _linked(lib, book)
        report = ImportReport(results=[ImportResult(str(book), "tagged"), ImportResult(str(other), "skipped")])
        results, notes = import_cmd._stage(on, lib, report)
        assert results == [] and "1 file(s) are in the holding folder" in notes[0]
        assert not book.exists() and other.exists()  # (the skipped one is parked by its own step: not this one)
        assert "to check" in report.results[0].note


def test_a_file_rejected_as_damaged_is_not_read_again_until_it_changes(env, tmp_path):
    """The watch never imports a damaged or foreign file, and does not look at it at every run: it is remembered until the file is written to."""
    from helpers import FakeSource

    settings, _, _ = env
    on, inbox = world(settings, tmp_path, "move")
    junk = inbox / "broken.cbz"
    junk.write_bytes(b"not an archive at all")
    with Library.for_settings(on) as lib:
        source = FakeSource(lib, {})
        source.prepare()
        first = ImportSession(lib, source=source, settings=on, park=True, steps={"match"}).run([str(inbox)])
        assert [r.outcome for r in first.results] == ["failed"] and junk.exists()
        assert first.results[0].rejected  # (said by the import itself: the page does not guess it from the reason's words)
        last = lib.last_import(str(junk))
        assert last["outcome"] == "rejected" and "not a CBZ" in last["note"]
        again = ImportSession(lib, source=source, settings=on, park=True, steps={"match"}).run([str(inbox)])
        assert [r.outcome for r in again.results] == ["already"] and "not read again" in again.results[0].note
        assert lib.conn.execute("SELECT COUNT(*) FROM import_log").fetchone()[0] == 1  # (nothing new logged)
        future = time.time() + 120  # written to since: it may be a good copy now
        os.utime(junk, (future, future))
        os.utime(junk, None)
        lib.conn.execute("UPDATE import_log SET at = datetime('now', '-1 hours')")
        lib.conn.commit()
        third = ImportSession(lib, source=source, settings=on, park=True, steps={"match"}).run([str(inbox)])
        assert [r.outcome for r in third.results] == ["failed"]  # looked at again


@pytest.mark.parametrize("what", ["size only", "time only"])
def test_a_copy_that_ends_while_the_file_is_read_is_not_rejected_for_good(env, tmp_path, monkeypatch, what):
    """A file read half copied looks damaged. If the copy ends after the read but before the verdict is logged, nothing later "changes" the file (its
    time is older than the log's), so the rejection used to stand for ever. Now the verdict is only for the bytes that were read."""
    from helpers import FakeSource

    from bdnex.importer import session as session_module

    settings, _, _ = env
    on, inbox = world(settings, tmp_path, "move")
    whole = comic(tmp_path / "elsewhere", "whole.cbz").read_bytes()
    book = inbox / "arriving.cbz"
    book.write_bytes(whole[: len(whole) // 2])  # (the copy is half done)
    real = session_module.analyse_file

    def read_then_finish(path):
        found = real(path)
        if Path(path) == book:
            before = os.stat(book)
            if what == "size only":  # (a copy tool that keeps the file's time: only the size tells)
                book.write_bytes(whole)
                os.utime(book, ns=(before.st_atime_ns, before.st_mtime_ns))
            else:  # (the same number of bytes written over: only the time tells)
                book.write_bytes(b"x" * before.st_size)
                os.utime(book, (before.st_mtime - 3600, before.st_mtime - 3600))
        return found

    monkeypatch.setattr(session_module, "analyse_file", read_then_finish)
    with Library.for_settings(on) as lib:
        source = FakeSource(lib, {})
        source.prepare()
        first = ImportSession(lib, source=source, settings=on, park=True, steps={"match"}, workers=1).run([str(inbox)])
        assert [r.outcome for r in first.results] == ["skipped"] and "changed while it was read" in first.results[0].note
        assert lib.last_import(str(book)) is None  # (nothing logged: no verdict at all)
        assert book.exists()  # and it is not parked as if it needed you
        monkeypatch.setattr(session_module, "analyse_file", real)
        again = ImportSession(lib, source=source, settings=on, park=True, steps={"match"}, workers=1).run([str(inbox)])
        if what == "size only":  # (it is a whole book now: read again, it is no longer called damaged)
            assert "rejected" not in (again.results[0].note or "") and (lib.last_import(str(book)) or {}).get("outcome") != "rejected"


def test_files_an_earlier_import_registered_where_they_were_are_staged_with_the_rest(env, tmp_path):
    """Library files that are still at `@inbox/...` (an interrupted run, an older version) showed in the Library tree and nowhere else: the watch stages them too."""
    from bdnex.ui import import_cmd

    settings, _, _ = env
    on, inbox = world(settings, tmp_path, "move")
    old = comic(inbox, "left behind.cbz")
    gone = comic(inbox, "gone.cbz")
    with Library.for_settings(on) as lib:
        album = _linked(lib, old, "Left")
        _linked(lib, gone, "Gone")
        gone.unlink()  # (registered, but not on the disk any more: nothing to move)
        assert unsorted.leftovers(lib, on) == [str(old)]
        results, notes = import_cmd._stage(on, lib, ImportReport(results=[]))
        assert "1 file(s) are in the holding folder" in notes[0] and not old.exists()
        moved = lib.get_file(str(Path(on.collection_path) / "_unsorted" / "nas" / "left behind.cbz"))
        assert moved["album_id"] == album and unsorted.leftovers(lib, on) == []


def test_a_linked_file_still_in_an_import_folder_is_listed_as_waiting_not_as_imported(env, tmp_path):
    from bdnex.importer import arrivals

    settings, _, _ = env
    on, inbox = world(settings, tmp_path, "move")
    linked, recorded = comic(inbox, "linked.cbz"), comic(inbox, "recorded as it is.cbz")
    with Library.for_settings(on) as lib:
        _linked(lib, linked)
        lib.add_file(str(recorded))  # (no album: the user chose to keep it as it is)
        seen = arrivals.look(lib, on, 0)
        assert seen["counts"]["new"] == 1 and seen["counts"]["imported"] == 1
        assert seen["files"]["new"][0]["name"] == "linked.cbz" and "holding folder" in seen["files"]["new"][0]["problem"]


# ---- a file logged as "the identical file is in the library" must still be that, or it is looked at again
FUTURE, PAST = "2999-01-01 00:00:00", "2000-01-01 00:00:00"


def _logged_identical(lib, path, other, at=FUTURE):
    lib.log_import(str(path), "duplicate", note=unsorted.IDENTICAL_NOTE + str(other))
    with lib.conn:
        lib.conn.execute("UPDATE import_log SET at = ? WHERE path = ?", (at, lib._store(str(path))))


def test_a_duplicate_is_still_identical_only_while_neither_file_changed(env, tmp_path):
    settings, _, _ = env
    on, inbox = world(settings, tmp_path, "copy")
    mine, twin = comic(inbox, "mine.cbz"), comic(inbox, "twin.cbz")
    shutil.copy(mine, twin)
    with Library.for_settings(on) as lib:
        _logged_identical(lib, mine, twin)
        assert unsorted.still_identical(str(mine), lib.last_import(str(mine))) is True
        assert unsorted.still_identical(str(mine), {"note": None, "at": FUTURE}) is None  # (no file is named: another kind of duplicate)
        assert unsorted.still_identical(str(mine), {"note": "another file of the same album", "at": FUTURE}) is None
        _logged_identical(lib, mine, twin, PAST)
        assert unsorted.still_identical(str(mine), lib.last_import(str(mine))) is False  # (written since the run that said so)
        _logged_identical(lib, mine, twin)
        twin.write_bytes(twin.read_bytes() + b"x")
        assert unsorted.still_identical(str(mine), lib.last_import(str(mine))) is False  # (another size)
        twin.unlink()
        assert unsorted.still_identical(str(mine), lib.last_import(str(mine))) is False  # (gone)


def test_the_list_does_not_call_a_file_a_duplicate_when_what_it_was_identical_to_is_gone(env, tmp_path):
    from bdnex.importer import arrivals

    settings, _, _ = env
    on, inbox = world(settings, tmp_path, "copy")
    kept, lost = comic(inbox, "kept.cbz"), comic(inbox, "lost.cbz")
    twin = comic(inbox, "twin.cbz")
    shutil.copy(kept, twin)
    with Library.for_settings(on) as lib:
        _logged_identical(lib, kept, twin)
        _logged_identical(lib, lost, tmp_path / "not-there.cbz")
        seen = arrivals.look(lib, on, 0)
        assert [f["name"] for f in seen["files"]["duplicate"]] == ["kept.cbz"]  # still the same as a file that is there
        gone = [f for f in seen["files"]["new"] if f["name"] == "lost.cbz"]
        assert len(gone) == 1 and "no longer has" in gone[0]["problem"] and seen["counts"]["duplicate"] == 1


def test_an_import_looks_again_at_a_file_whose_identical_twin_is_gone(env, tmp_path):
    from helpers import FakeSource

    settings, _, _ = env
    on, inbox = world(settings, tmp_path, "move")
    lost = comic(inbox, "lost.cbz")
    with Library.for_settings(on) as lib:
        _logged_identical(lib, lost, tmp_path / "not-there.cbz")
        source = FakeSource(lib, {})
        source.prepare()
        report = ImportSession(lib, source=source, settings=on, park=True, steps={"match"}).run([str(inbox)])
        assert [r.outcome for r in report.results] != ["duplicate"]  # (it is no longer remembered as settled: it was looked at, and parked)


def test_compare_says_so_when_the_identical_file_is_gone(env, tmp_path):
    pytest.importorskip("fastapi")
    from bdnex.api import imports_api

    settings, _, _ = env
    on, inbox = world(settings, tmp_path, "copy")
    lost = comic(inbox, "lost.cbz")
    with Library.for_settings(on) as lib:
        _logged_identical(lib, lost, tmp_path / "Not There.cbz")
        got = imports_api._compare(lib, on, str(lost))
        assert "Not There.cbz" in got["notice"] and "none of them the same bytes" in got["notice"]
        twin = comic(inbox, "twin.cbz")
        shutil.copy(lost, twin)
        lib.add_file(str(twin), None)
        assert imports_api._compare(lib, on, str(lost))["notice"] is None  # (an identical file is there: nothing to warn about)
