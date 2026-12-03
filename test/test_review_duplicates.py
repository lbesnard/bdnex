"""The duplicates screen of the review screen (`G`): the groups, an answer for each file, Enter resolves, and the Library's tools on the file under the cursor."""

import json
import os
import shutil

import pytest

pytest.importorskip("textual")

from bdnex.library import AlbumInfo, Library, SeriesInfo, dupes, labels  # noqa: E402
from bdnex.ui import review_duplicates  # noqa: E402

from test_review_extras import drive, env  # noqa: E402,F401  (the library the other review screen tests use)
from test_review_tui import settle  # noqa: E402


@pytest.fixture
def groups(env, make_cbz):
    """Klezmer (a main file and a spare one: the spare versions folder) plus Dolorès: two files of one album, 5 and 8 pages."""
    db, root, paths = env
    with Library(db, root=root) as lib:
        (root / "Series" / "Dolores").mkdir(parents=True)
        album = lib.add_album(AlbumInfo("b", "d1", "Dolorès", series=SeriesInfo("b", "dol", "Dolorès"), volume=1, year=1999, publisher="Dargaud",
                                        credits={"Writer": ["Dupont"], "Penciller": ["Martin"]}))
        for name, pages in (("Dolores T01.cbz", 5), ("Dolores T01 bis.cbz", 8)):
            path = str(root / "Series" / "Dolores" / name)
            shutil.copy(make_cbz(name, pages=pages), path)
            lib.add_file(path, album)
            lib.log_import(path, "tagged", 95.0, album)
            paths[name] = path
        paths["dolores_album"] = album
    return db, root, paths


def open_screen(app, pilot):
    async def go():
        await pilot.press("G")
        await settle(app, pilot)
        assert isinstance(app.screen, review_duplicates.DuplicatesScreen)
        return app.screen
    return go()


def cells(screen):
    table = screen.query_one("#dfiles")
    return [[str(cell) for cell in table.get_row_at(i)] for i in range(table.row_count)]


def test_g_opens_every_group_with_its_files_the_makers_and_the_best_file(groups):
    db, root, paths = groups
    seen = {}

    async def script(app, pilot, lib):
        screen = await open_screen(app, pilot)
        seen["groups"] = [(g["why"], len(g["files"])) for g in screen.groups]
        seen["counts"] = dict(screen.counts)
        index = next(i for i, g in enumerate(screen.groups) if g["common"]["series"] == "Dolorès")
        screen.show_group(index)
        await settle(app, pilot)
        seen["head"] = str(screen.query_one("#dhead").render())
        seen["rows"] = cells(screen)
        seen["suggest"] = screen.groups[index]["suggest"]["file_id"] == lib.get_file(paths["Dolores T01 bis.cbz"])["id"]

    drive(db, root, script)
    assert ("same album", 2) in seen["groups"] and ("spare version", 2) in seen["groups"] and ("identical content", 3) in seen["groups"] and seen["counts"]["open"] == 3  # (the Tintin fixtures: three identical files under three albums)
    assert "Dolorès · T01" in seen["head"] and "Writer: Dupont · Penciller: Martin" in seen["head"] and "Dargaud" in seen["head"] and "1999" in seen["head"]
    assert [row[1].lstrip("★ ") for row in seen["rows"]] == ["Dolores T01 bis.cbz", "Dolores T01.cbz"] and seen["rows"][0][3] == "8" and seen["suggest"]
    assert seen["rows"][0][1].startswith("★")  # the file to keep is starred


def test_every_file_needs_an_answer_before_enter_resolves_and_the_group_then_goes(groups):
    db, root, paths = groups
    seen = {}

    async def script(app, pilot, lib):
        screen = await open_screen(app, pilot)
        screen.show_group(next(i for i, g in enumerate(screen.groups) if g["common"]["series"] == "Dolorès"))
        await settle(app, pilot)
        await pilot.press("k")  # the first file (the 8 pages): keep
        seen["one"] = screen.state_of(screen.group())
        await pilot.press("enter")  # refused: the other file has no answer
        await settle(app, pilot)
        seen["still"] = screen.group()["common"]["series"]
        await pilot.press("down", "t")  # the second: trash
        seen["ready"] = screen.state_of(screen.group())
        await pilot.press("enter")
        await settle(app, pilot)
        seen["left"] = [g["common"]["series"] for g in screen.groups]
        seen["files"] = [os.path.exists(paths["Dolores T01 bis.cbz"]), os.path.exists(paths["Dolores T01.cbz"])]
        seen["main"] = lib.get_file(paths["Dolores T01 bis.cbz"])["spare"]

    drive(db, root, script)
    assert seen["one"][0] is False and "still need an answer" in seen["one"][1] and seen["still"] == "Dolorès"  # nothing changed
    assert seen["ready"] == (True, "")
    assert "Dolorès" not in seen["left"] and seen["files"] == [True, False]  # the worse one went to the trash (restorable)
    assert seen["main"] == 0


def test_keep_on_a_second_file_of_the_same_album_lets_go_of_the_first_and_a_second_press_takes_an_answer_back(groups):
    db, root, paths = groups
    seen = {}

    async def script(app, pilot, lib):
        screen = await open_screen(app, pilot)
        screen.show_group(next(i for i, g in enumerate(screen.groups) if g["common"]["series"] == "Dolorès"))
        await settle(app, pilot)
        await pilot.press("k", "down", "k")
        seen["both"] = [row[0] for row in cells(screen)]
        await pilot.press("k")  # again: takes it back
        seen["back"] = [row[0] for row in cells(screen)]
        await pilot.press("s", "u")  # a spare answer, then cleared
        seen["cleared"] = [row[0] for row in cells(screen)]

    drive(db, root, script)
    assert seen["both"] == ["·", "Keep"] and seen["back"] == ["·", "·"] and seen["cleared"] == ["·", "·"]


def test_another_version_asks_for_a_name_shows_the_title_and_can_remember_a_new_one(groups):
    db, root, paths = groups
    seen = {}

    async def script(app, pilot, lib):
        screen = await open_screen(app, pilot)
        screen.show_group(next(i for i, g in enumerate(screen.groups) if g["common"]["series"] == "Dolorès"))
        await settle(app, pilot)
        await pilot.press("k", "down", "v")
        await pilot.pause()
        popup = app.screen
        assert isinstance(popup, review_duplicates.VersionNameScreen)
        seen["options"] = [str(label) for label, _ in popup.query_one("#vpick")._options]
        popup.query_one("#vpick").value = review_duplicates.OTHER
        await pilot.pause()
        popup.query_one("#vname").value = "Couleurs 2021"
        await pilot.pause()
        seen["preview"] = str(popup.query_one("#vpreview").render())
        seen["remember_shown"] = popup.query_one("#vremember").display
        await pilot.click("#vok")
        await settle(app, pilot)
        seen["answers"] = [row[0] for row in cells(screen)]
        await pilot.press("enter")
        await settle(app, pilot)
        seen["labels"] = labels.version_labels(app.settings, lib)
        seen["title"] = lib.get_album(lib.get_file(paths["Dolores T01.cbz"])["album_id"])["title"]

    drive(db, root, script)
    assert seen["options"][0] == "(choose the name of the version)" and "Autres couleurs" in seen["options"] and seen["options"][-1] == "another name…"
    assert seen["preview"].strip() == "The title will read: Dolorès · T01 (Couleurs 2021)" and seen["remember_shown"] is True
    assert seen["answers"][0] == "Keep" and seen["answers"][1].startswith("Another version “Couleurs 2021”")
    assert seen["title"] == "Dolorès (Couleurs 2021)" and seen["labels"][-1] == "Couleurs 2021"  # the new name is kept for next time (the box was ticked)


def test_not_a_duplicate_leaves_the_files_and_the_resolved_ones_can_be_shown_again(groups):
    db, root, paths = groups
    seen = {}

    async def script(app, pilot, lib):
        screen = await open_screen(app, pilot)
        screen.show_group(next(i for i, g in enumerate(screen.groups) if g["common"]["series"] == "Dolorès"))
        await settle(app, pilot)
        await pilot.press("n")
        await settle(app, pilot)
        seen["open"] = [g["common"]["series"] for g in screen.groups]
        await pilot.press("a")
        await settle(app, pilot)
        seen["all"] = [(g["common"]["series"], (g["resolved"] or {}).get("how")) for g in screen.groups]
        seen["exist"] = [os.path.exists(paths["Dolores T01.cbz"]), os.path.exists(paths["Dolores T01 bis.cbz"])]

    drive(db, root, script)
    assert "Dolorès" not in seen["open"] and ("Dolorès", "not a duplicate") in seen["all"] and seen["exist"] == [True, True]


def test_a_file_whose_own_tags_disagree_with_its_album_is_warned_about(groups):
    db, root, paths = groups
    with Library(db, root=root) as lib:
        lib.conn.execute("UPDATE files SET embedded = ? WHERE path = ?", (json.dumps({"Series": "Autre série", "Writer": "Quelqu'un"}), lib._store(paths["Dolores T01.cbz"])))
        lib.conn.execute("UPDATE files SET embedded = ? WHERE path = ?", (json.dumps({"Series": "Dolorès", "Writer": "Dupont"}), lib._store(paths["Dolores T01 bis.cbz"])))
        lib.conn.commit()
    seen = {}

    async def script(app, pilot, lib):
        screen = await open_screen(app, pilot)
        screen.show_group(next(i for i, g in enumerate(screen.groups) if g["common"]["series"] == "Dolorès"))
        await settle(app, pilot)
        seen["tags"] = [row[6] for row in cells(screen)]
        await pilot.press("down")  # the file that disagrees
        await pilot.pause()
        seen["note"] = str(screen.query_one("#dnote").render())

    drive(db, root, script)
    assert seen["tags"] == ["✓", "⚠ Series, Writer"]
    assert "its own tags say: Series “Autre série” (the album: Dolorès)" in seen["note"]


def test_the_reviews_tools_work_on_the_file_under_the_cursor_and_the_group_follows_what_they_did(groups):
    db, root, paths = groups
    seen = {}

    async def script(app, pilot, lib):
        screen = await open_screen(app, pilot)
        screen.show_group(next(i for i, g in enumerate(screen.groups) if g["common"]["series"] == "Dolorès"))
        await settle(app, pilot)
        await pilot.press("o")
        await pilot.pause()
        seen["o"] = type(app.screen).__name__
        await pilot.press("escape")
        await settle(app, pilot)
        await pilot.press("e")
        await pilot.pause()
        seen["e"] = type(app.screen).__name__
        await pilot.press("escape")
        await settle(app, pilot)
        # the second file is linked to another album behind the screen's back (what `o` or `e` can end in): the group is not a duplicate any more
        other = lib.add_album(AlbumInfo("b", "d2", "Autre", volume=2))
        lib.conn.execute("UPDATE files SET album_id = ? WHERE path = ?", (other, lib._store(paths["Dolores T01.cbz"])))
        lib.conn.commit()
        dupes._groups_cache.clear()
        screen.on_screen_resume()
        await settle(app, pilot)
        seen["after"] = [g["common"]["series"] for g in screen.groups]

    drive(db, root, script)
    assert seen["o"] == "FuzzyScreen" and seen["e"] == "EditScreen"
    assert "Dolorès" not in seen["after"]  # (the one left on its album is alone: not a group)


def test_settle_identical_keeps_the_suggested_copy_after_asking(env, make_cbz):
    db, root, paths = env
    with Library(db, root=root) as lib:
        (root / "Series" / "Same").mkdir(parents=True)
        album = lib.add_album(AlbumInfo("b", "s1", "Pareil", series=SeriesInfo("b", "par", "Pareil"), volume=1))
        for name in ("a.cbz", "a copy.cbz"):
            path = str(root / "Series" / "Same" / name)
            shutil.copy(make_cbz("same.cbz", pages=6), path)
            lib.add_file(path, album)
            paths[name] = path
    seen = {}

    async def script(app, pilot, lib):
        screen = await open_screen(app, pilot)
        await pilot.press("i")
        await pilot.pause()
        seen["asked"] = type(app.screen).__name__
        await pilot.press("y")
        await settle(app, pilot)
        seen["left"] = [os.path.exists(paths["a.cbz"]), os.path.exists(paths["a copy.cbz"])]

    drive(db, root, script)
    assert seen["asked"] == "AskScreen" and sorted(seen["left"]) == [False, True]  # one copy kept, one in the trash


def test_the_review_screen_can_start_on_the_duplicates_screen(groups):
    import asyncio

    from bdnex.config import load_config
    from bdnex.ui import review_tui

    from test_review_tui import FakeSource

    db, root, paths = groups
    seen = {}

    async def go():
        with Library(db, root=root) as lib:
            app = review_tui.ReviewApp(lib, load_config().settings, FakeSource(), 50, (), True, False, tree=True, resume=None)
            app.open_duplicates = True  # `bdnex review --duplicates`
            async with app.run_test(size=(180, 50)) as pilot:
                await settle(app, pilot)
                seen["first"] = type(app.screen).__name__
                await pilot.press("escape")
                await settle(app, pilot)
                seen["back"] = type(app.screen).__name__

    asyncio.run(go())
    assert seen["first"] == "DuplicatesScreen" and seen["back"] != "DuplicatesScreen"  # it is the first thing seen, and Esc goes back to the review screen


def test_closing_the_screen_draws_again_what_it_trashed_in_the_review_screen(groups):
    db, root, paths = groups
    seen = {}

    async def script(app, pilot, lib):
        screen = await open_screen(app, pilot)
        screen.show_group(next(i for i, g in enumerate(screen.groups) if g["common"]["series"] == "Dolorès"))
        await settle(app, pilot)
        await pilot.press("S")  # the suggestion: keep the 8 pages, the 5 pages go to the spare versions folder (not identical)
        await pilot.press("enter")
        await settle(app, pilot)
        seen["changes"] = {"albums": set(screen.changes["albums"]), "trashed": set(screen.changes["trashed"])}
        await pilot.press("escape")
        await settle(app, pilot)
        seen["screen"] = type(app.screen).__name__

    drive(db, root, script)
    assert seen["changes"]["albums"] and seen["screen"] != "DuplicatesScreen"


def test_the_command_line_ways_in(env, monkeypatch):
    from bdnex.ui import duplicates_cmd, review_cmd

    seen = {}
    monkeypatch.setattr(review_cmd, "_batch", lambda args, settings, out: seen.update(batch=args.batch, duplicates=args.duplicates) or 0)
    assert review_cmd.run(["--duplicates"]) == 0 and seen == {"batch": 50, "duplicates": True}  # the screen, with the usual batch size
    seen.clear()
    assert duplicates_cmd.run(["--review"]) == 0 and seen == {"batch": 50, "duplicates": True}  # the same, from `bdnex duplicates`


def pick_group(screen, series):
    screen.show_group(next(i for i, g in enumerate(screen.groups) if g["common"]["series"] == series))


async def wait_for(pilot, condition, tries=60):
    for _ in range(tries):
        if condition():
            return True
        await pilot.pause(0.1)
    return condition()


def test_the_covers_of_the_group_are_drawn_side_by_side_each_under_its_name_and_answer(groups):
    db, root, paths = groups
    seen = {}

    async def script(app, pilot, lib):
        screen = await open_screen(app, pilot)
        pick_group(screen, "Dolorès")
        await settle(app, pilot)
        assert await wait_for(pilot, lambda: len(screen.cover_cache) >= 2)
        await settle(app, pilot)
        seen["before"] = screen.query_one("#dcovers").render().plain
        await pilot.press("k")
        await pilot.pause()
        seen["after"] = screen.query_one("#dcovers").render().plain
        seen["cached"] = len(screen.cover_cache)

    drive(db, root, script)
    assert "Dolores T01 bis.cbz" in seen["before"] and "Dolores T01.cbz" in seen["before"] and "no answer yet" in seen["before"]
    assert "Keep" in seen["after"] and seen["cached"] >= 2  # what is decided shows next to the picture (the pictures are not drawn again)


def test_compare_opens_every_file_side_by_side_with_one_control_for_the_pages(groups):
    db, root, paths = groups
    seen = {}

    async def script(app, pilot, lib):
        screen = await open_screen(app, pilot)
        pick_group(screen, "Dolorès")
        await settle(app, pilot)
        await pilot.press("p")
        await pilot.pause()
        compare = app.screen
        seen["screen"] = type(compare).__name__
        assert await wait_for(pilot, lambda: all(compare.totals))
        await settle(app, pilot)
        seen["totals"] = list(compare.totals)
        await pilot.press("end")
        await pilot.pause()
        await settle(app, pilot)
        assert await wait_for(pilot, lambda: compare.page == 7)
        seen["page"] = compare.page
        seen["panes"] = [compare.query_one(f"#cmp{i}").render().plain.strip()[:30] for i in range(2)]
        seen["foot"] = str(compare.query_one("#cmpfoot").render())
        await pilot.press("escape")
        await settle(app, pilot)
        seen["back"] = type(app.screen).__name__

    drive(db, root, script)
    assert seen["screen"] == "CompareScreen" and sorted(seen["totals"]) == [5, 8]
    assert seen["page"] == 7 and any(pane.startswith("end:") for pane in seen["panes"])  # the file with fewer pages says it ended while the other goes on
    assert "page 8 of 8" in seen["foot"] and seen["back"] == "DuplicatesScreen"


def test_c_shows_the_covers_of_every_file_and_z_reads_the_one_chosen_full_size(groups):
    """The review screen's `c` and `z`, for a group: every file's first page side by side under its name and answer, then the full-size reader."""
    db, root, paths = groups
    seen = {}

    async def script(app, pilot, lib):
        screen = await open_screen(app, pilot)
        pick_group(screen, "Dolorès")
        await settle(app, pilot)
        await pilot.press("k")  # the first file is kept
        await pilot.press("c")
        await pilot.pause()
        covers = app.screen
        seen["screen"] = type(covers).__name__
        await settle(app, pilot)
        assert await wait_for(pilot, lambda: "reading" not in covers.query_one("#covpic0").render().plain)
        seen["names"] = [covers.query_one(f"#covname{i}").render().plain for i in range(2)]
        seen["waiting"] = [("reading" in covers.query_one(f"#covpic{i}").render().plain) for i in range(2)]
        await pilot.press("right")
        seen["picked"] = covers.at
        await pilot.press("z")
        await pilot.pause()
        seen["zoom"] = type(app.screen).__name__
        seen["zoom_file"] = app.screen.files[0]
        await pilot.press("escape")
        await settle(app, pilot)
        seen["after_zoom"] = type(app.screen).__name__
        await pilot.press("escape")
        await settle(app, pilot)
        seen["back"] = type(app.screen).__name__

    drive(db, root, script)
    assert seen["screen"] == "CoversScreen" and seen["picked"] == 1
    assert "Dolores T01 bis.cbz" in seen["names"][0] and seen["names"][0].endswith("Keep")  # (the name and the answer of each file, the first one answered)
    assert "Dolores T01.cbz" in seen["names"][1] and seen["names"][1].endswith("no answer yet")
    assert seen["waiting"] == [False, False]  # both pictures were drawn (blocks of colour: no letters to read)
    assert seen["zoom"] == "PageScreen" and seen["zoom_file"].endswith("Dolores T01.cbz")  # the second file, chosen with →
    assert seen["after_zoom"] == "CoversScreen" and seen["back"] == "DuplicatesScreen"


def test_z_on_the_screen_itself_reads_the_file_under_the_cursor_full_size(groups):
    db, root, paths = groups
    seen = {}

    async def script(app, pilot, lib):
        screen = await open_screen(app, pilot)
        pick_group(screen, "Dolorès")
        await settle(app, pilot)
        await pilot.press("z")
        await pilot.pause()
        seen["screen"] = type(app.screen).__name__

    drive(db, root, script)
    assert seen["screen"] == "PageScreen"


def test_the_screen_says_which_file_is_chosen_what_is_suggested_and_what_is_answered(groups):
    db, root, paths = groups
    seen = {}

    async def script(app, pilot, lib):
        screen = await open_screen(app, pilot)
        pick_group(screen, "Dolorès")
        await settle(app, pilot)
        seen["before"] = screen.query_one("#dnote").render().plain
        seen["labels"] = (screen.query_one("#dgroupslabel").render().plain, screen.query_one("#dfileslabel").render().plain)
        await pilot.press("S")
        await pilot.pause()
        seen["after"] = screen.query_one("#dnote").render().plain

    drive(db, root, script)
    assert "suggested: keep" in seen["before"] and "S takes the suggestion" in seen["before"] and "nothing answered yet" in seen["before"]
    assert "the file under the cursor" in seen["before"] and seen["labels"][0] == "Groups" and "choose a file" in seen["labels"][1]
    assert "your answers:" in seen["after"] and "KEEP" in seen["after"] and "SPARE VERSION" in seen["after"] and "Ready: Enter resolves" in seen["after"]


def test_f_narrows_the_groups_to_one_reason_and_d_lists_a_decided_group_again(groups):
    db, root, paths = groups
    seen = {}

    async def script(app, pilot, lib):
        screen = await open_screen(app, pilot)
        await pilot.press("f")
        await settle(app, pilot)
        seen["why"] = screen.why
        seen["identical"] = [g["why"] for g in screen.groups]
        for _ in range(len(dupes.WHY)):
            await pilot.press("f")
        await settle(app, pilot)
        seen["cycled"] = (screen.why, len(screen.groups))
        pick_group(screen, "Dolorès")
        await settle(app, pilot)
        await pilot.press("n", "a")  # not a duplicate, then show the decided ones
        await settle(app, pilot)
        pick_group(screen, "Dolorès")
        await settle(app, pilot)
        seen["decided"] = (screen.group()["resolved"] or {}).get("how")
        await pilot.press("d")
        await settle(app, pilot)
        seen["again"] = [(g["common"]["series"], g["resolved"]) for g in screen.groups if g["common"]["series"] == "Dolorès"]

    drive(db, root, script)
    assert seen["why"] == "identical content" and set(seen["identical"]) == {"identical content"}
    assert seen["cycled"] == ("", 3)  # every reason again
    assert seen["decided"] == "not a duplicate" and seen["again"] == [("Dolorès", None)]


def test_g_opens_the_files_book_in_komga_paired_by_name_and_size(groups, monkeypatch):
    from bdnex import komga
    from bdnex.ui import review_tui

    db, root, paths = groups
    seen = {"opened": []}

    class FakeClient:
        def __init__(self, config, session=None):
            pass

        def books(self):
            size = os.path.getsize(paths["Dolores T01.cbz"])
            return [{"id": "book-42", "url": "/komga/Dolores/Dolores T01.cbz", "sizeBytes": size}]

    monkeypatch.setattr(komga, "Client", FakeClient)
    monkeypatch.setattr(review_tui, "open_in_browser", lambda url: seen["opened"].append(url) or True)
    review_duplicates._komga.update(key=None, at=0.0, books=[])

    async def script(app, pilot, lib):
        screen = await open_screen(app, pilot)
        pick_group(screen, "Dolorès")
        await settle(app, pilot)
        await pilot.press("down", "g")  # (the second file, Dolores T01.cbz): Komga is not set up yet
        await settle(app, pilot)
        seen["unset"] = list(seen["opened"])
        app.settings.komga.url, app.settings.komga.api_key = "http://komga.test", "key"
        await pilot.press("g")
        await settle(app, pilot)

    drive(db, root, script)
    assert seen["unset"] == [] and seen["opened"] == ["http://komga.test/book/book-42"]


def test_the_duplicates_are_easy_to_find_a_chip_with_the_count_and_two_entries_in_the_actions_panel(groups):
    from bdnex.ui import review_actions
    from bdnex.ui.review_panels import DuplicatesChip

    db, root, paths = groups
    seen = {}

    async def script(app, pilot, lib):
        assert await wait_for(pilot, lambda: "Duplicates 3" in app.query_one(DuplicatesChip).render().plain)
        seen["chip"] = app.query_one(DuplicatesChip).render().plain.strip()
        await pilot.click("#dupschip")
        await settle(app, pilot)
        seen["click"] = type(app.screen).__name__
        await pilot.press("escape")
        await settle(app, pilot)
        await pilot.press("A")
        await pilot.pause()
        seen["panel"] = type(app.screen).__name__
        await pilot.press("escape")
        await pilot.pause()
        app.actions_chosen("duplicates")
        await settle(app, pilot)
        seen["chosen"] = type(app.screen).__name__
        await pilot.press("escape")
        await settle(app, pilot)
        app.actions_chosen("duplicates_covers")
        await pilot.pause()
        seen["task"] = type(app.screen).__name__

    drive(db, root, script)
    assert seen["chip"] == "⧉ Duplicates 3" and seen["click"] == "DuplicatesScreen" and seen["panel"] == "ActionsScreen"
    assert seen["chosen"] == "DuplicatesScreen" and seen["task"] == "TaskScreen"  # "Compare the first pages" is a task like the others
    groups_of_entries = {entry[0] for _, entries in review_actions.ENTRIES for entry in entries}
    assert {"duplicates", "duplicates_covers"} <= groups_of_entries and "duplicates_covers" in review_actions.TASKS


def test_the_note_says_what_the_file_under_the_cursor_is_a_version_of_and_its_versions(groups, make_cbz):
    from bdnex.library import twins

    db, root, paths = groups
    with Library(db, root=root) as lib:
        third = str(root / "Series" / "Dolores" / "Dolores T01 ter.cbz")
        shutil.copy(make_cbz("ter.cbz", pages=6), third)
        lib.add_file(third, paths["dolores_album"])
        lib.set_file_fields(third, spare=1)  # the album now holds a main file and a spare one: a group
        twins.keep_as_version(lib, paths["Dolores T01.cbz"], "version", "Couleurs")  # and an edition of its own, linked to the album
    seen = {}

    async def script(app, pilot, lib):
        screen = await open_screen(app, pilot)
        await settle(app, pilot)
        screen.show_group(next(i for i, g in enumerate(screen.groups) if any(f["name"] == "Dolores T01 ter.cbz" for f in g["files"])))
        await settle(app, pilot)
        seen["note"] = screen.query_one("#dnote").render().plain

    drive(db, root, script)
    assert "A version of this album" in seen["note"] and "Dolores T01.cbz" in seen["note"]  # the version it has, and its file: the way to it


def test_r_reads_the_file_under_the_cursor(groups):
    """It used to hand the reader a list of one tuple where it wants the tuple: `r` ended in an error."""
    db, root, paths = groups
    seen = {}

    async def script(app, pilot, lib):
        screen = await open_screen(app, pilot)
        pick_group(screen, "Dolorès")
        await settle(app, pilot)
        await pilot.press("r")
        await pilot.pause()
        reader = app.screen
        seen["screen"] = type(reader).__name__
        await settle(app, pilot)
        await pilot.pause()
        seen["files"] = reader.files
        await pilot.press("escape")
        await settle(app, pilot)
        seen["back"] = type(app.screen).__name__

    drive(db, root, script)
    assert seen["screen"] == "PageScreen" and seen["files"][0].endswith("Dolores T01 bis.cbz") and seen["back"] == "DuplicatesScreen"


def test_opened_on_the_duplicates_nothing_else_starts_until_it_closes(groups):
    """`bdnex review --duplicates` / `bdnex duplicates --review`: the folder tree, the plan of the moves and the first batch would share the interpreter
    with this screen and make every key wait (seconds on a library of 17,000 files); they start when it is closed."""
    import asyncio

    from bdnex.config import load_config
    from bdnex.ui import review_tui

    from test_review_tui import FakeSource

    db, root, paths = groups
    seen = {}

    async def go():
        with Library(db, root=root) as lib:
            app = review_tui.ReviewApp(lib, load_config().settings, FakeSource(), 50, (), False, True, tree=True, resume=None)  # (everything: the table has rows)
            app.open_duplicates = True
            async with app.run_test(size=(180, 50)) as pilot:
                await settle(app, pilot)
                seen["during"] = (type(app.screen).__name__, app.defer_start, app.background_started, len(app.rows), app.fetcher)
                await pilot.press("escape")
                await settle(app, pilot)
                await settle(app, pilot)
                seen["after"] = (type(app.screen).__name__, app.defer_start, app.background_started, len(app.rows))

    asyncio.run(go())
    assert seen["during"] == ("DuplicatesScreen", True, False, 0, None)  # the screen alone
    assert seen["after"][0] != "DuplicatesScreen" and seen["after"][1] is False and seen["after"][2] is True and seen["after"][3] > 0
