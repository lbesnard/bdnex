"""A file an import looked at and did not link is still in the library, with no album, for you to finish: the docs promise that what is not
sure "waits for you" (found on a real library: 1 846 files were skipped or judged duplicates and were nowhere but in the import log)."""

import os

from bdnex.importer.session import DUPLICATE, SKIPPED, TAGGED

from helpers import ALBUM_URL, FakeWeb
from .test_duplicates import Chooser, two_files
from .test_session import FILE, Bedetheque, Env, make_settings


def strict_env(tmp_path, **kw):
    env = Env(FakeWeb(), make_settings(match={"strong_threshold": 100}), prompter=None, auto="all", **kw)
    env.source.update_sitemaps()
    env.source.album_info = lambda url, recache=False: Bedetheque.album_info(env.source, ALBUM_URL, recache)
    env.lib.root = str(tmp_path)  # the collection: the files made by `make_cbz` are in it
    return env


def test_a_skipped_file_is_recorded_with_no_album_and_listed_as_unmatched_once(make_cbz, tmp_path):
    env = strict_env(tmp_path)
    path = make_cbz("zzzzzzzzzz qqqqqqqq.cbz", pages=7)
    assert env.session.import_file(path).outcome == SKIPPED
    row = env.lib.get_file(path)
    assert row is not None and row["album_id"] is None and row["size"] == os.path.getsize(path)  # nothing was read: only what the disk entry says
    assert [r["path"] for r in env.lib.unmatched()] == [path]  # once, as the import log says skipped
    assert env.lib.last_import(path)["outcome"] == SKIPPED


def test_a_duplicate_is_recorded_with_no_album_too(make_cbz, tmp_path):
    env = Env(FakeWeb(), make_settings(), Chooser("skip"))
    env.source.update_sitemaps()
    env.source.album_info = lambda url, recache=False: Bedetheque.album_info(env.source, ALBUM_URL, recache)
    env.lib.root = str(tmp_path)
    first, second = two_files(make_cbz, env, pages=(5, 3))
    assert env.session.import_file(second).outcome == DUPLICATE
    row = env.lib.get_file(second)
    assert row is not None and row["album_id"] is None  # the album keeps its own file; this copy waits in the library
    assert env.lib.get_file(env.lib.files_for_album(first.album_id)[0]["path"])["album_id"] == first.album_id


def test_a_preview_records_nothing_and_a_file_outside_the_collection_is_not_recorded(make_cbz, tmp_path):
    previewing = strict_env(tmp_path, pretend=True)
    path = make_cbz("zzzzzzzzzz qqqqqqqq.cbz", pages=7)
    previewing.session.import_file(path)
    assert previewing.lib.get_file(path) is None
    env = strict_env(tmp_path / "elsewhere")  # the collection is another folder: this file is a source's, or outside
    env.session.import_file(path)
    assert env.lib.get_file(path) is None


def test_a_matched_file_is_linked_as_before(make_cbz, tmp_path):
    env = strict_env(tmp_path)
    env.settings = None
    path = make_cbz("Nains Redwin forge.cbz")
    result = env.session.import_file(path)
    assert result.outcome == TAGGED and env.lib.get_file(path)["album_id"] is not None


def test_a_recorded_file_is_matched_by_the_next_import_and_the_skip_is_still_remembered(make_cbz, tmp_path):
    from bdnex.importer.session import ImportSession

    env = strict_env(tmp_path)
    path = make_cbz("Nains Redwin.cbz")
    # strict (threshold 100): the album is only a medium match, so the file is skipped and recorded without an album
    first = env.session.import_file(path)
    assert first.outcome == SKIPPED and env.lib.get_file(path)["album_id"] is None
    lenient = ImportSession(env.lib, env.source, make_settings(match={"strong_threshold": 70, "medium_threshold": 60}), prompter=None, auto="all", force=True)
    assert lenient.import_file(path).outcome == TAGGED and env.lib.get_file(path)["album_id"] is not None  # the row does not get in the way
