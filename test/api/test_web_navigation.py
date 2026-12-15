"""The page's back and forward buttons and the Komga icon ship with it (the page itself is checked in a browser, see the check-web-page skill)."""
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from api.test_web_features import client, env  # noqa: E402,F401

STATIC = Path(__file__).resolve().parents[2] / "bdnex" / "api" / "static"


def test_the_komga_button_uses_komgas_icon_and_its_license_travels_with_it():
    assert (STATIC / "komga-logo.png").read_bytes()[:4] == b"\x89PNG"
    assert "MIT License" in (STATIC / "komga-logo.LICENSE.txt").read_text()
    assert "/static/komga-logo.png" in (STATIC / "library.js").read_text()


def test_the_page_gives_its_script_and_style_a_version_so_an_old_cached_copy_is_never_mixed_with_a_new_page(env):  # noqa: F811
    web = client(env[0])
    reply = web.get("/")
    assert reply.headers["cache-control"] == "no-cache"
    for name in ("app.css", "app.js", "library.js", "dupes.js", "editions.js", "paths.js", "theme.js"):
        assert f'/static/{name}?v=' in reply.text
    assert web.get("/static/app.css").status_code == 200  # the address without a version still works


def test_the_menu_toggle_does_not_stop_the_script_when_an_old_page_has_no_button():
    script = (STATIC / "app.js").read_text()
    assert "if (!shell || !btn) return;" in script


def test_the_page_refreshes_the_file_when_the_task_that_reads_the_new_album_pages_ends():
    lib = (STATIC / "library.js").read_text()
    assert "async function followJob" in lib and "if (done.job) followJob(done.job);" in lib
    assert 'job.status === "running"' in lib and "shell.isConnected" in lib  # stops when you leave the page


def test_the_album_choice_shows_the_file_name_fills_the_search_with_it_and_draws_each_result_as_a_card():
    lib, css = (STATIC / "library.js").read_text(), (STATIC / "app.css").read_text()
    assert "file-names" in lib and "], guess)" in lib and 'value: initial || ""' in lib
    assert 'class: "hit-act"' in lib and ".hit.is-series" in css and ".hit-act" in css


def test_the_album_choice_is_folded_sections_one_open_at_a_time_and_the_card_can_edit_the_album():
    lib, css = (STATIC / "library.js").read_text(), (STATIC / "app.css").read_text()
    assert 'el("details", { class: "link-sec" }' in lib and "if (o !== d && o.open) o.open = false" in lib and "sections[0].open = true" in lib
    assert "details.link-sec[open]" in css
    assert "bulkDialog([item.file_id])" in lib and '"Edit…"' in lib and "only_these:" in lib  # the card has one Edit… (the form for many files, for one file)


def test_the_album_list_search_sends_its_tick_boxes_as_words_because_the_api_helper_drops_a_false():
    lib, app = (STATIC / "library.js").read_text(), (STATIC / "app.js").read_text()
    assert "v !== false" in app  # which is why the boxes are sent as text
    assert "albums: String(showAlbums.checked)" in lib and "series: String(showSeries.checked)" in lib


def test_a_windows_save_and_preview_buttons_stay_at_the_bottom_while_the_form_scrolls():
    lib, app, css = (STATIC / "library.js").read_text(), (STATIC / "app.js").read_text(), (STATIC / "app.css").read_text()
    assert ".d-actions { position: sticky; bottom: 0" in css
    assert lib.count("row d-actions") >= 3 and app.count("row d-actions") >= 2  # bulk edit, link plan, an action; album edit, albums edit


def test_the_first_route_waits_for_the_second_script_so_a_slow_link_does_not_say_drawlibrary_is_not_defined():
    app = (STATIC / "app.js").read_text()
    assert 'document.readyState !== "complete"' in app and 'window.addEventListener("load", done' in app


def test_a_letter_group_of_the_folder_tree_can_be_chosen_not_only_opened():
    lib = (STATIC / "library.js").read_text()
    assert "selectionOf = n => n.group ? n.path + GROUP_SEP + n.group : n.path" in lib and "state.folders.has(selectionOf(n))" in lib
    assert "if (n.group) { toggleGroup(); return; }" not in lib  # the name chooses; the triangle opens




def test_the_page_follows_a_queued_change_and_shows_queued_tasks():
    lib, app = (STATIC / "library.js").read_text(), (STATIC / "app.js").read_text()
    assert "async function followOperation" in lib and "if (done.queued)" in lib and "if (got.queued)" in lib
    assert 'body: { command, queue: true, ...options }' in app and "queued: waits for the running task" in app


def test_the_forms_have_a_kind_choice_above_the_series_name_which_goes_grey_for_a_one_shot():
    app, lib = (STATIC / "app.js").read_text(), (STATIC / "library.js").read_text()
    assert 'One-shot (no series)' in app and "seriesBox.disabled = one" in app and "kind: asked()" in app
    assert "box.disabled = one" in lib and 'if (f.key === "series" && kindBox.value === "oneshot") continue;' in lib
    assert "A series needs a name: type it, or choose the kind One-shot." in lib


def test_the_paths_page_edits_templates_and_rules_with_a_preview_and_the_album_form_has_the_category():
    page, js, app = (STATIC / "index.html").read_text(), (STATIC / "paths.js").read_text(), (STATIC / "app.js").read_text()
    assert "/static/paths.js" in page and 'VIEWS.paths = { name: "Paths"' in js and "/api/paths/preview" in js and "/api/paths" in js
    assert 'field("category", "Category"' in app and 'field("collection", "Collection")' in app


def test_the_forms_colour_the_fields_that_decide_where_a_file_goes_and_say_so_at_the_top():
    app, lib, css = (STATIC / "app.js").read_text(), (STATIC / "library.js").read_text(), (STATIC / "app.css").read_text()
    assert "const pathNote = n =>" in app and "inPaths.has(key)" in app and "PATH_HINT" in lib and "form.path_fields" in lib
    assert ".f.in-paths" in css and ".bulk-row.in-paths" in css and "--pathfield" in css


def test_the_library_toolbar_stays_in_view_while_a_long_list_scrolls_on_a_big_screen_and_a_phone():
    lib, css = (STATIC / "library.js").read_text(), (STATIC / "app.css").read_text()
    assert "setRow(bar, [panelButton," in lib and 'el("div", { class: "lib-main" }, scoped ? windowBox() : null, searchForm, chips, checkNote, status, barMark, bar, detail, table, more)' in lib
    assert ".lib-bar { position: sticky; top: 46px" in css and ".lib-bar { top: 50px; gap: 6px" in css
    assert ".lib-bar.stuck { box-shadow: 0 -46px 0 var(--bg)" in css and ".lib-bar.stuck { box-shadow: 0 -60px 0 var(--bg)" in css  # (the band above it is only there while it sticks)


def test_the_library_form_has_a_version_of_the_album_row_like_the_review_screens():
    lib = (STATIC / "library.js").read_text()
    assert 'el("label", {}, "Version of the album"), versions.node' in lib and "version_labels" in lib and "mark: mark.checked, version" in lib


def test_the_album_choice_window_shows_a_spinning_wheel_where_the_answer_will_come():
    lib = (STATIC / "library.js").read_text()
    assert 'thinking("Looking for the likely albums…")' in lib and 'thinking("Reading the page…")' in lib
    assert 'list.replaceChildren(thinking(path.includes("comicvine")' in lib




def test_the_album_form_has_clear_and_restore_buttons_under_its_fields():
    app = (STATIC / "app.js").read_text()
    assert 'class: "tool"' in app and "restore: [...restored]" in app and "if (restored.has(f.key)) continue;" in app


def test_the_working_strip_of_a_window_is_a_solid_bar_clear_of_the_close_button():
    css = (STATIC / "app.css").read_text()
    assert ".work { background: var(--accent)" in css and "padding: 12px 64px 12px 16px" in css and ".work .spin { width: 20px" in css


def test_the_file_says_table_shows_the_size_of_the_file():
    app = (STATIC / "app.js").read_text()
    assert '["Size", size(f.size), null, true]' in app


def test_the_page_has_undo_and_redo_buttons_always_in_the_top_right_bar():
    page, app, css = (STATIC / "index.html").read_text(), (STATIC / "app.js").read_text(), (STATIC / "app.css").read_text()
    assert 'id="undo-top"' in page and 'id="redo-top"' in page and 'id="toast"' in page
    assert "function drawUndo(o)" in app and '"/api/undo" : "/api/redo"' in app and "o.undo && o.undo.id" in app  # redrawn when a step appears
    assert ".topright { position: fixed; top: 10px; right: 14px; z-index: 21" in css  # above the phone's top bar (z 20), under the drawer (22)
    assert ".nav-extras" in css and "Theme: " in app  # on a phone the theme switch and Log out are in the menu


def test_a_files_card_has_a_button_to_make_it_another_version_of_its_album():
    lib = (STATIC / "library.js").read_text()
    assert "async function versionDialog" in lib and "onclick: () => versionDialog(item)" in lib and '"Another version…"' in lib
    assert 'body: { file_ids: [item.file_id], values: {}, version }' in lib  # the form for many files' own call: one place that makes versions


def test_the_duplicates_view_is_in_the_menu_and_draws_a_card_per_group_that_is_only_resolved_when_every_file_has_an_answer():
    app, dup, page, css = ((STATIC / n).read_text() for n in ("app.js", "dupes.js", "index.html", "app.css"))
    assert "/static/dupes.js" in page and 'dupes: { name: "Duplicates"' in app and "drawDupes()" in app
    assert '"/api/dupes/resolve"' in dup and '"/api/dupes/dismiss"' in dup and '"/api/dupes/reopen"' in dup and '"/api/dupes/identical"' in dup
    assert "komgaButton(file.file_id)" in dup and "readerDialog(" in dup and "Use the suggestion" in dup and "Show the resolved ones" in dup
    assert "resolve.disabled = !!why" in dup and "at least one file has to stay" in dup  # Resolve waits for the answers
    assert "innerHTML" not in dup and ".dup-files" in css and "--n" in css  # never innerHTML; a column per file


def test_the_library_dialogs_are_a_factory_that_the_library_and_the_duplicates_page_both_use():
    lib, dup = (STATIC / "library.js").read_text(), (STATIC / "dupes.js").read_text()
    assert "function libraryDialogs(host)" in lib and "return { bulkDialog, versionDialog, linkDialog };" in lib
    assert "libraryDialogs({ state, status, reloadAll, drawTable, drawBar, followOperation, followJob })" in lib  # the Library passes its own
    assert lib.index("function libraryDialogs(host)") < lib.index("async function drawLibrary")  # (not inside it any more)
    assert "libraryDialogs({" in dup and 'openDialog(item, file, "linkDialog")' in dup and 'openDialog(item, file, "bulkDialog")' in dup
    assert "/api/dupes/group" in dup and "No longer a duplicate" in dup and "replaceWith(fresh)" in dup  # only the card the dialog was opened for changes


def test_the_duplicates_page_has_a_compare_reader_that_turns_the_page_of_every_file_of_a_group_at_once():
    dup, css = (STATIC / "dupes.js").read_text(), (STATIC / "app.css").read_text()
    assert "function compareFilesDialog(files, title)" in dup and "COMPARE_MAX = 4" in dup and "files.length > 1 ? el(\"button\", { type: \"button\", class: \"dup-compare\"" in dup
    assert "/api/files/${file.file_id}/page/${n}?width=" in dup and "end: this file has no page here" in dup  # the reader's own route; a shorter file says so
    assert "#dialog.compare" in css and ".cmp-grid" in css and "--n" in css


def test_the_lists_that_say_show_more_fill_themselves_as_the_end_comes_near():
    app, lib, dup = ((STATIC / n).read_text() for n in ("app.js", "library.js", "dupes.js"))
    assert "function autoLoad(box)" in app and "IntersectionObserver" in app and "box.querySelector(\"button:not([disabled])\")" in app  # the button stays as the fallback
    assert "autoLoad(more);" in lib and "autoLoad(more);" in dup and "autoLoad(more);" in app  # the Library, the Duplicates page and the Review page
    assert "if (append && appending) return;" in lib  # one page at a time: two at once would add the same rows twice
    assert "REVIEW_CHUNK = 20" in app  # the Review page used to draw every waiting match at once (1,500 cards: a page a million pixels tall)


def test_the_library_tree_marks_the_folders_to_check_with_a_filter_a_reason_and_a_way_to_fix_them():
    lib, app, css = ((STATIC / n).read_text() for n in ("library.js", "app.js", "app.css"))
    assert "n.check ? el(\"span\", { class: \"chk\"" in lib and "chk sub" in lib and "Only the folders to check" in lib  # the mark, the count on a parent, the filter
    assert "/api/browse/folder-fine" in lib and "Edit the files of this folder…" in lib and "It is fine as it is" in lib and "bulkDialog([...state.ticked])" in lib
    assert "watchChecks(root)" in lib and "root.checking" in lib  # the destinations are worked out in the background: the page asks again
    assert "to_check != null" in app and "#/library?check=1" in app and ".chk" in css


def test_the_name_of_a_version_is_chosen_the_same_way_everywhere_and_a_new_one_can_be_remembered():
    lib, dup, css = ((STATIC / n).read_text() for n in ("library.js", "dupes.js", "app.css"))
    assert "function versionControl({" in lib and "/api/version-labels/forget" in lib and "/api/version-labels" in lib and "Remember this name for next time" in lib
    assert "The title will read:" in lib and 'placeholder: "the name, e.g. Autres couleurs"' in lib
    assert lib.count("versionControl({") >= 3  # the form for files, "another version", and the Duplicates page uses it too
    assert "versionControl({ labels: state.labels, remembered: state.remembered" in dup and "await versionOf[f.file_id].keep()" in dup
    assert "datalist" not in dup and ".ver-control" in css


def test_pressing_keep_on_a_second_file_of_the_same_album_lets_go_of_the_first():
    dup = (STATIC / "dupes.js").read_text()
    assert "pressing Keep on another file of the same album lets go of the first" in dup
    assert 'other.album_id === file.album_id && choice[other.file_id] && choice[other.file_id].action === "keep"' in dup and "delete choice[other.file_id]; show(other, null)" in dup


def test_a_second_press_on_an_answer_takes_it_back():
    dup = (STATIC / "dupes.js").read_text()
    assert "function toggle(file, action)" in dup and "onclick: () => toggle(file, action)" in dup  # a click on a button
    assert "pick(f, f.file_id === item.suggest.file_id" in dup  # ...but 'Use the suggestion' sets the answers, it never toggles them off


def test_the_duplicates_card_shows_the_album_s_makers_and_whether_each_file_s_tags_agree_with_it():
    dup, css = (STATIC / "dupes.js").read_text(), (STATIC / "app.css").read_text()
    assert "function tagsDisagree(file)" in dup and "its own tags say:" in dup and "its own tags agree with the album" in dup
    assert 'common.authors, common.publisher, common.year' in dup and "Linked to different albums" in dup  # who made it; files linked to different albums say their own
    assert ".dup-says.bad" in css and ".dup-meta" in css


def test_the_files_card_has_a_same_album_section_with_open_buttons_and_the_link_plan_shows_its_warning():
    lib, css = (STATIC / "library.js").read_text(), (STATIC / "app.css").read_text()
    assert "const sameAlbumPanel = info =>" in lib and "Same album: ${info.files.length} files" in lib and "onclick: () => openFound(f)" in lib  # every file of the album, a click away
    assert "This album is a ${info.version_of.relation} of" in lib and "A ${v.relation} of this album:" in lib  # the version links, both ways
    assert "x.row.target.warn ? \" warn\" : \"\"" in lib and ".sa-row" in css  # the plan's warning


def test_no_two_scripts_of_the_page_define_a_function_with_the_same_name():
    """The page's scripts share one global scope: the later definition silently replaces the earlier one (the Duplicates compare once hid the Review page's)."""
    import re
    from collections import Counter

    names = Counter()
    where = {}
    for script in sorted(STATIC.glob("*.js")):
        for name in re.findall(r"^(?:async )?function\s+([A-Za-z_$][\w$]*)", script.read_text(), re.M):
            names[name] += 1
            where.setdefault(name, []).append(script.name)
    assert {name: where[name] for name, count in names.items() if count > 1} == {}


def test_every_reader_shows_a_wheel_over_a_page_that_is_loading_and_has_a_cursor_to_move_to_a_page():
    app, dup, css = ((STATIC / n).read_text() for n in ("app.js", "dupes.js", "app.css"))
    assert "function pageInto(frame, img, path, then)" in app and "function pageRange(go)" in app  # the two shared pieces
    assert ".pic-frame.loading::after" in css and ".reader-range" in css  # the wheel (over the dimmed page), the cursor
    reader = app[app.index("function readerDialog(file)"):app.index("function compareDialog(item)")]
    assert 'frame.classList.add("loading")' in reader and "ranger.set(page, total)" in reader and "asked.catch(() => cache.delete(key))" in reader  # the main reader (a failed page can be asked again)
    review = app[app.index("function compareDialog(item)"):]
    assert "pageInto(frame, mine," in review and "ranger.range" in review  # the Review page's compare (and a slow older page cannot replace a newer one)
    assert 'c.stage.classList.add("loading")' in dup and "ranger.set(page, most)" in dup  # the Duplicates compare: a wheel per pane


def test_the_page_never_has_two_overview_requests_on_their_way():
    """It asks every 4 s: on a busy library one answer can take longer, and the next request would only queue behind it, then the next..."""
    script = (STATIC / "app.js").read_text()
    body = script[script.index("async function refreshBadge()"):script.index("function drawNav()")]
    assert "if (badgeBusy) return;" in body and "badgeBusy = true" in body and "finally { badgeBusy = false; }" in body


def test_the_page_asks_its_questions_itself_and_never_with_the_browsers_confirm_box():
    """A native confirm() looks foreign, can be silenced by the browser, and cannot say what its button does: `askYes` is the one way to ask."""
    import re

    for script in sorted(STATIC.glob("*.js")):
        code = re.sub(r"//[^\n]*", "", script.read_text())  # (comments may name it)
        assert not re.search(r"(?<![\w.])confirm\(", code), f"{script.name} asks with the browser's confirm(): use `await askYes(text, button)`"
    assert "function askYes(" in (STATIC / "app.js").read_text()


def test_an_albums_popup_has_an_address_of_its_own_and_back_closes_it():
    """Opening the popup adds one history entry `#/albums/<id>` (no `hashchange`: the list behind is not drawn again), closing it takes the entry away,
    Back closes it, and a pasted address opens it over the list. The real clicks are checked in a browser; this keeps the pieces from being taken apart."""
    script = (STATIC / "app.js").read_text()
    assert "albumAddress(id, dialog);" in script and 'history.pushState(null, "", mine)' in script and "history.back();" in script
    assert "if (skipRoute) { skipRoute = false; return; }" in script  # (our own history.back() is not a navigation to draw)
    assert "if (albumOpen !== null && album !== albumOpen)" in script and "await albumDialog(Number(album))" in script
    assert 'history.replaceState(null, "", "#/library")' in script  # (a pasted address leaves the Library behind: the albums list is the Library)


def test_the_name_fields_of_the_forms_suggest_the_people_of_the_library():
    """The credits of the album's form and the writer, artist… of the Library's form are a picker: the people already known are chosen from a list, a new
    name is just typed. The clicks are checked in a browser; this keeps the pieces together (names stay `;`-separated, a name has a comma)."""
    app, lib, css = (STATIC / "app.js").read_text(), (STATIC / "library.js").read_text(), (STATIC / "app.css").read_text()
    assert "function personPicker(input)" in app and '"/api/people", { params: { q: typed, limit: 8 } }' in app and 'input.value.lastIndexOf(";")' in app
    assert ", r, personPicker(n)));" in app  # (the credit rows of the album's form)
    assert 'person ? personPicker(input) : f.key === "category" ? categoryPicker(input) : input' in lib and '"writer", "artist", "inker", "colorist", "letterer", "coverartist"' in lib
    assert ".combo-list" in css


def test_the_forms_ask_about_a_comma_name_and_the_people_page_splits():
    """A name such as `Moebius, Giraud` is asked about before a form saves it (both forms), and the People page has the split. The clicks are checked in a browser."""
    app, lib = (STATIC / "app.js").read_text(), (STATIC / "library.js").read_text()
    assert "async function settleJoined(boxes)" in app and "/api/people/joined?" in app and "function askChoice(" in app
    assert "settleJoined([...roleRows.querySelectorAll" in app and 'await settleJoined(["writer", "artist", "inker", "colorist", "letterer", "coverartist"]' in lib
    assert "function splitDialog(person, redraw)" in app and '"/api/people/split"' in app and "splitDialog(p, again)" in app
