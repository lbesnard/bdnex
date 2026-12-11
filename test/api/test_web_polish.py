"""The page's spinners, the folder colours that stay current, and the structure of the Tasks page (the page itself is checked in a browser)."""
from pathlib import Path

STATIC = Path(__file__).resolve().parents[2] / "bdnex" / "api" / "static"


def read(name):
    return (STATIC / name).read_text()


def test_a_slow_request_or_an_async_button_shows_a_spinner():
    app, page, css = read("app.js"), read("index.html"), read("app.css")
    assert 'id="activity"' in page and "function activity(" in app and "activity(1, id," in app and "activity(-1, id)" in app
    assert "function spinWhile(" in app and 'k === "onclick" && tag === "button"' in app  # every async click gets one, not only the ones we remembered
    assert "button.spinning::before" in css and "@keyframes spin" in css


def test_the_folder_tree_keeps_what_was_read_again_so_a_redraw_does_not_bring_the_old_colours_back():
    lib = read("library.js")
    assert "let [tree, found]" in lib and "tree = await api(\"/api/browse/tree\")" in lib
    assert "drawTree(root);" not in lib  # a redraw takes the current tree, never one captured when the page opened


def test_the_tasks_page_is_which_files_then_which_task_and_never_asks_to_ask():
    app = read("app.js")
    for step in ("1 · Which files?", "2 · Which task?", "Earlier runs", "Running now"):
        assert step in app
    assert '"Output"' not in app  # the output has a page of its own (see the next test)
    assert "ask me my questions" not in app and "interactive: true" in app
    assert '"fileid:" + [...pick.ids].join(",")' in app
    for field in ("series", "author", "title", "publisher", "genre", "year", "filename", "path", "format"):  # the search says where to look: nobody has to know these
        assert f'["{field}", ' in app
    assert "const toQuery" in app and "tagged:false" in app and "corrupted:true" in app  # a task on files takes the ticked ones (or the whole collection when nothing was searched)


def test_a_task_has_a_page_of_its_own_with_its_output_and_the_launcher_starts_nothing_there():
    app, css = read("app.js"), read("app.css")
    draw = app[app.index("tasks: { name"):app.index("files: { name")]
    assert "if (jobId) return taskPage(Number(jobId)" in draw  # `#/tasks?job=N`, the link every "see the output" opens, shows the task only
    page = app[app.index("function taskPage"):app.index("const VIEWS") if app.index("const VIEWS") > app.index("function taskPage") else None]
    assert "followJob(id, box)" in page and "+ New task" in page and "task-runs" in page and "details.job" not in page
    assert "startJob(command, options);" in draw and "logBox" not in draw  # Run goes to the page of the new task
    assert '"details", { class: "panel job" }' in draw  # a task's form is closed until it is chosen
    assert ".task-view" in css and "details.job[open]" in css


def test_a_tasks_output_has_a_copy_icon_and_shows_the_files_that_failed():
    app, css, wish = read("app.js"), read("app.css"), read("wishlist.js")
    follow = app[app.index("async function followJob"):app.index("// ---- navigation") if "// ---- navigation" in app else None]
    assert "copyLog" in follow and "log.textContent" in follow  # the copy icon is beside the job number, and copies the whole output
    assert "failed|lost|missing|damaged|problem" in follow and "log-problems" in follow and "scrollIntoView" in follow
    assert ".log .log-bad" in css and ".log-problems" in css
    assert "async function copyText" in app and "copyText" not in wish.split("const copyButton")[0]  # one copy helper, app.js's, for the wishlist and the log


def test_the_album_search_has_series_and_albums_boxes_and_a_status_strip():
    lib = read("library.js")
    assert "showSeries" in lib and "showAlbums" in lib and '"Link by volume"' in lib and "const working = text =>" in lib


def test_the_side_bar_has_a_github_icon_beside_the_version():
    page, css = read("index.html"), read("app.css")
    row = page[page.index('class="buildrow"'):page.index("</aside>")]
    assert 'id="build"' in row and 'class="ghicon"' in row and 'href="https://github.com/lbesnard/bdnex"' in row and "<svg" in row
    assert row.index('id="build"') < row.index('class="ghicon"')  # the icon follows the version
    assert "rel=\"noopener noreferrer\"" in row and ".ghicon" in css


def test_a_toolbar_that_does_not_fit_puts_the_rest_in_a_more_menu_and_the_library_and_the_review_use_it():
    """Read from the source; the behaviour was driven in headless Chromium at 380, 600 and 1300 px (a menu, a sub menu, one line, a click elsewhere closes it)."""
    lib, app, css = read("library.js"), read("app.js"), read("app.css")
    assert "function setRow(" in lib and "function layoutRow(" in lib and 'class: "actions more-menu"' in lib
    assert "setRow(bar, [panelButton," in lib and "i => i === panelButton || i.classList.contains(\"keep\"));" in lib  # the Library's toolbar: the folders button stays, the rest may go
    assert "setRow(row, [" in app and 'class: "row r-buttons"' in app  # and the Review card's buttons
    assert ".more-menu .menu .actions > .menu" in css  # Actions ▾ opens inside the More menu, as a sub menu


def test_the_toolbars_band_only_exists_while_it_sticks_so_it_never_covers_the_search_and_the_chips():
    lib, css = read("library.js"), read("app.css")
    assert ".lib-bar.stuck { box-shadow" in css and "box-shadow: 0 -46px 0 var(--bg); }\n.lib-bar.stuck" not in css
    import re
    plain = re.search(r"^\.lib-bar \{[^}]*\}", css, re.M).group(0)
    assert "box-shadow" not in plain  # a band painted above a toolbar of several lines hid the search and the chips on a small screen
    assert "IntersectionObserver" in lib and 'bar.classList.toggle("stuck"' in lib


def test_the_review_card_opens_the_librarys_dialogs_for_another_album_the_form_and_the_edition():
    app = read("app.js")
    assert "libraryDialogs({ state: hostState" in app and 'ask("linkDialog")' in app and 'ask("bulkDialog")' in app
    assert "editionRow(" in app  # the choice of the edition, as on the Library's card


def test_the_toolbar_is_marked_stuck_by_comparing_with_the_observers_own_edge_so_a_gradual_scroll_covers_the_rows_above_it():
    """The observer fires once, when the mark crosses the edge 48 px down; comparing with 0 said "not stuck" at that moment and never again, so scrolling
    slowly left the band off and the rows of the list showed above the toolbar (a jump of the scroll bar did not: that is how it got through)."""
    lib = read("library.js")
    assert "e.boundingClientRect.top < (e.rootBounds ? e.rootBounds.top : 48)" in lib
    assert "e.boundingClientRect.top < 0)" not in lib


def test_a_colour_filter_above_the_list_is_drawn_in_its_colour():
    lib, css = read("library.js"), read("app.css")
    assert 'colour: f.startsWith("Colour:") ? f.slice(7) : ""' in lib and '"chip" + (p.colour ? " lv-" + p.colour : "")' in lib and '"lv-dot lv-bg-" + p.colour' in lib
    for name in ("green", "cyan", "orange", "red"):
        assert f".lib-chips .chip.lv-{name}" in css


def test_the_choose_the_album_list_wraps_long_names_and_leaves_the_scrolling_to_the_window():
    """Read from the source (the dialog needs a library with files to link to be opened). The Library table's cells cut a name short; here they must not."""
    lib, css = read("library.js"), read("app.css")
    assert 'el("div", { class: "link-list" }, el("table"' in lib and 'class: "link-name"' in lib
    assert ".link-list .lib-table td { white-space: normal; max-width: none; overflow: visible; overflow-wrap: anywhere;" in css
    assert ".link-list { margin: 8px 0; }" in css  # no height of its own: a box that scrolls inside a window that scrolls is hard to use


def test_the_arrow_keys_press_the_arrows_of_a_files_card_and_leave_the_browsers_back_alone():
    """Read from the source (the card needs a library with files)."""
    lib = read("library.js")
    assert 'ArrowLeft: "previous file", ArrowRight: "next file"' in lib and 'document.addEventListener("keydown", onCardKey)' in lib
    assert "e.altKey || e.ctrlKey || e.metaKey" in lib and 'document.querySelector("dialog[open]")' in lib
