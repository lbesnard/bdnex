"""``bdnex check --editions``: the edition each file's cover looks like, recorded only with --fix, covers downloaded only with --fetch."""

import io
import zipfile

import pytest
import yaml

pytest.importorskip("cv2")

from bdnex.config import build_settings  # noqa: E402
from bdnex.importer import covers  # noqa: E402
from bdnex.library import AlbumInfo, Library, SeriesInfo  # noqa: E402
from bdnex.ui import check_cmd  # noqa: E402

from library.test_editions import EDITIONS, art, jpeg  # noqa: E402


@pytest.fixture
def env(tmp_path, monkeypatch):
    db = tmp_path / "lib.sqlite"
    conf = tmp_path / "bdnex.yaml"
    conf.write_text(yaml.safe_dump({"config_version": 2, "library": str(db), "cover": {"dir": str(tmp_path / "covers")}}))
    monkeypatch.setenv("BDNEX_CONFIG", str(conf))
    settings = build_settings(yaml.safe_load(conf.read_text()))[0]
    paths = {}
    with Library(db) as lib:
        album = lib.add_album(AlbumInfo("bedetheque", "2521", "L'ange rouillé", series=SeriesInfo("bedetheque", "s", "Gunnm"), volume=1,
                                        extra={"editions": EDITIONS}))
        single = lib.add_album(AlbumInfo("bedetheque", "7", "Seul", series=SeriesInfo("bedetheque", "s7", "Seul"), volume=1, extra={"editions": EDITIONS[:1]}))
        for name, seed, target in (("known", 2, album), ("odd", 77, album), ("alone", 2, single)):
            path = tmp_path / f"{name}.cbz"
            with zipfile.ZipFile(path, "w") as zf:
                zf.writestr("page000.jpg", jpeg(art(seed)))
            lib.add_file(str(path), target)
            paths[name] = str(path)
    return db, settings, paths


def with_covers(settings, seeds=(1, 2, 3)):
    for edition, seed in zip(EDITIONS, seeds):
        covers.save_edition_cover(settings.cover_path, "bedetheque", "2521", edition["id"], jpeg(art(seed)))


def run(*args):
    out = io.StringIO()
    code = check_cmd.run(list(args), out=out)
    return code, out.getvalue()


def test_without_covers_it_says_there_is_nothing_to_compare_and_how_to_get_them(env):
    code, text = run("--editions")
    assert code == 0 and "2 file(s) on albums with several editions" in text and "2 with no edition cover downloaded" in text
    assert "--fetch" in text and "alone" not in text  # (a one-edition album is not listed)


def test_it_reports_the_clear_ones_and_records_nothing_without_fix(env):
    db, settings, paths = env
    with_covers(settings)
    code, text = run("--editions")
    assert code == 0 and "known.cbz: edition a2005 (cover" in text and "odd.cbz: no edition stands out" in text
    assert "1 could be chosen by cover" in text and "1 where the cover does not tell them apart" in text and "--fix" in text
    with Library(db) as lib:
        assert lib.get_file(paths["known"])["edition"] is None


def test_fix_records_the_clear_ones_in_one_undoable_step_and_a_second_run_leaves_them(env):
    from bdnex.library import journal

    db, settings, paths = env
    with_covers(settings)
    code, text = run("--editions", "--fix")
    assert code == 0 and "edition a2005" in text and "1 chosen" in text
    with Library(db) as lib:
        assert lib.get_file(paths["known"])["edition"] == "41070" and lib.get_file(paths["odd"])["edition"] is None
        assert journal.undo(lib)
        assert lib.get_file(paths["known"])["edition"] is None
    run("--editions", "--fix")
    again = run("--editions")[1]
    assert "1 already chosen" in again


def test_a_query_limits_the_files(env):
    db, settings, paths = env
    with_covers(settings)
    code, text = run("--editions", "filename:known")
    assert "1 file(s) on albums with several editions" in text and "odd.cbz" not in text


def test_fetch_downloads_what_is_missing_then_compares(env, monkeypatch):
    db, settings, paths = env
    asked = []

    class Source:
        fetch_errors = (OSError,)

        def fetch_cover(self, url):
            asked.append(url)
            return jpeg(art({"https://x/gunnm01.jpg": 1, "https://x/a.jpg": 2, "https://x/b.jpg": 3}[url]))

    monkeypatch.setattr("bdnex.importer.registry.create_source", lambda name, library, settings: Source())
    code, text = run("--editions", "--fetch")
    assert sorted(asked) == sorted(e["cover_url"] for e in EDITIONS) and "3 cover(s)" in text and "known.cbz: edition a2005" in text
    asked.clear()
    run("--editions", "--fetch")
    assert asked == []  # what is on disk is not asked for again


def test_fetch_alone_is_refused(env):
    assert run("--fetch")[0] == 2  # (it is an option of --editions)


def test_a_spare_chosen_before_as_another_edition_is_freed_by_fix(env):
    """A choice made by an older bdnex left the file a spare version of an edition it is not: --fix frees it (and says so before)."""
    from bdnex.library import journal

    db, settings, paths = env
    with Library(db) as lib:
        album_id = lib.get_file(paths["known"])["album_id"]
        lib.set_file_fields(paths["known"], spare=1, edition="41070")  # as an older bdnex left it
        lib.set_file_fields(paths["odd"], spare=0, edition="2521")
        lib.conn.commit()
    code, text = run("--editions")
    assert "known.cbz" in text and "would stop being a spare version" in text and "1 spare version(s) that are another edition to free" in text
    with Library(db) as lib:
        assert lib.get_file(paths["known"])["spare"] == 1  # (a preview changes nothing)
    code, text = run("--editions", "--fix")
    assert "no longer a spare version" in text
    with Library(db) as lib:
        assert lib.get_file(paths["known"])["spare"] == 0 and lib.get_file(paths["odd"])["spare"] == 0
        assert journal.undo(lib) and lib.get_file(paths["known"])["spare"] == 1  # one step to take back


def test_a_spare_of_the_same_edition_as_the_main_file_stays_a_spare(env):
    db, settings, paths = env
    with Library(db) as lib:
        lib.set_file_fields(paths["known"], spare=1, edition="41070")
        lib.set_file_fields(paths["odd"], spare=0, edition="41070")
        lib.conn.commit()
    code, text = run("--editions", "--fix")
    assert "another book" not in text
    with Library(db) as lib:
        assert lib.get_file(paths["known"])["spare"] == 1


def test_the_plain_check_finds_it_and_check_fix_frees_it(env):
    from bdnex.library.health import check, fix

    db, settings, paths = env
    with Library(db) as lib:
        lib.set_file_fields(paths["known"], spare=1, edition="41070")
        lib.set_file_fields(paths["odd"], spare=0, edition="2521")
        lib.conn.commit()
        found = {f.key: f for f in check(lib, settings)}
        assert "spare-editions" in found and found["spare-editions"].fixable and found["spare-editions"].items == [paths["known"]]
        assert any("main file" in line for line in fix(lib, settings, list(found.values())))
        assert lib.get_file(paths["known"])["spare"] == 0
        assert "spare-editions" not in {f.key for f in check(lib, settings)}


def test_the_plain_check_leaves_a_spare_of_the_same_edition_alone(env):
    from bdnex.library.health import check

    db, settings, paths = env
    with Library(db) as lib:
        lib.set_file_fields(paths["known"], spare=1, edition="41070")
        lib.set_file_fields(paths["odd"], spare=0, edition="41070")
        lib.conn.commit()
        assert "spare-editions" not in {f.key for f in check(lib, settings)}


def wrongly(env, by_hand=False):
    """The file whose cover is a2005's, recorded as the original."""
    from bdnex.library import editions

    db, settings, paths = env
    with_covers(settings)
    with Library(db) as lib:
        editions.choose(lib, paths["known"], str(EDITIONS[0]["id"]), by_hand=by_hand)


def edition_of(env):
    with Library(env[0]) as lib:
        return lib.get_file(env[2]["known"])["edition"]


def test_without_recheck_a_chosen_edition_is_never_changed(env):
    wrongly(env)
    run("--editions", "--fix")
    assert edition_of(env) == str(EDITIONS[0]["id"])


def test_recheck_previews_the_closer_edition_and_fix_changes_it(env):
    wrongly(env)
    code, text = run("--editions", "--recheck")
    assert code == 0 and "-> a2005 (cover" in text and "1 to change" in text
    assert edition_of(env) == str(EDITIONS[0]["id"])
    code, text = run("--editions", "--recheck", "--fix")
    assert code == 0 and "1 changed" in text
    assert edition_of(env) == "41070"
    assert "0 changed" in run("--editions", "--recheck", "--fix")[1]


def test_an_edition_picked_by_hand_is_left_alone(env):
    wrongly(env, by_hand=True)
    code, text = run("--editions", "--recheck", "--fix")
    assert "1 you chose yourself" in text and edition_of(env) == str(EDITIONS[0]["id"])


def test_a_choice_that_is_not_by_hand_takes_the_mark_off(env):
    from bdnex.library import editions

    wrongly(env, by_hand=True)
    with Library(env[0]) as lib:
        editions.choose(lib, env[2]["known"], str(EDITIONS[0]["id"]))
    run("--editions", "--recheck", "--fix")
    assert edition_of(env) == "41070"


def test_the_change_is_one_step_of_undo(env):
    from bdnex.library import journal

    wrongly(env)
    run("--editions", "--recheck", "--fix")
    with Library(env[0]) as lib:
        journal.undo(lib)
    assert edition_of(env) == str(EDITIONS[0]["id"])


@pytest.mark.parametrize("chosen, best, changes", [(10.0, 29.9, False), (10.0, 30.0, True), (45.0, 60.0, False), (None, 90.0, False)])
def test_only_a_clearly_closer_cover_changes_it(chosen, best, changes):
    from bdnex.library.editions import Found, Ranked, closer

    mine, other = Ranked({"id": 1}, chosen, None), Ranked({"id": 2}, best, None)
    found = Found({"edition": "1"}, {}, [], [other, mine], other)
    assert (closer(found) is other) is changes


def test_a_file_that_is_surely_not_the_original_is_told_from_one_that_nothing_fits(env):
    db, settings, paths = env
    with_covers(settings, (1, 2, 2))  # two reprints with one cover, and it is the file's
    code, text = run("--editions", "--fix")
    assert "known.cbz: not the original, and no reprint stands out" in text and "odd.cbz: no edition stands out" in text
    assert "2 where the cover does not tell them apart" in text and "1 of these are surely not the original" in text
    with Library(db) as lib:
        assert lib.get_file(paths["known"])["edition"] is None  # (listed only: which one is yours to say)


def test_the_closest_is_only_for_a_file_whose_original_is_ruled_out():
    from bdnex.library import editions

    options = [{"id": n} for n in "abc"]

    def of(*scores):
        found = editions.closest([editions.Ranked(o, s, None) for o, s in zip(options, scores)], options[0])
        return found and found.edition["id"]

    assert of(1, 50, 49) == "b" and of(42, 50, 49) == "b"
    assert of(43, 50, 49) is None and of(None, 50, 49) is None and of(1, 50, 30) is None and of(1, 11, 11) is None


def test_the_question_stays_open_until_you_pick_one(env):
    from bdnex.library import editions

    db, settings, paths = env
    with_covers(settings, (1, 2, 2))
    with Library(db) as lib:
        assert editions.still_open(lib, settings, paths["known"]) is None  # (no edition is used)
        editions.choose(lib, paths["known"], EDITIONS[1]["id"])
        assert editions.still_open(lib, settings, paths["known"]).startswith(editions.UNCLEAR)
        editions.choose(lib, paths["known"], EDITIONS[1]["id"], by_hand=True)
        assert editions.still_open(lib, settings, paths["known"]) is None
