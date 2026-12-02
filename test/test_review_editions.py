"""The review screen's `I`: the editions of the file's album, its cover beside each one's, a choice by hand or by cover, one step for `z`."""

import asyncio
import zipfile

import pytest

pytest.importorskip("cv2")

from bdnex.config import load_config  # noqa: E402
from bdnex.importer import covers  # noqa: E402
from bdnex.library import Library, editions  # noqa: E402
from bdnex.ui import review_editions, review_tui  # noqa: E402

from library.test_editions import EDITIONS, art, jpeg  # noqa: E402
from test_review_tui import FakeSource, env, settle  # noqa: E402,F401


def give_editions(db, files, seeds=None, many=True):
    """The album of the 'wrong' file gets three editions (and, with ``seeds``, their covers on disk); the file's own cover is art(2)."""
    settings = load_config().settings
    path = files["wrong"]
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("page000.jpg", jpeg(art(2)))
        zf.writestr("page001.jpg", jpeg(art(8)))
    with Library(db) as lib:
        row = lib.get_file(path)
        lib.add_file(path, row["album_id"])
        album = lib.get_album(row["album_id"])
        lib.conn.execute("UPDATE albums SET extra = json_set(extra, '$.editions', json(?)) WHERE id = ?",
                         (__import__("json").dumps(EDITIONS if many else EDITIONS[:1]), album["id"]))
        lib.conn.commit()
        for edition, seed in zip(EDITIONS, seeds or ()):
            covers.save_edition_cover(settings.cover_path, album["source"], album["source_id"], edition["id"], jpeg(art(seed)))
    return path


def run(db, files, script):
    settings = load_config().settings
    seen = {}

    async def go():
        with Library(db) as lib:
            app = review_tui.ReviewApp(lib, settings, FakeSource(), 50, (), True)
            async with app.run_test(size=(170, 45)) as pilot:
                await settle(app, pilot)
                table = app.query_one("DataTable")
                table.move_cursor(row=[r.path for r in app.rows].index(files["wrong"]))
                await settle(app, pilot)
                await script(app, pilot)
                await settle(app, pilot)
                seen["edition"] = lib.get_file(files["wrong"])["edition"]
                seen["screen"] = type(app.screen).__name__

    asyncio.run(go())
    return seen


@pytest.fixture(autouse=True)
def no_download(monkeypatch):
    """The screen downloads what is missing with its own source: never the real site."""
    class Source:
        fetch_errors = (OSError,)

        def fetch_cover(self, url):
            raise OSError("no network in a test")

    monkeypatch.setattr("bdnex.importer.registry.create_source", lambda name, library, settings: Source())


def test_I_lists_the_editions_and_Enter_says_the_file_is_the_highlighted_one(env):
    db, files = env
    give_editions(db, files)

    async def script(app, pilot):
        await pilot.press("I")
        await settle(app, pilot)
        assert isinstance(app.screen, review_editions.EditionScreen)
        options = app.screen.query_one("OptionList")
        assert options.option_count == 3
        await pilot.press("down", "enter")
        await settle(app, pilot)

    seen = run(db, files, script)
    assert seen["edition"] == "41070" and seen["screen"] != "EditionScreen"


def test_the_edition_whose_cover_the_file_has_is_starred_and_m_picks_it(env):
    db, files = env
    give_editions(db, files, seeds=(1, 2, 3))
    shown = {}

    async def script(app, pilot):
        await pilot.press("I")
        await settle(app, pilot)
        options = app.screen.query_one("OptionList")
        shown["lines"] = [str(options.get_option_at_index(i).prompt) for i in range(options.option_count)]
        await pilot.press("m")
        await settle(app, pilot)

    seen = run(db, files, script)
    assert shown["lines"][0].startswith(" ★ a2005") and "★" not in "".join(shown["lines"][1:])  # (the best cover is listed first)
    assert seen["edition"] == "41070"


def test_m_with_no_cover_to_compare_chooses_nothing_and_says_why(env):
    db, files = env
    give_editions(db, files)
    said = {}

    async def script(app, pilot):
        await pilot.press("I")
        await settle(app, pilot)
        await pilot.press("m")
        await settle(app, pilot)
        said["text"] = str(app.screen.query_one("#edstatus").render())

    seen = run(db, files, script)
    assert seen["edition"] is None and seen["screen"] == "EditionScreen" and "no edition stands out" in said["text"]


def test_n_goes_back_to_not_chosen_and_z_takes_the_choice_back(env):
    db, files = env
    give_editions(db, files)

    async def script(app, pilot):
        await pilot.press("I")
        await settle(app, pilot)
        await pilot.press("down", "down", "enter")
        await settle(app, pilot)
        assert app.library.get_file(files["wrong"])["edition"] == "290587"
        await pilot.press("z")  # one step
        await settle(app, pilot)
        assert app.library.get_file(files["wrong"])["edition"] is None
        await pilot.press("Z", "I")
        await settle(app, pilot)
        await pilot.press("n")
        await settle(app, pilot)

    seen = run(db, files, script)
    assert seen["edition"] is None


def test_an_album_with_one_edition_or_no_album_has_nothing_to_choose(env):
    db, files = env
    give_editions(db, files, many=False)

    async def script(app, pilot):
        await pilot.press("I")
        await settle(app, pilot)

    assert run(db, files, script)["screen"] != "EditionScreen"

    async def loose(app, pilot):
        table = app.query_one("DataTable")
        table.move_cursor(row=[r.path for r in app.rows].index(files["loose"]))
        await pilot.press("I")
        await settle(app, pilot)

    assert run(db, files, loose)["screen"] != "EditionScreen"


def test_what_is_missing_is_downloaded_by_the_screen_and_the_list_fills_in(env, monkeypatch):
    db, files = env
    give_editions(db, files)
    asked = []

    class Source:
        fetch_errors = (OSError,)

        def fetch_cover(self, url):
            asked.append(url)
            return jpeg(art(2 if url.endswith("a.jpg") else 5))

    monkeypatch.setattr("bdnex.importer.registry.create_source", lambda name, library, settings: Source())
    shown = {}

    async def script(app, pilot):
        await pilot.press("I")
        for _ in range(60):
            await settle(app, pilot)
            options = app.screen.query_one("OptionList")
            lines = [str(options.get_option_at_index(i).prompt) for i in range(options.option_count)]
            if "..." not in "".join(lines):
                break
            await asyncio.sleep(0.1)
        shown["lines"] = lines

    run(db, files, script)
    assert sorted(asked) == sorted(e["cover_url"] for e in EDITIONS) and "..." not in "".join(shown["lines"])
    assert shown["lines"][0].startswith(" ★ a2005")
