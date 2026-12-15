"""The page's spinners, the folder colours that stay current, and the structure of the Tasks page (the page itself is checked in a browser)."""
from pathlib import Path

STATIC = Path(__file__).resolve().parents[2] / "bdnex" / "api" / "static"


def read(name):
    return (STATIC / name).read_text()


def test_the_choose_the_album_list_wraps_long_names_and_leaves_the_scrolling_to_the_window():
    """Read from the source (the dialog needs a library with files to link to be opened). The Library table's cells cut a name short; here they must not."""
    lib, css = read("library.js"), read("app.css")
    assert 'el("div", { class: "link-list" }, el("table"' in lib and 'class: "link-name"' in lib
    assert ".link-list .lib-table td { white-space: normal; max-width: none; overflow: visible; overflow-wrap: anywhere;" in css
    assert ".link-list { margin: 8px 0; }" in css  # no height of its own: a box that scrolls inside a window that scrolls is hard to use
