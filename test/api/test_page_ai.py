"""The AI page: the new files (a switch), the files that are there (counted, then one run), and the settings that hold for both."""

import pytest

pytest.importorskip("fastapi")

from api.page import demo, show  # noqa: E402,F401
from browser import browse  # noqa: E402,F401

TEXT = "document.querySelector('#view').textContent"
RUN, AUTO, SETTINGS = (f"document.querySelector('.{name}')" for name in ("ai-run", "ai-auto", "ai-settings"))
COUNTED = f"{RUN} && !/Counting/.test({RUN}.querySelector('.ai-total').textContent)"


def option(key):
    return f"{SETTINGS}.querySelector('[data-key=\"ai.{key}\"] input')"


def button(where, name):
    return f"[...{where}.querySelectorAll('button')].find(b => b.textContent.trim() === '{name}')"


@pytest.fixture
def ai_page(show, demo, monkeypatch):  # noqa: F811
    def open_(**options):
        for name, value in options.items():
            setattr(demo.ai, name, value)
        page = show("#/ai")
        page.wait(COUNTED)
        page.run("window.asked = []; window.started = []; window.alert = t => asked.push(t); askYes = async t => { asked.push(t); return true; }; startJob = (c, o) => started.push(o);")
        return page

    for name in ("BDNEX_AI_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    return open_


READY = {"provider": "openai", "api_key": "sk-made-up"}


def test_an_ai_that_is_off_shows_its_settings_first_and_starts_nothing(ai_page):
    page = ai_page()
    assert "The AI is off." in page.run(f"return {TEXT};") and page.run(f"return {SETTINGS}.open;") is True
    assert page.run(f"return !!({SETTINGS}.compareDocumentPosition({AUTO}) & Node.DOCUMENT_POSITION_FOLLOWING);") is True
    assert page.run(f"return [{AUTO}.querySelector('input').disabled, {button(RUN, 'Try it first')}.disabled, {button(RUN, 'Check and link')}.disabled];") == [True, True, True]
    assert page.run(f"return {SETTINGS}.querySelector('.ai-more').open;") is False  # only what is needed to begin
    assert page.run(f"return getComputedStyle({option('api_key')}.closest('.opt').querySelector('.tick')).display;") == "none"  # there is no key to remove


def test_a_ready_ai_folds_its_settings_and_never_shows_the_key(ai_page):
    page = ai_page(**READY)
    assert "The AI is ready: OpenAI, up to $2 a run." in page.run(f"return {TEXT};") and page.run(f"return {SETTINGS}.open;") is False
    assert "no album, red, orange" in page.run(f"return {AUTO}.textContent;") and "for 100 files" in page.run(f"return {AUTO}.textContent;")
    assert "sk-made-up" not in page.run("return document.body.innerHTML;")


def test_the_switch_of_the_new_files_is_saved_at_once(ai_page, demo):  # noqa: F811
    page = ai_page(**READY)
    page.run(f"{AUTO}.querySelector('input').click();")
    page.wait(f"{AUTO}.querySelector('input').checked && /New files are checked/.test(document.querySelector('#toast').textContent)")
    assert demo.ai.after_import is True and "up to $2 for each import" in page.run("return asked[0];")
    page.run(f"{AUTO}.querySelector('input').click();")
    page.wait("/not checked by themselves/.test(document.querySelector('#toast').textContent)")
    assert demo.ai.after_import is False


def test_the_switch_stays_off_when_the_question_is_answered_no(ai_page, demo):  # noqa: F811
    page = ai_page(**READY)
    page.run(f"askYes = async () => false; {AUTO}.querySelector('input').click();")
    assert demo.ai.after_import is False and page.run(f"return {AUTO}.querySelector('input').checked;") is False


@pytest.mark.parametrize("watching", [True, False])
def test_it_says_when_the_automatic_import_is_off(ai_page, demo, watching):  # noqa: F811
    demo.watch.enabled = watching
    assert ("The automatic import is off" in ai_page(**READY).run(f"return {AUTO}.textContent;")) is not watching


def test_the_files_are_counted_and_the_run_is_what_was_chosen(ai_page):
    page = ai_page(**READY)
    assert "1 file to check, about $0.01." in page.run(f"return {RUN}.querySelector('.ai-total').textContent;")
    assert page.run(f"return [...{RUN}.querySelectorAll('input[type=checkbox]')].map(b => [b.checked, b.disabled]);") == [
        [True, False], [True, False], [True, False], [False, True], [False, False]]  # cyan is off in the settings; the last is "also the files it already checked"
    page.run(f"{button(RUN, 'Try it first')}.click();")
    page.wait("started.length")
    page.run(f"{button(RUN, 'Check and link')}.click();")
    page.wait("started.length === 2")
    dry, real = page.run("return started;")
    same = {"query": [], "kinds": ["none", "red", "orange"], "again": False, "preview": False, "apply": False}
    assert dry == {**same, "dry_run": True} and real == {**same, "dry_run": False}
    page.run(f"{RUN}.querySelectorAll('input[type=checkbox]')[1].click();")  # not the red one, this time
    assert page.run(f"return [{RUN}.querySelector('.ai-total').textContent, {button(RUN, 'Check and link')}.disabled];") == ["No file to check here.", True]


def test_a_search_narrows_the_run(ai_page):
    page = ai_page(**READY)
    box = f"{RUN}.querySelector('input[type=text]')"
    assert page.run(f"return {box}.offsetParent === null;") is True
    page.run(f"{RUN}.querySelectorAll('input[type=radio]')[1].click();")
    assert page.run(f"return [{box}.offsetParent === null, {RUN}.querySelector('.ai-total').textContent, {button(RUN, 'Check and link')}.disabled];") == [False, "Type a search.", True]
    page.run(f"{box}.value = 'path:nothing-like-it'; {box}.dispatchEvent(new Event('input'));")
    page.wait(f"{RUN}.querySelector('.ai-total').textContent === 'No file to check here.'")


def test_a_run_that_costs_more_than_the_limit_says_that_it_stops(ai_page, monkeypatch):
    from bdnex.ui import review_ai

    monkeypatch.setattr(review_ai, "count", lambda *a: {"none": {"files": 3000, "answered": 1000, "cost": 4.0}, "red": {"files": 0, "answered": 0, "cost": 0.0}})
    page = ai_page(**READY)
    said = page.run(f"return {RUN}.querySelector('.ai-total').textContent;")
    assert said == "3,000 files to check, about $4.00. One run stops at $2 (about 1,000 files): press again to go on with the rest. 1,000 files answered when you tried: not paid for again."
    page.run(f"{button(RUN, 'Link the answers')}.click();")
    page.wait("started.length")
    assert page.run("return [started[0].apply, started[0].dry_run];") == [True, False]


def test_settings_that_are_not_saved_stop_a_run(ai_page):
    page = ai_page(**READY)
    page.run(f"{option('check_medium')}.click(); {button(RUN, 'Check and link')}.click();")
    page.wait("asked.length")
    assert "did not save" in page.run("return asked[0];") and page.run(f"return [started.length, {SETTINGS}.open];") == [0, True]


def test_a_saved_setting_is_followed_by_both_cards(ai_page, demo):  # noqa: F811
    page = ai_page(**READY)
    page.run(f"{option('check_medium')}.click(); {button(SETTINGS, 'Save the settings')}.click();")
    page.wait(f"{RUN} && {RUN}.querySelectorAll('input[type=checkbox]')[2].disabled")
    assert demo.ai.check_medium is False and "no album, red (" in page.run(f"return {AUTO}.textContent;")


def test_change_leads_to_the_box_of_the_settings(ai_page):
    page = ai_page(**READY)
    page.run(f"[...{AUTO}.querySelectorAll('a')].find(a => a.textContent === 'change').click();")
    assert page.run(f"return [{SETTINGS}.open, {SETTINGS}.querySelector('.ai-more').open];") == [True, True]


def test_every_option_of_the_ai_is_told_in_plain_words_and_has_a_place(ai_page, demo):  # noqa: F811
    page = ai_page()
    names = {f"ai.{name}" for name in type(demo.ai).model_fields}
    assert set(page.run("return Object.keys(AI_WORDS);")) == names
    assert sorted(page.run("return AI_FIRST.concat(AI_GROUPS.flatMap(g => g.keys));")) == sorted(names)


@pytest.mark.parametrize("answer, album", [("Not this one", None), ("Link it", "245127")])
def test_the_suggestion_of_the_ai_is_answered_on_the_card(show, demo, answer, album):  # noqa: F811
    import shutil

    from bdnex.importer import ai
    from bdnex.library import Library

    with Library.for_settings(demo) as lib:
        path = lib.query(["series:nains"], files=True)[0]["path"]
        file_id = lib.get_file(path)["id"]
        lib.remove_attr("file", file_id, "checked")
        lib.set_file_album(path, None)
        lib.set_attr("file", file_id, ai.SUGGESTS, "95 24 https://www.bedetheque.com/BD-Nains-Tome-1-Redwin-de-la-Forge-245127.html")
    kept = demo.cover_path / "ai" / "245127.jpg"  # (the cover is on the disk: nothing is asked of the site)
    kept.parent.mkdir(parents=True)
    shutil.copy(next(p for p in demo.cover_path.rglob("*") if p.is_file()), kept)
    page = show(f"#/library?file={file_id}")
    page.wait("document.querySelector('.ai-suggestion img')")
    assert "The AI suggests Nains - T01 - Redwin de la Forge" in page.run("return document.querySelector('.ai-suggestion').textContent;")
    page.run(button("document.querySelector('.ai-suggestion')", answer) + ".click();")
    page.wait("!document.querySelector('.ai-suggestion')")
    with Library.for_settings(demo, readonly=True) as lib:
        now, marks = lib.file_by_id(file_id)["album_id"], lib.attrs_of("file", file_id)
        assert (lib.get_album(now)["source_id"] if now else None) == album and ai.SUGGESTS not in marks and ("checked" in marks) is bool(album)
