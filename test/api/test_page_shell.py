"""What is on every page: the menu, back and forward, day and night, the phone layout and the login."""

import pytest

pytest.importorskip("fastapi")

from api.page import demo, show  # noqa: E402,F401
from bdnex.api.app import create_app  # noqa: E402
from browser import browse  # noqa: E402,F401

HASH = "location.hash"
SHOWN = "(e => !!e && getComputedStyle(e).display !== 'none' && e.getBoundingClientRect().width > 0)"


def test_the_back_and_forward_buttons_go_through_the_pages_seen(show):
    page = show("#/overview")
    page.click("#nav a[href='#/series']")
    page.wait(f"{HASH} === '#/series'")
    page.click("#go-back")
    page.wait(f"{HASH} === '#/overview'")
    page.click("#go-forward")
    page.wait(f"{HASH} === '#/series'")
    assert page.errors == []


def test_the_menu_on_the_left_slides_away_and_stays_away_after_a_reload(show):
    page = show("#/overview")
    page.click("#side-toggle")
    page.wait("document.getElementById('shell').classList.contains('collapsed')")
    page.open(page.url + "/?again#/overview")
    page.wait("document.readyState === 'complete' && document.getElementById('shell').classList.contains('collapsed')")
    page.click("#side-toggle")
    page.wait("!document.getElementById('shell').classList.contains('collapsed')")
    assert page.errors == []


def test_the_day_night_button_goes_system_day_night_and_the_choice_is_kept(show):
    page = show("#/overview")
    theme = "document.documentElement.getAttribute('data-theme')"
    background = "getComputedStyle(document.body).backgroundColor"
    assert page.run(f"return {theme};") is None
    page.click("#theme-toggle")
    assert page.run(f"return {theme};") == "light"
    day = page.run(f"return {background};")
    page.click("#theme-toggle")
    assert page.run(f"return {theme};") == "dark" and page.run(f"return {background};") != day
    page.open(page.url + "/?again#/overview")
    page.wait(f"document.readyState === 'complete' && {theme} === 'dark'")
    page.click("#theme-toggle")
    assert page.run(f"return {theme};") is None


def test_on_a_phone_the_menu_drops_from_the_top_and_the_folders_and_a_file_open_over_the_list(show):
    page = show("#/library", phone=True)
    assert not page.run(f"return {SHOWN}(document.querySelector('#nav a'));")
    page.click("#nav-toggle")
    page.wait(f"{SHOWN}(document.querySelector('#nav a[href=\"#/series\"]'))")
    page.click("#nav-toggle")
    page.wait("document.querySelector('.lib-table tbody tr')")
    page.click(".lib-panel-btn")
    page.wait("document.querySelector('.panel-open')")
    page.open(page.url + "/?again#/library")
    page.wait("document.querySelector('.lib-table tbody tr')")
    page.click(".lib-table tbody tr td:nth-child(3)")
    page.wait(f"{SHOWN}(document.querySelector('.lib-detail .sheet-close'))")
    page.click(".lib-detail .sheet-close")
    page.wait("!document.querySelector('.lib-detail .sheet-bar')")
    assert page.errors == []


def test_on_a_phone_undo_and_redo_are_in_the_menu_and_not_in_the_top_bar(show):
    page = show("#/overview", phone=True)
    undo, redo = "document.querySelector('#undo-menu')", "document.querySelector('#redo-menu')"
    page.wait(f"{undo} && !{undo}.hidden")
    for button in ("#undo-top", "#redo-top", "#undo-menu", "#redo-menu"):
        assert not page.run(f"return {SHOWN}(document.querySelector('{button}'));"), button
    assert page.run(f"return [{undo}.disabled, {redo}.disabled];") == [True, True]
    logo, box = page.run("return ['.brand img', '#global-search'].map(s => { const r = document.querySelector(s).getBoundingClientRect(); return [r.left, r.right]; });")
    assert logo[1] <= box[0]  # the wider search box does not cover the logo
    page.run("api('/api/albums/1/edit', { method: 'POST', body: { preview: false, fields: { title: 'Autre titre' } } }).then(refreshBadge);")
    page.wait(f"!{undo}.disabled")
    page.click("#nav-toggle")
    page.wait(f"{SHOWN}({undo}) && {SHOWN}({redo})")
    page.click("#undo-menu")
    page.wait(f"{undo}.disabled && !{redo}.disabled && {redo}.title.startsWith('Redo: ')")
    assert page.run(f"return {SHOWN}({redo});")  # the menu stays open: several steps in a row
    page.click("#redo-menu")
    page.wait(f"!{undo}.disabled && {redo}.disabled")
    assert page.errors == []


def test_on_a_big_screen_undo_and_redo_stay_in_the_top_bar(show):
    page = show("#/overview")
    page.wait(f"{SHOWN}(document.querySelector('#undo-top')) && {SHOWN}(document.querySelector('#redo-top'))")
    assert not page.run(f"return {SHOWN}(document.querySelector('#undo-menu'));")


def test_a_read_only_page_has_no_undo_in_the_phone_menu(show):
    page = show("#/overview", phone=True, allow_changes=False)
    page.wait("app.overview")
    page.click("#nav-toggle")
    page.wait(f"{SHOWN}(document.querySelector('.nav-extra'))")
    assert not page.run(f"return {SHOWN}(document.querySelector('#undo-menu'));")


def login_page(browse, demo, path="/"):
    page = browse(create_app(demo, username="me", password="right", allow_changes=True))
    page.open(page.url + path)
    page.wait("document.readyState === 'complete' && document.getElementById('form')")
    return page


def test_the_login_shows_the_password_on_request_says_why_it_failed_and_opens_the_page_with_a_log_out(browse, demo):
    page = login_page(browse, demo)
    page.run("document.getElementById('user').value = 'me'; document.getElementById('pass').value = 'wrong';")
    kind = "document.getElementById('pass').type"
    page.click("#show-pass")
    assert page.run(f"return {kind};") == "text"
    page.click("#show-pass")
    assert page.run(f"return {kind};") == "password"
    assert page.run("return document.getElementById('remember').getBoundingClientRect().width;") < 40  # not as wide as the inputs
    page.click("#form button[type=submit]")
    page.wait("document.getElementById('msg').textContent")
    assert page.run("return document.querySelector('#form button[type=submit]').textContent;") == "Log in"
    page.run("document.getElementById('pass').value = 'right';")
    page.click("#form button[type=submit]")
    page.wait("document.querySelector('#nav a')")
    page.click("#admin-top")
    page.click("#admin-items .danger-item")  # Log out
    page.wait("document.getElementById('form')")


def test_the_login_button_says_it_is_logging_in_while_a_slow_server_answers(browse, demo):
    page = login_page(browse, demo)
    page.run("window.fetch = () => new Promise(() => {}); document.getElementById('user').value = 'me';"
             " document.getElementById('pass').value = 'right';")
    page.click("#form button[type=submit]")
    button = "document.querySelector('#form button[type=submit]')"
    assert page.run(f"return [{button}.textContent, {button}.disabled, {button}.classList.contains('spinning')];") == ["Logging in…", True, True]


def test_without_a_password_there_is_no_log_out_in_the_menu(show):
    page = show("#/overview")
    page.click("#admin-top")
    page.wait("document.querySelector('#admin-items').textContent.length > 0")
    assert "Log out" not in page.run("return document.querySelector('#admin-items').textContent;")


def test_a_slow_request_shows_a_pill_that_lists_what_is_waited_for(show):
    page = show("#/overview")
    page.wait("document.getElementById('activity').hidden")
    page.run("window.realFetch = window.fetch; window.fetch = () => new Promise(() => {}); api('/api/albumlist/search', { params: { q: 'x' } });")
    page.wait("!document.getElementById('activity').hidden")
    page.click("#activity-pill")
    page.wait("document.querySelector('#activity-list').textContent.includes('Searching the album list')")


def test_a_button_spins_while_its_work_goes_on_and_shows_a_tick_when_it_worked(show):
    page = show("#/overview")
    page.run("""const b = el("button", { id: "probe", type: "button", onclick: () => new Promise(done => { window.finish = done; }) }, "Go");
                document.body.prepend(b);""")
    page.click("#probe")
    page.wait("document.getElementById('probe').classList.contains('spinning')")
    page.run("window.finish(true);")
    page.wait("document.getElementById('probe').classList.contains('done')")
    page.run("document.getElementById('probe').classList.remove('done');")
    page.click("#probe")
    page.run("window.finish(false);")  # it did not work: no tick
    page.wait("!document.getElementById('probe').classList.contains('spinning')")
    assert not page.run("return document.getElementById('probe').classList.contains('done');")


def test_the_side_bar_links_to_github_beside_the_version(show):
    page = show("#/overview")
    page.wait("document.getElementById('build').textContent")
    assert page.run("return [...document.querySelectorAll('.buildrow > *')].map(e => e.id || e.className);") == ["build", "ghicon"]
    assert page.run("const a = document.querySelector('.ghicon'); return [a.href, a.rel, !!a.querySelector('svg')];") == [
        "https://github.com/lbesnard/bdnex", "noopener noreferrer", True]
