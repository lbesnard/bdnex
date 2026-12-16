"""The menu at the top right (the database, settings, paths), the backup and restore buttons, and the version line, clicked through in a browser."""

import pytest

pytest.importorskip("fastapi")

from api.page import bare, demo, listed, show  # noqa: E402,F401
from browser import browse  # noqa: E402,F401

MENU = "document.querySelector('#admin-menu')"


def open_menu(page):
    page.click("#admin-top")
    page.wait(f"{MENU}.open && document.querySelector('#admin-items .admin-sub')")


def open_database(page):
    page.click("#admin-items .admin-sub summary")
    page.wait("document.querySelector('#admin-items .admin-sub[open]') && document.querySelector('#admin-items .admin-copy').textContent !== '…'")


def test_the_menu_holds_the_database_settings_and_paths_and_the_side_bar_no_longer_lists_the_two_pages(show):
    page = show("#/library")
    open_menu(page)
    labels = page.run("return [...document.querySelectorAll('#admin-items > *')].map(e => e.textContent.trim());")
    assert any("Database" in x for x in labels) and any("Settings" in x for x in labels) and any("Paths" in x for x in labels)
    assert not any("Log out" in x for x in labels)  # (no login on this server)
    side = page.run("return [...document.querySelectorAll('#nav a')].map(a => a.textContent.trim());")
    assert not any("Settings" in x or "Paths" in x for x in side)
    page.click("#admin-items a[href='#/paths']")
    page.wait("location.hash === '#/paths' && !document.querySelector('#admin-menu').open")  # (still a page of its own, and the menu closes)
    assert page.errors == []


def test_a_backup_shows_a_wheel_then_a_tick_and_the_restore_button_waits_for_a_copy_and_asks_first(show):
    page = show("#/library")
    open_menu(page)
    open_database(page)
    restore = "document.querySelector('#admin-items .admin-restore')"
    assert page.run(f"return [{restore}.disabled, document.querySelector('#admin-items .admin-restore-pick').textContent];") == [True, "No copy yet"]
    page.click("#admin-items .admin-backup")
    page.wait("document.querySelector('#admin-items .admin-backup .spin') && document.querySelector('#admin-items .admin-backup').disabled")  # not twice at once
    assert page.run("return document.querySelector('#admin-top').classList.contains('busy');")  # the gear says it with the menu closed
    page.wait("document.querySelector('#admin-items .admin-backup .tick')", 60)
    page.wait(f"!{restore}.disabled", 20)
    assert not page.run("return document.querySelector('#admin-items .admin-backup').disabled;") and page.run("return document.querySelector('#admin-top').classList.contains('done');")
    page.click("#admin-items .admin-restore")
    page.wait("document.querySelector('dialog.ask[open]')")  # it asks first
    page.click("dialog.ask[open] button:not(.primary)")  # Cancel
    page.wait("!document.querySelector('dialog.ask[open]')")
    assert page.run(f"return !{restore}.disabled;")
    assert page.errors == []


def test_the_version_is_in_the_side_bar_and_the_update_note_stays_hidden_until_there_is_one(show):
    page = show("#/library")
    page.wait("document.querySelector('#build').textContent.length > 3")
    order = "const side = document.querySelector('.buildrow').parentNode; return [...side.querySelectorAll('#build, #update, .source')].map(e => e.id || e.className);"
    assert page.run(order) == ["build", "update", "source"]  # the version, the note under it, then the source link
    assert page.run("return document.querySelector('#update').hidden;")


def test_an_empty_library_offers_the_first_run_steps_and_each_can_be_skipped(bare, show):
    page = show("#/overview")
    page.wait("document.querySelector('#view .panel.setup button.primary')")
    page.click("#view .panel.setup button.primary")  # the Overview's card opens the steps again
    dialog = "document.querySelector('dialog.firstrun[open]')"
    page.wait(dialog)
    step = f"return {dialog}.querySelector('h3').textContent;"
    assert page.run(step) == "1 · Your comics folder"
    page.wait(f"{dialog}.querySelector('.folder-state')")
    page.click("dialog.firstrun .ask-actions button.primary" if page.run(f"return {dialog}.querySelector('.ask-actions .primary').textContent === 'Continue';") else "dialog.firstrun .ask-actions button")
    page.wait(f"{dialog}.querySelector('h3').textContent === '2 · The album list'")  # (the list is missing)
    buttons = lambda: page.run(f"return [...{dialog}.querySelectorAll('.ask-actions button')].map(b => b.textContent);")  # noqa: E731
    assert buttons() == ["Skip", "Download the album list"]
    page.click("dialog.firstrun .ask-actions button")
    page.wait(f"{dialog}.querySelector('h3').textContent === '3 · Link your comics'")
    page.click("dialog.firstrun .ask-actions button")
    page.wait(f"{dialog}.querySelector('h3').textContent === '4 · Read the album pages'")
    assert buttons()[0] == "Not now"  # (the last step can wait: it reaches the site and takes hours)
    page.click("dialog.firstrun .ask-actions button")
    page.wait(f"{dialog}.querySelector('.ask-actions a[href=\"#/library\"]')")
    page.click("dialog.firstrun .ask-actions button")  # Close
    page.wait("!document.querySelector('dialog.firstrun')")
    assert page.run("return localStorage.getItem('bdnex.firstrun.skipped');") == "1"  # closed: it is not asked again by itself
    assert page.errors == []


def test_the_page_never_has_two_overview_requests_on_their_way(show):
    page = show("#/library")
    page.wait("document.querySelector('#nav a')")
    page.run("window.__asked = 0; const real = window.fetch; window.fetch = (...a) => { if (String(a[0]).includes('/api/overview')) window.__asked++; "
             "return new Promise(r => setTimeout(() => r(real(...a)), 700)); };")
    page.run("for (let i = 0; i < 6; i++) refreshBadge();")  # (a busy library answers slowly: another request now would only queue behind it)
    page.run("await new Promise(r => setTimeout(r, 1500));")
    assert page.run("return window.__asked;") == 1
    page.run("refreshBadge();")  # and once the last one is back, the next is asked
    page.run("await new Promise(r => setTimeout(r, 1200));")
    assert page.run("return window.__asked;") == 2


def test_a_window_says_what_it_is_working_on_in_a_solid_bar_clear_of_the_close_button(listed, show):
    page = show("#/library")
    page.wait("document.querySelectorAll('.lib-table tbody tr').length")
    page.click(".lib-table tbody tr", 0)
    page.wait("document.querySelector('.lib-detail .lib-card')")
    page.run("[...document.querySelectorAll('.lib-detail button')].find(b => /different album|its album/.test(b.textContent)).click();")
    page.wait("document.querySelector('#dialog .link-form') && !document.querySelector('#dialog .thinking')")
    page.run("const real = window.fetch; window.fetch = (...a) => new Promise(r => setTimeout(() => r(real(...a)), 2000));")
    page.click("#dialog details.link-sec:nth-of-type(2) summary")
    page.wait("document.querySelector('#dialog details.link-sec[open] input[type=search]')")
    page.run("document.querySelector('#dialog details.link-sec[open] input[type=search]').value = 'nains';")
    page.click("#dialog details.link-sec[open] form.row button")
    page.wait("document.querySelector('#dialog .work')")
    style = page.run("const s = getComputedStyle(document.querySelector('#dialog .work')); return [s.backgroundColor, s.paddingRight, getComputedStyle(document.querySelector('#dialog .work .spin')).width];")
    assert style[1] == "64px" and style[2] == "20px"  # (room for the cross on the right)
    assert style[0] != "rgba(0, 0, 0, 0)"
    close = page.run("const c = document.querySelector('#dialog .d-close').getBoundingClientRect(), w = document.querySelector('#dialog .work').getBoundingClientRect(); return [c.left, w.right, w.top <= c.top + c.height];")
    assert close[0] >= close[1] - 64  # the cross sits inside the bar's padding, not over the text
