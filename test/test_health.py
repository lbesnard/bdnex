"""bdnex check and bdnex duplicates."""

import io
import os

import pytest
import yaml

from bdnex.library import AlbumInfo, Library
from bdnex.library.health import check, duplicates, fix
from bdnex.ui import check_cmd, duplicates_cmd
from bdnex.config import build_settings


@pytest.fixture
def env(tmp_path, monkeypatch, make_cbz):
    db = tmp_path / "lib.sqlite"
    conf = tmp_path / "bdnex.yaml"
    conf.write_text(yaml.safe_dump({"config_version": 2, "library": str(db), "cover": {"dir": str(tmp_path / "covers")}}))
    monkeypatch.setenv("BDNEX_CONFIG", str(conf))
    settings = build_settings(yaml.safe_load(conf.read_text()))[0]
    return db, settings, make_cbz


def keys(findings):
    return {f.key for f in findings}


def test_a_healthy_library_has_nothing_to_report(env):
    db, settings, make_cbz = env
    with Library(db) as lib:
        lib.add_file(make_cbz("a.cbz"), lib.add_album(AlbumInfo("bedetheque", "1", "Un", language="fr")))
        assert check(lib, settings) == []
    out = io.StringIO()
    assert check_cmd.run([], out=out) == 0 and "consistent" in out.getvalue()


def test_check_finds_the_usual_problems(env, tmp_path):
    db, settings, make_cbz = env
    with Library(db) as lib:
        gone, changed, loose = make_cbz("gone.cbz"), make_cbz("changed.cbz"), make_cbz("loose.cbz")
        album = lib.add_album(AlbumInfo("bedetheque", "1", "Un", language="fr"))
        lib.add_album(AlbumInfo("bedetheque", "2", "Sans fichier", language="fr"))
        for path in (gone, changed):
            lib.add_file(path, album)
        lib.add_file(loose)
        lib.flag_review(changed, "the cover differs")
        os.remove(gone)
        with open(changed, "ab") as fh:
            fh.write(b"more")
        covers = settings.cover_path
        (covers / "bedetheque").mkdir(parents=True)
        (covers / "bedetheque" / "orphan.jpg").write_bytes(b"x")
        (covers / "bedetheque" / "7.jpg.part").write_bytes(b"x")
        lib.set_cover_file(album, "bedetheque/lost.jpg")
        lib.add_trash("/x/a.cbr", str(tmp_path / "trash" / "a.cbr"), "converted")
        found = check(lib, settings)
    assert keys(found) >= {"missing", "changed", "unmatched", "review", "albums-without-file", "cover-missing",
                           "cover-orphans", "trash-dead", "leftovers", "cover-layout"}  # orphan.jpg: the old flat layout
    assert [f for f in found if f.key == "missing"][0].items == [gone]


def test_fix_only_settles_the_safe_things(env, tmp_path):
    db, settings, make_cbz = env
    with Library(db) as lib:
        album = lib.add_album(AlbumInfo("bedetheque", "1", "Un", language="fr"))
        lib.set_cover_file(album, "bedetheque/lost.jpg")
        lib.add_trash("/x/a.cbr", str(tmp_path / "trash" / "a.cbr"), "converted")
        settings.cover_path.mkdir(parents=True)
        (settings.cover_path / "7.jpg.part").write_bytes(b"x")
        before = check(lib, settings)
        done = fix(lib, settings, before)
        assert len(done) >= 3 and keys(check(lib, settings)) == {"albums-without-file"}
        assert lib.get_album(album)["cover_file"] is None and lib.trash_entries() == []
        assert not (settings.cover_path / "7.jpg.part").exists()


def test_check_is_read_only_without_fix(env, tmp_path):
    db, settings, make_cbz = env
    with Library(db) as lib:
        lib.add_trash("/x/a.cbr", str(tmp_path / "trash" / "a.cbr"), "converted")
    before = db.read_bytes()
    out = io.StringIO()
    assert check_cmd.run([], out=out) == 1 and "[fixable]" in out.getvalue()
    assert db.read_bytes() == before


def test_duplicates_groups_identical_files_and_one_album_with_several_files(env, tmp_path):
    db, settings, make_cbz = env
    import shutil
    with Library(db) as lib:
        first = make_cbz("a.cbz", pages=3)
        copy = str(tmp_path / "copy.cbz")
        shutil.copy(first, copy)
        other = make_cbz("b.cbz", pages=5)
        album = lib.add_album(AlbumInfo("bedetheque", "1", "Un", language="fr"))
        album2 = lib.add_album(AlbumInfo("bedetheque", "2", "Deux", language="fr"))
        lib.add_file(first, album)
        lib.add_file(copy, album2)
        lib.add_file(other, album2)
        groups = duplicates(lib)
    why = {g["why"]: [f["path"] for f in g["files"]] for g in groups}
    assert sorted(why["identical content"]) == sorted([first, copy])
    assert sorted(why["same album"]) == sorted([copy, other])
    out = io.StringIO()
    assert duplicates_cmd.run([], out=out) == 0 and "2 group(s)" in out.getvalue()


def test_spare_versions_are_not_duplicates_of_their_album(env):
    db, settings, make_cbz = env
    with Library(db) as lib:
        album = lib.add_album(AlbumInfo("bedetheque", "1", "Un", language="fr"))
        a, b = make_cbz("a.cbz", pages=3), make_cbz("b.cbz", pages=4)
        lib.add_file(a, album)
        lib.add_file(b, album)
        lib.set_file_fields(b, spare=1)
        assert [g for g in duplicates(lib) if g["why"] == "same album"] == []


def test_cover_hashes_are_worked_out_in_several_processes_and_stored(env, make_image_pdf):
    db, settings, make_cbz = env
    with Library(db) as lib:
        album = lib.add_album(AlbumInfo("bedetheque", "1", "Un", language="fr"))
        paths = [make_image_pdf(f"p{n}.pdf", pages=1)[0] for n in range(5)]
        for path in paths:
            lib.add_file(path, album)
        lib.set_file_fields(paths[0], spare=0)
        serial = duplicates(lib, compute_covers=True, workers=1)
        hashes = {path: lib.get_file(path)["cover_hash"] for path in paths}
        assert all(hashes.values()), "every file got the hash of its first page, stored in the library"
        lib.conn.execute("UPDATE files SET cover_hash = NULL")
        lib.conn.commit()
        parallel = duplicates(lib, compute_covers=True, workers=3)
        assert {path: lib.get_file(path)["cover_hash"] for path in paths} == hashes  # the same hashes
        assert [g["why"] for g in parallel] == [g["why"] for g in serial]


def test_check_lists_comic_files_of_the_collection_that_the_library_does_not_know(env, tmp_path):
    db, settings, make_cbz = env
    collection = tmp_path / "comics"
    collection.mkdir()
    known = make_cbz("known.cbz")
    stranger = make_cbz("stranger.cbz")
    os.replace(known, collection / "known.cbz")
    os.replace(stranger, collection / "stranger.cbz")
    settings = settings.model_copy(update={"collection_path": str(collection)})
    with Library(db, root=str(collection)) as lib:
        lib.add_file(str(collection / "known.cbz"), lib.add_album(AlbumInfo("bedetheque", "1", "Un", language="fr")))
        found = {f.key: f for f in check(lib, settings)}
    assert "unimported" in found and found["unimported"].items == [str(collection / "stranger.cbz")]


def _hashed(env, values, spare=()):
    db, settings, make_cbz = env
    with Library(db) as lib:
        paths = []
        for n, value in enumerate(values):
            path = make_cbz(f"c{n}.cbz", pages=2 + n)
            lib.add_file(path, None)
            lib.set_file_fields(path, cover_hash=f"{value:016x}", spare=1 if n in spare else 0)
            paths.append(path)
        return paths, duplicates(lib)


def test_a_spare_version_is_not_a_similar_cover_of_its_album(env):
    cover = 0x0123456789ABCDEF
    paths, groups = _hashed(env, [cover, cover], spare={1})
    assert [g for g in groups if g["why"] == "similar cover"] == []
    paths, groups = _hashed(env, [cover, cover ^ 1])  # the same two, none spare: grouped
    assert [sorted(f["path"] for f in g["files"]) for g in groups if g["why"] == "similar cover"] == [sorted(paths)]


def test_blank_pages_are_not_one_big_group_of_similar_covers(env):
    paths, groups = _hashed(env, [0, 0, (1 << 64) - 1, (1 << 64) - 1])  # flat pages: nothing to compare
    assert [g for g in groups if g["why"] == "similar cover"] == []


def test_the_block_search_for_similar_covers_finds_the_groups_of_comparing_every_pair():
    import random

    from bdnex.importer import covers
    from bdnex.library.health import similar_covers

    rnd = random.Random(3)
    values = [rnd.getrandbits(64) for _ in range(400)]
    for i in range(0, 399, 7):  # some close pairs, some farther than the limit
        values[i + 1] = values[i] ^ sum(1 << rnd.randrange(64) for _ in range(rnd.choice([1, 5, 10, 14])))
    hashed = [(v, {"path": str(i)}) for i, v in enumerate(values)]
    used, expected = set(), []
    for i, (a, row) in enumerate(hashed):
        if row["path"] in used:
            continue
        near = [row] + [r for b, r in hashed[i + 1:] if r["path"] not in used and covers.hash_distance(a, b) <= covers.SAME_COVER_DISTANCE]
        if len(near) > 1:
            used.update(r["path"] for r in near)
            expected.append([r["path"] for r in near])
    assert [[r["path"] for r in g] for g in similar_covers(hashed)] == expected and expected


# ---------------------------------------------------------------- a file you confirmed does not wait for a review
def confirmed_and_flagged(env):
    db, settings, make_cbz = env
    path = make_cbz("Nains - T01.cbz")
    with Library(db) as lib:
        album = lib.add_album(AlbumInfo("b", "1", "Redwin"))
        lib.add_file(path, album)
        file_id = lib.get_file(path)["id"]
        lib.flag_review(path, "the cover differs from the album's (1% < 3%)")
        with lib.conn:  # what an older version left: the confirmation, then the flag (set_attr would have cleared it)
            lib.conn.execute("INSERT INTO file_attrs(file_id, key, value) VALUES (?, 'checked', 'other:7')", (file_id,))
            lib.conn.execute("UPDATE files SET review = 'the cover differs' WHERE id = ?", (file_id,))
    return path


def test_confirming_a_file_takes_its_flag_off_and_it_is_not_flagged_again(env):
    db, settings, make_cbz = env
    path = make_cbz("Nains - T01.cbz")
    with Library(db) as lib:
        lib.add_file(path, lib.add_album(AlbumInfo("b", "1", "Redwin")))
        file_id = lib.get_file(path)["id"]
        lib.flag_review(path, "doubtful")
        lib.set_attr("file", file_id, "checked", "unlink")  # an unlink is not a confirmation
        assert lib.get_file(path)["review"] == "doubtful"
        lib.set_attr("file", file_id, "checked", "other:3")
        assert lib.get_file(path)["review"] is None
        lib.flag_review(path, "doubtful again")  # confirmed: nothing flags it
        assert lib.get_file(path)["review"] is None
        lib.remove_attr("file", file_id, "checked")
        lib.flag_review(path, "now it may be")
        assert lib.get_file(path)["review"] == "now it may be"


def test_check_finds_the_flags_left_on_confirmed_files_and_fix_takes_them_off(env):
    db, settings, make_cbz = env
    path = confirmed_and_flagged(env)
    with Library(db) as lib:
        findings = check(lib, settings)
        assert "confirmed-flagged" in keys(findings) and "review" not in keys(findings)  # not "waiting for a review"
        fix(lib, settings, findings)
        assert lib.get_file(path)["review"] is None
        assert "confirmed-flagged" not in keys(check(lib, settings))


# ---------------------------------------------------------------- an undo journal that describes a collection that is not this one
def journal(lib, old, new, kind="move"):
    with lib.conn:
        lib.conn.execute("INSERT INTO operations(batch, old_path, new_path, kind) VALUES ('20261113-175231', ?, ?, ?)", (old, new, kind))


def test_check_finds_undo_journal_entries_whose_files_are_nowhere_and_fix_forgets_only_those(env, tmp_path):
    db, settings, make_cbz = env
    here = make_cbz("Here.cbz")
    with Library(db) as lib:
        lib.add_file(here, lib.add_album(AlbumInfo("b", "1", "Redwin")))
        journal(lib, str(tmp_path / "OneShots/1984/1984.cbz"), str(tmp_path / "fr/OneShot/1984 (Nesti)/1984 (Nesti).cbz"))  # a test copy's move: neither path exists here
        journal(lib, here + ".old", here)  # the file is at its new path: it can still be taken back
        findings = check(lib, settings)
        stale = next(f for f in findings if f.key == "undo-stale")
        assert stale.fixable and len(stale.data) == 1 and "1984" in stale.items[0]
        assert any("forgot 1 undo journal" in line for line in fix(lib, settings, findings))
        assert lib.conn.execute("SELECT COUNT(*) FROM operations").fetchone()[0] == 1
        assert "undo-stale" not in keys(check(lib, settings))


def test_the_journal_is_kept_when_the_disk_seems_to_be_away(env, tmp_path):
    db, settings, make_cbz = env
    with Library(db) as lib:
        for n in range(4):  # the library lists files that are all missing: the collection is not mounted, not "stale"
            path = tmp_path / "away" / f"gone{n}.cbz"
            with lib.conn:
                lib.conn.execute("INSERT INTO files(path, md5, size, format) VALUES (?, 'm', 1, 'cbz')", (str(path),))
        journal(lib, str(tmp_path / "a/old.cbz"), str(tmp_path / "b/new.cbz"))
        findings = check(lib, settings)
        assert any(f.key == "undo-stale" for f in findings)
        assert any("kept the 1 undo journal" in line for line in fix(lib, settings, findings))
        assert lib.conn.execute("SELECT COUNT(*) FROM operations").fetchone()[0] == 1


def test_files_the_library_has_no_row_for_are_told_apart_by_what_the_last_import_said(env, tmp_path):
    # found on a real library: 1 846 files "not in the library" that an import with --auto=all had skipped (about 1 480) or judged a duplicate (about 360)
    db, settings, make_cbz = env
    collection = tmp_path / "comics"
    collection.mkdir()
    settings.collection_path = str(collection)
    names = {"dup.cbz": "duplicate", "skip.cbz": "skipped", "broke.cbz": "failed", "new.cbz": None}
    with Library(db, root=collection) as lib:
        for name, outcome in names.items():
            path = make_cbz(name, directory=str(collection))
            if outcome:
                lib.log_import(path, outcome)
        findings = {f.key: f for f in check(lib, settings)}
        assert [os.path.basename(p) for p in findings["unimported-duplicate"].items] == ["dup.cbz"]
        assert sorted(os.path.basename(p) for p in findings["unimported-skipped"].items) == ["broke.cbz", "skip.cbz"]
        assert [os.path.basename(p) for p in findings["unimported"].items] == ["new.cbz"]
        assert "import --skipped" in findings["unimported-skipped"].advice and "duplicates.action" in findings["unimported-duplicate"].advice


# ---------------------------------------------------------------- the report says what each line is about
def test_albums_no_file_is_linked_to_are_forgotten_by_fix_unless_they_hold_something_of_yours(env, tmp_path):
    # found on a real library: 529 albums no file was linked to, left behind when files were linked to another album or unlinked
    db, settings, make_cbz = env
    here = make_cbz("Here.cbz")
    with Library(db) as lib:
        lib.add_file(here, lib.add_album(AlbumInfo("b", "1", "Kept: has its file")))
        left = lib.add_album(AlbumInfo("b", "2", "Left behind"))
        edited = lib.add_album(AlbumInfo("b", "3", "Edited by hand"))
        lib.edit_album(edited, {"title": "Mine"})
        marked = lib.add_album(AlbumInfo("b", "4", "Marked"))
        lib.set_attr("album", marked, "mine", "yes")
        findings = check(lib, settings)
        finding = next(f for f in findings if f.key == "albums-without-file")
        assert finding.fixable and finding.data == [left] and "linked to no file" in finding.problem
        assert any("forgot 1 album(s)" in line for line in fix(lib, settings, findings))
        assert lib.get_album(left) is None and lib.get_album(edited) and lib.get_album(marked)  # what holds a hand edit or a mark stays


def test_nothing_is_forgotten_when_the_files_of_the_library_are_not_found(env, tmp_path):
    db, settings, make_cbz = env
    with Library(db) as lib:
        album = lib.add_album(AlbumInfo("b", "1", "Un"))
        with lib.conn:
            lib.conn.execute("INSERT INTO files(path, md5, size, format) VALUES (?, 'm', 1, 'cbz')", (str(tmp_path / "away" / "a.cbz"),))
        findings = check(lib, settings)
        assert any("kept the 1 album(s)" in line for line in fix(lib, settings, findings)) and lib.get_album(album)


def test_covers_bdnex_cached_are_no_news_and_files_it_did_not_make_are(env, tmp_path):
    db, settings, make_cbz = env
    covers = settings.cover_path
    (covers / "bedetheque" / "167752").mkdir(parents=True)
    (covers / "bedetheque" / "167752" / "cover.jpg").write_bytes(b"x")  # the cache of an album that is not in the library: reused when needed
    (covers / "bedetheque" / "100").mkdir(parents=True)
    (covers / "bedetheque" / "100" / "out.bin").write_bytes(b"x")  # not a cover
    (covers / "bedetheque" / "100056").mkdir(parents=True)
    (covers / "bedetheque" / "100056" / "tmux-client-1401554.log").write_bytes(b"x")
    with Library(db) as lib:
        orphans = next(f for f in check(lib, settings) if f.key == "cover-orphans")
    assert sorted(orphans.items) == ["bedetheque/100/out.bin", "bedetheque/100056/tmux-client-1401554.log"] and "not covers bdnex keeps" in orphans.problem


# ------------------------------------------------------------------ found by mutation testing: the "disk is not mounted" guard
def test_most_of_the_files_gone_means_an_absent_disk_but_a_few_lost_files_do_not():
    from bdnex.library import health

    most = health.MOST_GONE
    assert health._mostly_gone(gone=int(10 * most) + 1, total=10) is True
    assert health._mostly_gone(gone=int(10 * most), total=10) is False  # exactly the limit is not "more than"
    assert health._mostly_gone(gone=9, total=9) is False  # under ten files, one cannot tell a disk from a few lost files
    assert health._mostly_gone(gone=10, total=10) is True and health._mostly_gone(gone=0, total=500) is False


# ---------------------------------------------------------------- groups of checks, damaged files
def _library_with_one_of_each(env, tmp_path):
    db, settings, make_cbz = env
    lib = Library(db)
    album = lib.add_album(AlbumInfo("bedetheque", "1", "Un", language="fr"))
    lib.add_album(AlbumInfo("bedetheque", "2", "Sans fichier", language="fr"))
    broken, gone, loose = make_cbz("broken.cbz"), make_cbz("gone.cbz"), make_cbz("loose.cbz")
    lib.add_file(broken, album)
    lib.add_file(gone, album)
    lib.add_file(loose)
    lib.conn.execute("UPDATE files SET corrupted = 1 WHERE path = ?", (lib._store(broken),))
    lib.conn.commit()
    os.remove(gone)
    lib.add_trash("/x/a.cbr", str(tmp_path / "trash" / "a.cbr"), "converted")
    return lib, settings, broken


def test_damaged_files_are_a_finding_that_leads_to_the_library_filter_that_lists_them(env, tmp_path):
    lib, settings, broken = _library_with_one_of_each(env, tmp_path)
    with lib:
        found = {f.key: f for f in check(lib, settings)}
    damaged = found["damaged"]
    assert damaged.items == [broken] and damaged.group == "files"
    assert damaged.facet == "Other:damaged"  # the page's link: the overview tile says "damaged files" and used to lead to a page without them
    assert "1 file(s) did not open cleanly" in damaged.problem


def test_a_file_that_is_gone_is_missing_not_also_damaged(env, tmp_path):
    lib, settings, broken = _library_with_one_of_each(env, tmp_path)
    with lib:
        lib.conn.execute("UPDATE files SET corrupted = 1")
        lib.conn.commit()
        found = {f.key: f for f in check(lib, settings)}
    assert all("gone.cbz" not in item for item in found["damaged"].items)


@pytest.mark.parametrize("group, expected", [
    ("files", {"damaged", "missing", "unmatched"}),
    ("albums", {"albums-without-file"}),
    ("trash", {"trash-dead"}),
    ("matches", set()),
    ("database", set()),
])
def test_one_group_gives_only_its_own_findings(env, tmp_path, group, expected):
    lib, settings, _ = _library_with_one_of_each(env, tmp_path)
    with lib:
        everything = check(lib, settings)
        one = check(lib, settings, only=[group])
    assert expected <= keys(one)
    assert all(f.group == group for f in one)
    assert keys(one) == {f.key for f in everything if f.group == group}  # nothing is lost by asking for it alone, nothing of another group comes


def test_a_group_that_does_not_read_the_disk_does_not(env, tmp_path, monkeypatch):
    lib, settings, _ = _library_with_one_of_each(env, tmp_path)
    reads = []
    real = os.path.exists
    monkeypatch.setattr("bdnex.library.health.os.path.exists", lambda p: reads.append(p) or real(p))
    with lib:
        check(lib, settings, only=["albums", "trash", "database"])
        assert not any(str(p).endswith(".cbz") for p in reads)
        check(lib, settings, only=["files"])
    assert any(str(p).endswith("gone.cbz") for p in reads)


def test_every_finding_key_belongs_to_a_group():
    import re
    from pathlib import Path

    from bdnex.library import health

    source = Path(health.__file__).read_text()
    made = set(re.findall(r'Finding\(\s*"([a-z-]+)"', source))
    assert made - {"matches"} <= set(health.GROUP_OF), made - set(health.GROUP_OF)  # a new check with no group would run with none of the buttons
    assert set(health.GROUP_OF.values()) <= set(health.GROUPS)


def test_an_unknown_group_is_refused(env):
    db, settings, _ = env
    with Library(db) as lib, pytest.raises(ValueError, match="no such group"):
        check(lib, settings, only=["everything"])


def test_the_command_checks_one_group_when_asked(env, tmp_path):
    lib, settings, _ = _library_with_one_of_each(env, tmp_path)
    lib.close()
    out = io.StringIO()
    assert check_cmd.run(["--only", "albums"], out=out) == 1
    assert "linked to no file" in out.getvalue() and "not on disk" not in out.getvalue()
    out = io.StringIO()
    check_cmd.run(["--only", "files", "--only", "trash"], out=out)
    assert "not on disk" in out.getvalue() and "trash record" in out.getvalue() and "linked to no file" not in out.getvalue()


def test_matches_asked_with_only_is_still_looked_at(env, tmp_path):
    lib, settings, _ = _library_with_one_of_each(env, tmp_path)
    lib.close()
    out = io.StringIO()
    assert check_cmd.run(["--only", "albums", "--matches"], out=out) == 1  # (no error: --matches adds its group)
