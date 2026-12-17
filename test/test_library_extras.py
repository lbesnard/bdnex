"""Library behaviour the web page relies on: links by hand, the album search, config options."""

import shutil

import pytest
import yaml

from bdnex.config import load_config
from bdnex.library import AlbumInfo, Library, SeriesInfo
from bdnex.library import review_batch as batch


@pytest.fixture
def env(tmp_path, monkeypatch, make_cbz):
    root = tmp_path / "comics"
    db = tmp_path / "lib.sqlite"
    conf = tmp_path / "bdnex.yaml"
    conf.write_text(yaml.safe_dump({"config_version": 2, "library": str(db), "collection_path": str(root), "cover": {"check": False}}))
    monkeypatch.setenv("BDNEX_CONFIG", str(conf))
    paths = {}
    with Library(db, root=root) as lib:
        tintin = SeriesInfo("b", "t", "Tintin")
        for n in (1, 2, 3):
            album = lib.add_album(AlbumInfo("b", f"t{n}", f"Tintin {n}", series=tintin, volume=n, year=1950 + n))
            (root / "Series" / "Tintin").mkdir(parents=True, exist_ok=True)
            path = str(root / "Series" / "Tintin" / f"Tintin T{n}.cbz")
            shutil.copy(make_cbz(f"t{n}.cbz", pages=3), path)
            lib.add_file(path, album)
            lib.log_import(path, "tagged", 95.0, album)
            paths[f"t{n}"] = path
        klez = lib.add_album(AlbumInfo("b", "k5", "Kishinev-des-fous", series=SeriesInfo("b", "k", "Klezmer"), volume=5, year=2012))
        (root / "Series" / "Klezmer").mkdir(parents=True)
        for name, pages in (("main", 4), ("spare", 7)):
            path = str(root / "Series" / "Klezmer" / f"Klezmer T05 {name}.cbz")
            shutil.copy(make_cbz(f"k{name}.cbz", pages=pages), path)
            lib.add_file(path, klez)
            lib.log_import(path, "tagged", 90.0, klez)
            paths[name] = path
        lib.set_file_fields(paths["spare"], spare=1)
        lib.set_attr("file", lib.get_file(paths["t1"])["id"], batch.CHECKED, "keep")
    return db, root, paths


def test_a_doubtful_file_you_link_is_no_longer_doubtful_after_the_fetch(env):
    db, root, paths = env
    with Library(db, root=root) as lib:
        lib.flag_review(paths["t2"], "looks like another volume")
        settings = load_config().settings
        row = next(r for r in batch.next_batch(lib, settings, size=50, everything=True) if r.path == paths["t2"])
        row.link, row.kind = "doubtful", "wrong"
        batch.link_info(lib, row, AlbumInfo("b", "t2", "Tintin 2", series=SeriesInfo("b", "t", "Tintin"), volume=2))
        assert row.link == "manual" and row.kind == "ok"  # at once, before any page
        lib.log_import(paths["t2"], "tagged", 97.0)  # what the fetch's import recorded
        lib.flag_review(paths["t2"], "doubt again")  # the page may find something against it, but you chose this album: no flag, no Review entry
        assert lib.get_file(paths["t2"])["review"] is None


def test_the_search_list_shows_the_author_and_year_the_library_already_has(env):
    db, root, paths = env
    with Library(db, root=root) as lib:
        album = lib.find_album("b", "t2")
        lib.edit_album(album, {"credits": {"Writer": ["Hergé"]}})
        assert batch.known_about(lib, "b", "t2") == ("Hergé", "1952")
        assert batch.known_about(lib, "b", "t", series=True)[1] == "1951"  # a series: its first year
        assert batch.known_about(lib, "b", "unknown") == ("", "")  # not fetched: nothing, no error


def big_page() -> bytes:
    import pymupdf

    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 800, 1200))
    pix.set_rect(pix.irect, (200, 120, 40))
    return pix.tobytes("png")


def test_the_picture_option_is_in_the_config_with_chafa_as_the_default():
    settings = load_config().settings
    assert settings.cover.picture == "symbols"


def test_a_page_has_its_would_go_to_at_once_without_waiting_for_the_plan_of_the_library(env):
    from bdnex.library import browse

    db, root, paths = env
    settings = load_config().settings
    with Library(db, root=root) as lib:
        rows = browse.rows_for_many(lib, settings, [("folder", "Series/Tintin")], planned=None)  # no plan yet: the first seconds of the screen
        assert len(rows) == 3 and all(r.dest.startswith("Series/Tintin/") for r in rows)
        only = browse.plan(lib, settings, files=[rows[0].file_id])
        assert list(only) == [rows[0].file_id] and only[rows[0].file_id] == rows[0].dest


def test_the_redraw_option_is_in_the_config_with_its_own_comment_and_off_by_default():
    from bdnex import config_template

    assert load_config().settings.cover.redraw_after_picture is False
    line = next(raw for raw in config_template.DEFAULTS_PATH.read_text(encoding="utf-8").splitlines() if "redraw_after_picture:" in raw)
    assert config_template._help_of(line) is not None  # a comment of its own, on the line (the user's file gets it with `bdnex config`)


def test_a_spare_version_can_go_inside_the_albums_own_folder():
    from pathlib import Path
    from types import SimpleNamespace

    from bdnex.organizer.organizer import Organizer

    def settings(place):
        return SimpleNamespace(duplicates=SimpleNamespace(versions_dir="_versions", versions_place=place))

    root = Path("/lib")
    top = Organizer._spare_path(SimpleNamespace(settings=settings("top")), root, ["Series", "Tintin"], "Tintin - T01.cbz")
    beside = Organizer._spare_path(SimpleNamespace(settings=settings("beside")), root, ["Series", "Tintin"], "Tintin - T01.cbz")
    assert top == "/lib/_versions/Series/Tintin/Tintin - T01.cbz"
    assert beside == "/lib/Series/Tintin/_versions/Tintin - T01.cbz"


def test_a_new_config_file_starts_with_the_collection_and_cycle_templates():
    import yaml

    from bdnex import config
    from bdnex.config_template import complete

    text, _ = complete(config.USER_TEMPLATE.format(version=config.CONFIG_VERSION, placeholder="/comics"))
    settings, _, _ = config.build_settings(yaml.safe_load(text))
    assert settings.paths.series.startswith("Series/%ifdef{collection,$collection}/$series%ifdef{cycle, - Cycle $cycle:02}/")
    assert settings.paths.oneshot == "OneShot/$title ($authors) [$year]/$title ($authors) [$year]"
    assert settings.duplicates.versions_place == "beside" and settings.duplicates.version_labels[:2] == ["Noir et blanc", "Autres couleurs"]


def saved_place_of(db, root):
    from bdnex.ui.review_cmd import saved_place

    with Library(db, root=root) as lib:
        return saved_place(lib)
