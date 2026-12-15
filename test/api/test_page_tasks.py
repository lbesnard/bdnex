"""The Tasks page: which files, which task, and the page of a task with its output."""

import pytest

pytest.importorskip("fastapi")

from api.page import demo, show  # noqa: E402,F401
from browser import browse  # noqa: E402,F401

CARD = "(name => [...document.querySelectorAll('#view details.job')].find(d => d.querySelector('summary').textContent.startsWith(name)))"


def test_the_page_goes_which_files_then_which_task_and_never_asks_to_ask(show):
    page = show("#/tasks")
    page.wait("document.querySelector('#view').textContent.includes('2 · Which task?')")
    text = page.run("return document.querySelector('#view').textContent;")
    assert text.index("1 · Which files?") < text.index("2 · Which task?") < text.index("Earlier runs")
    assert "ask me my questions" not in text
    # a task's form is closed until it is chosen
    assert page.run(f"return {CARD}('Find duplicates').open;") is False
    page.click("#view details.job summary", 0)
    page.wait("document.querySelector('#view details.job[open]')")


def test_a_search_says_where_to_look_ticks_files_and_names_what_it_searched(show):
    page = show("#/tasks")
    page.wait("document.querySelector('.task-search')")
    fields = page.run("return [...document.querySelectorAll('.task-search select option')].map(o => o.value);")
    assert {"series", "author", "title", "publisher", "genre", "year", "filename", "path", "format"} <= set(fields)
    page.run("const q = document.querySelector('.task-search input[type=search]'); q.value = 'nains'; document.querySelector('.task-search').requestSubmit();")
    page.wait("document.querySelector('#view .task-step').textContent.includes('Searched for')")
    assert page.run("return document.querySelectorAll('#view .task-step input[type=checkbox]').length;") > 1


def test_running_a_task_opens_its_own_page_with_the_output_and_a_way_back_to_the_others(show):
    page = show("#/tasks")
    page.wait("document.querySelector('#view details.job')")
    summary = f"{CARD}('Find duplicates').querySelector('summary')"
    page.run(f"{summary}.click();")
    page.wait(f"{CARD}('Find duplicates').open")
    page.run(f"[...{CARD}('Find duplicates').querySelectorAll('button')].find(b => /^Run|Find/.test(b.textContent.trim())).click();")
    page.wait("location.hash.startsWith('#/tasks?job=')")
    page.wait("document.querySelector('#view .log') && document.querySelector('#view .log').textContent.length > 0")
    assert not page.run("return !!document.querySelector('#view details.job');")  # nothing to start on a task's own page
    assert page.run("return document.querySelector('#view').textContent.includes('+ New task');")
    assert page.run("return !!document.querySelector('#view [aria-label=\"copy the output\"], #view .copy-log, #view button[title*=\"opy\"]');")
    page.click("#view a[href='#/tasks']")
    page.wait("document.querySelector('#view').textContent.includes('Earlier runs')")
    assert page.errors == []
