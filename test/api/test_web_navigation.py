"""The page's back and forward buttons and the Komga icon ship with it (the page itself is checked in a browser, see the check-web-page skill)."""
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from api.test_web_features import client, env  # noqa: E402,F401

STATIC = Path(__file__).resolve().parents[2] / "bdnex" / "api" / "static"


def test_the_page_has_back_and_forward_buttons_wired_in_the_script():
    page, script = (STATIC / "index.html").read_text(), (STATIC / "app.js").read_text()
    assert 'id="go-back"' in page and 'id="go-forward"' in page
    assert "history.back()" in script and "history.forward()" in script  # no inline handler: the CSP forbids it


def test_the_komga_button_uses_komgas_icon_and_its_license_travels_with_it():
    assert (STATIC / "komga-logo.png").read_bytes()[:4] == b"\x89PNG"
    assert "MIT License" in (STATIC / "komga-logo.LICENSE.txt").read_text()
    assert "/static/komga-logo.png" in (STATIC / "library.js").read_text()


def test_the_menu_on_the_left_can_be_slid_away_and_back_and_the_choice_is_kept():
    page, script, css = (STATIC / "index.html").read_text(), (STATIC / "app.js").read_text(), (STATIC / "app.css").read_text()
    assert 'id="side-toggle"' in page and 'id="shell"' in page
    assert "bdnex.sidehidden" in script  # remembered between visits
    assert ".shell.collapsed" in css


def test_the_page_gives_its_script_and_style_a_version_so_an_old_cached_copy_is_never_mixed_with_a_new_page(env):  # noqa: F811
    web = client(env[0])
    reply = web.get("/")
    assert reply.headers["cache-control"] == "no-cache"
    for name in ("app.css", "app.js", "library.js"):
        assert f'/static/{name}?v=' in reply.text
    assert web.get("/static/app.css").status_code == 200  # the address without a version still works


def test_the_menu_toggle_does_not_stop_the_script_when_an_old_page_has_no_button():
    script = (STATIC / "app.js").read_text()
    assert "if (!shell || !btn) return;" in script


def test_the_page_works_on_a_phone_with_panels_that_slide_over_and_windows_with_a_cross():
    page, script, css, lib = ((STATIC / n).read_text() for n in ("index.html", "app.js", "app.css", "library.js"))
    assert 'id="nav-toggle"' in page and "navToggle" in script  # the menu drops down from the top bar
    assert "lib-panel-btn" in lib and "panel-open" in css      # the folders and filters are a drawer
    assert "sheet-bar" in lib and "sheet-close" in lib         # a file opens as a sheet, with arrows and a cross
    assert "position: sticky; top: 0; float: right" in css     # a window's cross stays in view


def test_back_and_forward_follow_the_steps_inside_the_library():
    lib, app = (STATIC / "library.js").read_text(), (STATIC / "app.js").read_text()
    assert "history.pushState({ drawer, sheet }" in lib       # a folder, a filter, a file: a step
    assert "const restore = p =>" in lib and "libraryRestore(params)" in app  # Back puts it in place, no new draw
    assert "history.state.sheet" in lib and "history.back()" in lib  # the cross of a file's sheet is a Back


def test_a_tap_on_a_folder_chooses_only_it_and_a_long_press_or_ctrl_click_adds_more():
    lib = (STATIC / "library.js").read_text()
    assert "function folderButton" in lib and "state.folders.clear(); state.folders.add(n.path)" in lib
    assert "e.ctrlKey || e.metaKey || e.shiftKey" in lib and "setTimeout(() =>" in lib and "oncontextmenu" in lib
