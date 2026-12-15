"""The Paths page: templates and rules, with a preview of where every file would go before anything is saved."""

import pytest

pytest.importorskip("fastapi")

from api.page import demo, show  # noqa: E402,F401
from browser import browse  # noqa: E402,F401

SERIES = "document.querySelector('#view input[aria-label=\"Series albums\"]')"


def test_a_variable_goes_into_the_box_you_were_typing_in_and_the_preview_says_where_the_files_would_go(show):
    page = show("#/paths")
    page.wait(SERIES)
    page.run(f"{SERIES}.focus(); {SERIES}.value = 'Zed/$series - T$volume:02'; {SERIES}.dispatchEvent(new Event('input', {{ bubbles: true }}));")
    page.run("[...document.querySelectorAll('#view button')].find(b => b.textContent === '$year').dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));"
             "[...document.querySelectorAll('#view button')].find(b => b.textContent === '$year').click();")
    page.wait(f"{SERIES}.value.includes('$year')")
    page.wait("document.querySelector('#view').textContent.includes('Zed/')", 20)  # the preview asks the server, nothing is saved
    assert page.run("return document.querySelector('#view').textContent.includes('Where the files would go');")
    assert page.errors == []


def test_a_rule_is_added_with_the_terms_of_ls_and_its_own_template(show):
    page = show("#/paths")
    page.wait(SERIES)
    assert page.run("return document.querySelector('#view').textContent.includes('No rule: every album uses the series or the one-shot template.');")
    page.run("[...document.querySelectorAll('#view button')].find(b => b.textContent === 'Add a rule').click();")
    page.wait("!document.querySelector('#view').textContent.includes('No rule: every album uses')")
    assert page.run("return document.querySelectorAll('#view input').length;") >= 4  # (the two templates, and the terms and the template of the rule)
