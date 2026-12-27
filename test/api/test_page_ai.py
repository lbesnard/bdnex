"""The AI page: the settings that are saved and used by every run, apart from what is chosen for one check."""

import pytest

pytest.importorskip("fastapi")

from api.page import demo, show  # noqa: E402,F401
from browser import browse  # noqa: E402,F401

TEXT = "document.querySelector('#view').textContent"
BOX = "((key) => [...document.querySelectorAll('.ai-settings .opt')].find(o => [...o.querySelectorAll('code, small')].some(c => c.textContent.includes(key))).querySelector('input, select'))"
RUN = "document.querySelector('.ai-run')"


@pytest.fixture
def ai_page(show, demo, monkeypatch):  # noqa: F811
    def open_(**options):
        for name, value in options.items():
            setattr(demo.ai, name, value)
        page = show("#/ai")
        page.wait(RUN)
        return page

    for name in ("BDNEX_AI_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    return open_


def said(page):
    page.run("window.asked = []; window.alert = text => window.asked.push(text);")
    page.run(f"[...{RUN}.querySelectorAll('button')].find(b => b.textContent.trim() === 'Start').click();")
    return page.run("return window.asked;")


def test_an_ai_that_is_off_says_so_and_opens_its_settings(ai_page):
    page = ai_page()
    text = page.run(f"return {TEXT};")
    assert "The AI is off." in text and "not checked by themselves" in text and "never goes through your collection by itself" in text
    assert page.run("return document.querySelector('.ai-settings').open;") is True
    assert page.run(f"return [...{RUN}.querySelectorAll('button')].find(b => b.textContent.trim() === 'Start').disabled;") is True
    assert page.run(f"return getComputedStyle({BOX}('ai.api_key').parentElement.querySelector('.tick')).display;") == "none"  # there is no key to remove


def test_a_ready_ai_says_what_happens_to_new_files(ai_page, demo):  # noqa: F811
    demo.watch.enabled = True
    page = ai_page(provider="openai", api_key="sk-made-up", after_import=True)
    text = page.run(f"return {TEXT};")
    assert "The AI is ready: OpenAI, up to $2" in text and "New files: checked after each automatic import, when they need it (no album, red, orange). Each file once." in text
    assert page.run("return document.querySelector('.ai-settings').open;") is False and "sk-made-up" not in page.run("return document.body.innerHTML;")


def test_it_says_when_the_automatic_import_is_off(ai_page, demo):  # noqa: F811
    demo.watch.enabled = False
    assert "But the automatic import is off" in ai_page(provider="openai", api_key="sk-made-up", after_import=True).run(f"return {TEXT};")


def test_a_check_is_for_once_and_can_not_go_past_the_settings(ai_page):
    page = ai_page(provider="openai", api_key="sk-made-up")
    assert "for this run only" in page.run(f"return {RUN}.textContent;")
    kinds = page.run(f"return [...{RUN}.querySelectorAll('input[type=checkbox]')].map(b => [b.checked, b.disabled]);")
    assert kinds == [[True, False], [True, False], [True, False], [False, True], [False, False]]  # cyan is off in the settings; the last is "also the files already checked"


def test_settings_that_are_not_saved_stop_a_start(ai_page):
    page = ai_page(provider="openai", api_key="sk-made-up")
    page.run(f"{BOX}('ai.check_medium').click();")
    asked = said(page)
    assert len(asked) == 1 and "did not save" in asked[0]
    assert page.run("return document.querySelector('.ai-settings').open;") is True
    page.run(f"{BOX}('ai.check_medium').click(); {RUN}.querySelector('input[value=count]').click();")
    assert said(page) == []  # as saved again: it starts


def test_a_saved_switch_is_used_by_the_check(ai_page, demo):  # noqa: F811
    page = ai_page()
    page.run(f"{BOX}('ai.check_medium').click(); [...document.querySelectorAll('.ai-settings button')].find(b => b.textContent.trim() === 'Save the settings').click();")
    page.wait(f"{RUN} && {RUN}.querySelectorAll('input[type=checkbox]')[2].disabled")
    assert demo.ai.check_medium is False and page.run(f"return {RUN}.querySelectorAll('input[type=checkbox]')[2].checked;") is False
    assert "The settings are saved" in page.run("return document.querySelector('#toast').textContent;")


def test_every_option_of_the_ai_is_told_in_plain_words(ai_page):
    page = ai_page()
    assert page.run("return fetch('/api/settings', { headers: { 'X-Bdnex-Page': '1' } }).then(r => r.json()).then(d => d.sections.find(s => s.name === 'ai').options.map(o => o.key).filter(k => !AI_WORDS[k]));") == []
    assert page.run("return AI_GROUPS.flatMap(g => g.keys).length === Object.keys(AI_WORDS).length;") is True
