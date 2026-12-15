"""The page's spinners, the folder colours that stay current, and the structure of the Tasks page (the page itself is checked in a browser)."""
from pathlib import Path

STATIC = Path(__file__).resolve().parents[2] / "bdnex" / "api" / "static"


def read(name):
    return (STATIC / name).read_text()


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


def test_the_review_card_opens_the_librarys_dialogs_for_another_album_the_form_and_the_edition():
    app = read("app.js")
    assert "libraryDialogs({ state: hostState" in app and 'ask("linkDialog")' in app and 'ask("bulkDialog")' in app
    assert "editionRow(" in app  # the choice of the edition, as on the Library's card


def test_the_choose_the_album_list_wraps_long_names_and_leaves_the_scrolling_to_the_window():
    """Read from the source (the dialog needs a library with files to link to be opened). The Library table's cells cut a name short; here they must not."""
    lib, css = read("library.js"), read("app.css")
    assert 'el("div", { class: "link-list" }, el("table"' in lib and 'class: "link-name"' in lib
    assert ".link-list .lib-table td { white-space: normal; max-width: none; overflow: visible; overflow-wrap: anywhere;" in css
    assert ".link-list { margin: 8px 0; }" in css  # no height of its own: a box that scrolls inside a window that scrolls is hard to use
