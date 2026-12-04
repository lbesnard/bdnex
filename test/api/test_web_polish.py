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


def test_the_tasks_page_is_which_files_then_which_task_then_the_output_and_never_asks_to_ask():
    app = read("app.js")
    for step in ("1 · Which files?", "2 · Which task?", '"Output"', "Earlier runs"):
        assert step in app
    assert "ask me my questions" not in app and "interactive: true" in app
    assert '"fileid:" + [...pick.ids].join(",")' in app
    for field in ("series", "author", "title", "publisher", "genre", "year", "filename", "path", "format"):  # the search says where to look: nobody has to know these
        assert f'["{field}", ' in app
    assert "const toQuery" in app and "tagged:false" in app and "corrupted:true" in app  # a task on files takes the ticked ones (or the whole collection when nothing was searched)


def test_the_album_search_has_series_and_albums_boxes_and_a_status_strip():
    lib = read("library.js")
    assert "showSeries" in lib and "showAlbums" in lib and '"Link by volume"' in lib and "const working = text =>" in lib


def test_the_side_bar_has_a_github_icon_beside_the_version():
    page, css = read("index.html"), read("app.css")
    row = page[page.index('class="buildrow"'):page.index("</aside>")]
    assert 'id="build"' in row and 'class="ghicon"' in row and 'href="https://github.com/lbesnard/bdnex"' in row and "<svg" in row
    assert row.index('id="build"') < row.index('class="ghicon"')  # the icon follows the version
    assert "rel=\"noopener noreferrer\"" in row and ".ghicon" in css
