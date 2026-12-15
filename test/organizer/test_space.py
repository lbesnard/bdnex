"""The room a run needs (worked out by its preview), and `--erase-originals`: the original goes as soon as its new file is checked."""

import io
import os
import shutil

import pytest
import yaml

from bdnex import fileops
from bdnex.library import AlbumInfo, Library
from bdnex.organizer import archive, space
from bdnex.organizer.organizer import COPY, FAILED, MOVE, PRETEND, REPAIRED, WRITE, WRITTEN, Organizer, ROOM_FACTOR
from bdnex.ui import write_cmd

from organizer.test_organizer import BD_CBR, FakePrompter, add_oneshot, damaged_row, registered, settings_for  # noqa: F401 (fixtures too)
from organizer.test_organizer import lib  # noqa: F401


def cbr_row(lib, tmp_path, name="old.cbr"):
    src = str(tmp_path / name)
    shutil.copy(BD_CBR, src)
    return src, registered(lib, src, add_oneshot(lib))


# ---------------------------------------------------------------- --erase-originals
@pytest.mark.parametrize("policy", ["ask", "no", "yes"])
def test_erasing_deletes_the_converted_original_without_the_trash_or_a_question(lib, tmp_path, policy):
    src, row = cbr_row(lib, tmp_path)
    prompter = FakePrompter(confirm=False)  # a "no" to any question would keep the original: it must not be asked
    result = Organizer(lib, settings_for(tmp_path, write={"delete_original": policy}), prompter, erase_originals=True).process(row, WRITE)
    assert result.outcome == WRITTEN and "original deleted" in result.note
    assert not os.path.exists(src) and os.path.exists(tmp_path / "old.cbz")
    assert lib.trash_entries() == [] and not os.path.exists(tmp_path / ".bdnex-trash")  # nothing waits in the trash
    assert not [a for a in prompter.asked if a[0] == "confirm"]
    assert lib.get_file(str(tmp_path / "old.cbz")) is not None  # the library follows the new file


def test_without_erasing_the_original_still_goes_to_the_trash(lib, tmp_path):
    src, row = cbr_row(lib, tmp_path)
    Organizer(lib, settings_for(tmp_path, write={"delete_original": "yes"})).process(row, WRITE)
    assert not os.path.exists(src) and len(lib.trash_entries()) == 1


def test_the_original_is_kept_when_the_new_file_fails_its_check(lib, tmp_path, monkeypatch):
    src, row = cbr_row(lib, tmp_path)

    real = archive.verify_cbz

    def refuse(path, *args, **kwargs):
        if str(path).endswith(".bdnex-tmp"):  # the check while it is built passes; the one of the file as it lies on disk does not
            return real(path, *args, **kwargs)
        raise archive.ArchiveError("a page differs")

    monkeypatch.setattr(archive, "verify_cbz", refuse)
    result = Organizer(lib, settings_for(tmp_path), erase_originals=True).process(row, WRITE)
    assert result.outcome == FAILED and "original is kept" in result.note
    assert os.path.exists(src) and not os.path.exists(tmp_path / "old.cbz")


def test_a_copy_never_erases_the_source(lib, tmp_path):
    src, row = cbr_row(lib, tmp_path)
    result = Organizer(lib, settings_for(tmp_path), erase_originals=True).process(row, COPY)
    assert result.outcome != FAILED and os.path.exists(src)  # the file it copied from is not the run's to delete


def test_a_damaged_file_repaired_in_place_keeps_no_copy_when_erasing(lib, make_damaged_cbz, tmp_path):
    path, _ = make_damaged_cbz()
    result = Organizer(lib, settings_for(tmp_path), erase_originals=True).repair(damaged_row(lib, path))
    assert result.outcome == REPAIRED and lib.trash_entries() == []
    other, _ = make_damaged_cbz("second.cbz")
    Organizer(lib, settings_for(tmp_path)).repair(damaged_row(lib, other))
    assert len(lib.trash_entries()) == 1  # (the default still keeps the damaged original)


def test_a_failed_repair_in_place_with_erasing_still_drops_the_copy_it_made(lib, make_damaged_cbz, tmp_path, monkeypatch):
    path, _ = make_damaged_cbz()
    before = open(path, "rb").read()
    monkeypatch.setattr(Organizer, "_build", lambda *a, **k: (_ for _ in ()).throw(OSError("boom")))
    with pytest.raises(OSError):
        Organizer(lib, settings_for(tmp_path), erase_originals=True).repair(damaged_row(lib, path))
    assert open(path, "rb").read() == before and lib.trash_entries() == []


# ---------------------------------------------------------------- what the preview says a file costs
def preview(lib, settings, row, mode=WRITE, **kw):
    result = Organizer(lib, settings, pretend=True, **kw).process(row, mode)
    assert result.outcome == PRETEND, result.note
    return result.cost


def test_a_converted_file_costs_its_size_twice_until_the_original_is_deleted(lib, tmp_path):
    src, row = cbr_row(lib, tmp_path)
    size = os.path.getsize(src)
    asked = preview(lib, settings_for(tmp_path, write={"delete_original": "ask"}), row)
    assert asked.peak == int(size * ROOM_FACTOR) and asked.stays == size and asked.erasable == size  # (a question is taken as: kept)
    erased = preview(lib, settings_for(tmp_path), row, erase_originals=True)
    assert erased.peak == asked.peak and erased.stays == 0 and erased.erasable == 0
    gone = preview(lib, settings_for(tmp_path, write={"delete_original": "yes", "use_trash": False}), row)
    assert gone.stays == 0 and gone.erasable == 0  # the settings already delete it: nothing to give back


def test_a_cbz_rewritten_in_place_needs_room_only_while_it_is_rebuilt(lib, make_cbz, tmp_path):
    path = make_cbz("a.cbz")
    row = registered(lib, path, add_oneshot(lib))
    cost = preview(lib, settings_for(tmp_path), row)
    assert cost.peak == int(os.path.getsize(path) * ROOM_FACTOR) and cost.stays == 0


def test_a_file_that_would_not_change_costs_nothing(lib, make_cbz, tmp_path):
    path = make_cbz("a.cbz")
    row = registered(lib, path, add_oneshot(lib))
    Organizer(lib, settings_for(tmp_path)).process(row, WRITE)
    result = Organizer(lib, settings_for(tmp_path), pretend=True).process(lib.get_file(path), WRITE)
    assert result.cost is None


def test_a_move_on_the_same_disk_costs_nothing_but_a_copy_costs_the_file(lib, make_cbz, tmp_path):
    path = make_cbz("a.cbz")
    row = registered(lib, path, add_oneshot(lib))
    Organizer(lib, settings_for(tmp_path)).process(row, WRITE)  # its tags are right now: a move only puts it in place
    moved = Organizer(lib, settings_for(tmp_path), pretend=True).process(lib.get_file(path), MOVE)
    assert moved.outcome == PRETEND and moved.cost is None
    copied = Organizer(lib, settings_for(tmp_path), pretend=True).process(lib.get_file(path), COPY)
    assert copied.cost.stays == os.path.getsize(path)


def test_a_damaged_file_repaired_in_place_keeps_a_copy_in_the_trash_unless_erasing(lib, make_damaged_cbz, tmp_path):
    path, _ = make_damaged_cbz()
    row = damaged_row(lib, path)
    kept = Organizer(lib, settings_for(tmp_path), pretend=True).repair(row).cost
    assert kept.stays == kept.erasable == os.path.getsize(path)
    erased = Organizer(lib, settings_for(tmp_path), pretend=True, erase_originals=True).repair(row).cost
    assert erased.stays == 0


def test_the_preview_changes_nothing_when_it_works_the_cost_out(lib, tmp_path):
    src, row = cbr_row(lib, tmp_path)
    before = sorted(os.listdir(tmp_path))
    preview(lib, settings_for(tmp_path), row)
    assert sorted(os.listdir(tmp_path)) == before and lib.trash_entries() == []


# ---------------------------------------------------------------- the report: disks, room, trash
def costs(*stays, peak=100, erasable=0, disk=1, where="/tmp"):
    return [space.Cost(disk, where, peak, s, erasable) for s in stays]


def test_the_needs_add_up_over_the_files_but_the_peak_is_the_biggest_one(lib, tmp_path, monkeypatch):
    monkeypatch.setattr(fileops, "free_space", lambda p: 10_000)
    settings = settings_for(tmp_path, write={"min_free_space": 0})
    (disk,) = space.report([space.Cost(1, str(tmp_path), 50, 40), space.Cost(1, str(tmp_path), 200, 60)], settings, lib)
    assert (disk.peak, disk.stays, disk.needed, disk.files, disk.short) == (200, 100, 300, 2, 0)  # files are done one after the other


def test_what_is_short_counts_the_room_that_must_stay_free(lib, tmp_path, monkeypatch):
    monkeypatch.setattr(fileops, "free_space", lambda p: 1000 * 1024 * 1024)
    settings = settings_for(tmp_path, write={"min_free_space": 200})
    big = 900 * 1024 * 1024
    (disk,) = space.report([space.Cost(1, str(tmp_path), big, 0)], settings, lib)
    assert disk.keep == 200 * 1024 * 1024 and disk.short == 100 * 1024 * 1024  # 900 + 200 wanted, 1000 there


def test_erasing_the_originals_would_fit_what_does_not_otherwise(lib, tmp_path, monkeypatch):
    monkeypatch.setattr(fileops, "free_space", lambda p: 500)
    settings = settings_for(tmp_path, write={"min_free_space": 0})
    (disk,) = space.report([space.Cost(1, str(tmp_path), 100, 450, 450)], settings, lib)
    assert disk.short == 50 and disk.short_if_erased == 0


def test_the_trash_on_the_same_disk_is_counted_as_room_it_could_give_back(lib, tmp_path, monkeypatch):
    monkeypatch.setattr(fileops, "free_space", lambda p: 10)
    trash = tmp_path / "trash" / "a.cbr"
    trash.parent.mkdir()
    trash.write_bytes(b"x" * 10)
    lib.add_trash("/x/a.cbr", str(trash), "converted", size=700)
    lib.add_trash("/x/gone.cbr", str(tmp_path / "trash" / "gone.cbr"), "converted", size=5000)  # a record whose file is not there holds nothing
    (disk,) = space.report(costs(50, disk=os.stat(tmp_path).st_dev, where=str(tmp_path)), settings_for(tmp_path), lib)
    assert disk.trash == 700


def test_two_disks_are_reported_apart(lib, tmp_path, monkeypatch):
    monkeypatch.setattr(fileops, "free_space", lambda p: 10_000)
    disks = space.report([space.Cost(1, str(tmp_path), 10, 5), space.Cost(2, str(tmp_path), 20, 7)], settings_for(tmp_path), lib)
    assert [(d.peak, d.stays) for d in sorted(disks, key=lambda d: d.peak)] == [(10, 5), (20, 7)]


# ---------------------------------------------------------------- what `bdnex write -n` says
@pytest.fixture
def world(tmp_path, monkeypatch):
    comics = tmp_path / "comics"
    comics.mkdir()
    db = tmp_path / "lib.sqlite"
    conf = tmp_path / "bdnex.yaml"
    conf.write_text(yaml.safe_dump({"config_version": 2, "library": str(db), "collection_path": str(comics), "cover": {"dir": str(tmp_path / "covers")},
                                    "write": {"min_free_space": 0}}))
    monkeypatch.setenv("BDNEX_CONFIG", str(conf))
    with Library(db) as library:
        for number in (1, 2):
            path = str(comics / f"old{number}.cbr")
            shutil.copy(BD_CBR, path)
            library.add_file(path, library.add_album(AlbumInfo("bedetheque", str(number), f"Un {number}", language="fr")))
    return comics


def run_preview(*extra):
    out = io.StringIO()
    code = write_cmd.run("write", ["-n", *extra], out=out)
    return code, out.getvalue()


def test_the_preview_says_how_much_room_it_needs_and_that_it_is_enough(world, monkeypatch):
    monkeypatch.setattr(fileops, "free_space", lambda p: 10**12)
    code, text = run_preview()
    size = os.path.getsize(BD_CBR)
    assert code == 0 and "Disk space" in text and "enough room" in text and "not enough room" not in text
    assert f"after the run, {write_cmd.human_size(2 * size)} stay taken" in text and "wait in the trash" in text


def test_the_preview_warns_when_it_will_not_fit_and_says_what_could_be_done(world, monkeypatch):
    size = os.path.getsize(BD_CBR)
    monkeypatch.setattr(fileops, "free_space", lambda p: size)  # room for one file, not for two and their originals
    with Library.for_settings(__import__("bdnex.ui.context", fromlist=["x"]).settings()) as library:
        settings = __import__("bdnex.ui.context", fromlist=["x"]).settings()
        trash = settings.trash_path / "t.cbr"
        trash.parent.mkdir(parents=True)
        trash.write_bytes(b"x" * 100)
        library.add_trash("/x/t.cbr", str(trash), "converted", size=100)
    code, text = run_preview()
    assert code == 0  # a warning, not a failure: the preview itself worked
    assert "not enough room" in text and "short" in text and "● problem" in text
    assert "the trash holds" in text and "bdnex trash --empty" in text
    assert "--erase-originals" in text and "nothing can bring an original back" in text


def test_asking_to_erase_in_the_preview_gives_the_smaller_number_and_stops_suggesting_it(world, monkeypatch):
    size = os.path.getsize(BD_CBR)
    monkeypatch.setattr(fileops, "free_space", lambda p: int(size * ROOM_FACTOR) + 10)
    code, text = run_preview("--erase-originals")
    assert "enough room" in text and "--erase-originals" not in text.split("Disk space")[1]
    code, text = run_preview()
    assert "not enough room" in text and "would fit" in text


def test_the_words_are_the_same_with_and_without_colour(world, monkeypatch):
    monkeypatch.setattr(fileops, "free_space", lambda p: 1)
    disks = space.report([space.Cost(os.stat(world).st_dev, str(world), 100, 100, 100)], settings_for(world.parent), Library(":memory:"))
    import re
    plain = write_cmd.space_lines(disks, False, False)
    coloured = [re.sub(r"\x1b\[[0-9;]*m", "", line) for line in write_cmd.space_lines(disks, False, True)]
    assert plain == coloured and any("\x1b" in line for line in write_cmd.space_lines(disks, False, True))


def test_a_real_run_prints_no_space_report(world):
    out = io.StringIO()
    write_cmd.run("write", ["--force"], out=out)
    assert "Disk space" not in out.getvalue()


def test_the_option_is_there_for_all_four_commands():
    for command in ("write", "move", "convert", "repair"):
        assert write_cmd.build_parser(command).parse_args(["--erase-originals"]).erase_originals is True
        assert write_cmd.build_parser(command).parse_args([]).erase_originals is False


def test_a_write_that_rebuilds_a_damaged_file_in_place_keeps_no_copy_when_erasing(lib, make_damaged_cbz, tmp_path):
    path, _ = make_damaged_cbz()
    result = Organizer(lib, settings_for(tmp_path), erase_originals=True).process(damaged_row(lib, path, add_oneshot(lib)), WRITE)
    assert result.outcome == WRITTEN and lib.trash_entries() == []
    other, _ = make_damaged_cbz("second.cbz")
    assert Organizer(lib, settings_for(tmp_path)).process(damaged_row(lib, other, add_oneshot(lib)), WRITE).outcome == WRITTEN
    assert len(lib.trash_entries()) == 1
