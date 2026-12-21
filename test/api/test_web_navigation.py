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
    start = lib.index("async function followJob")
    assert "waitForJob(id" in lib[start:start + 400] and "shell.isConnected" in lib[start:start + 400]  # the shared wait, which stops when you leave the page


def test_the_first_route_waits_for_the_second_script_so_a_slow_link_does_not_say_drawlibrary_is_not_defined():
    app = (STATIC / "app.js").read_text()
    assert 'document.readyState !== "complete"' in app and 'window.addEventListener("load", done' in app


def test_the_album_form_has_clear_and_restore_buttons_under_its_fields():
    app = (STATIC / "app.js").read_text()
    assert 'class: "tool"' in app and "restore: [...restored]" in app and "if (restored.has(f.key)) continue;" in app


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


def test_the_page_asks_its_questions_itself_and_never_with_the_browsers_confirm_box():
    """A native confirm() looks foreign, can be silenced by the browser, and cannot say what its button does: `askYes` is the one way to ask."""
    import re

    for script in sorted(STATIC.glob("*.js")):
        code = re.sub(r"//[^\n]*", "", script.read_text())  # (comments may name it)
        assert not re.search(r"(?<![\w.])confirm\(", code), f"{script.name} asks with the browser's confirm(): use `await askYes(text, button)`"
    assert "function askYes(" in (STATIC / "app.js").read_text()
