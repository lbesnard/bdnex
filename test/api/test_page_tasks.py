"""The Tasks page: which files, which task, and the page of a task with its output."""

import time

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


def test_earlier_runs_are_read_as_the_end_of_the_list_comes_into_view_until_every_run_is_there(demo, show):
    from bdnex.library.task_history import TaskHistory

    history = TaskHistory(str(demo.library_path) + ".tasks.sqlite")
    now = time.time()
    for n in range(1, 131):  # (more than a page: the page used to stop at the first fifty)
        history.save({"id": n, "command": "check", "label": f"Check the library {n}", "argv": ["check"], "status": "done",
                      "started": now - 1000 + n, "finished": now - 999 + n, "exit_code": 0, "lines": [f"line {n}"]})
    page = show("#/tasks")
    page.wait("document.querySelectorAll('#view .task-run').length >= 50")
    assert page.run("return document.querySelectorAll('#view .task-run').length;") < 130
    for _ in range(8):  # (each page read puts the end of the list further down: a reader scrolls again)
        page.run("const more = document.querySelector('.older-runs'); if (more) more.scrollIntoView();")
        page.wait("true" if _ else "document.querySelectorAll('#view .task-run').length > 50", 10)
        time.sleep(0.6)
        if page.run("return !document.querySelector('.older-runs');"):
            break
    assert page.run("return document.querySelectorAll('#view .task-run').length;") == 130
    ids = page.run("return [...document.querySelectorAll('#view .task-run b')].map(b => b.textContent);")
    assert len(set(ids)) == 130 and ids[0] == "#130" and ids[-1] == "#1"  # newest first, each once


def test_a_tasks_output_has_a_copy_icon_and_lists_the_files_that_failed_with_a_click_to_each(demo, show):
    from bdnex.library.task_history import TaskHistory

    now = time.time()
    lines = ["Reading 3 files", "● failed Nains - T02.cbz", "  • the archive is damaged", "", "● done Nains - T01.cbz", "Finished"] + [f"filler {n}" for n in range(80)] \
        + ["● damaged Tuniques - T05.cbz", "  • page 3 cannot be read", ""]
    TaskHistory(str(demo.library_path) + ".tasks.sqlite").save({"id": 7, "command": "check", "label": "Check the library", "argv": ["check"], "status": "failed",
                                                                "started": now - 5, "finished": now - 1, "exit_code": 1, "lines": lines})
    page = show("#/tasks?job=7")
    page.wait("document.querySelector('#view .log-problems .log-problem')")
    assert page.run("return !!document.querySelector('#view .copy-title[aria-label=\"copy the output\"]');")  # beside the job number
    assert page.run("return document.querySelector('#view .log-problems b').textContent;") == "2 problems"
    names = page.run("return [...document.querySelectorAll('#view .log-problem b')].map(b => b.textContent);")
    assert names == ["Nains - T02.cbz", "Tuniques - T05.cbz"]
    assert "damaged" in page.run("return document.querySelector('#view .log-problem .hint').textContent;")  # the reason, from the line under it
    assert page.run("return document.querySelectorAll('#view .log .log-bad').length > 0;")
    page.click("#view .log-problem", 1)  # a click goes to the line in the output
    page.wait("document.querySelector('#view .log .flash')")
    assert page.errors == []


def test_a_change_asked_while_a_task_runs_waits_in_the_queue_says_so_and_is_done_by_itself(demo, show, monkeypatch):
    import threading

    from bdnex.api import jobs

    release = threading.Event()
    monkeypatch.setitem(jobs.SPECS, "slow", jobs.Spec("A slow task", False, lambda options, settings: (lambda out: release.wait(60) and 0, [])))
    page = show("#/library")
    page.wait("document.querySelectorAll('.lib-table tbody tr').length")
    page.run("await api('/api/jobs', { method: 'POST', body: { command: 'slow' } });")
    try:
        page.click(".lib-table tbody tr td:nth-child(3)", 0)
        page.wait("document.querySelector('.lib-detail .lib-card')")
        page.run("[...document.querySelectorAll('.lib-detail button')].find(b => b.textContent.trim() === 'Edit…').click();")
        from api.test_page_forms import FIELD

        page.wait(f"{FIELD}('Title')")
        page.run(f"{FIELD}('Title').value = 'Un autre titre'; {FIELD}('Title').dispatchEvent(new Event('input', {{ bubbles: true }}));")
        page.run("[...document.querySelectorAll('#dialog button')].find(b => b.textContent.trim() === 'Save').click();")
        page.wait("document.querySelector('.lib-main .hint.warn') && document.querySelector('.lib-main .hint.warn').textContent.includes('waiting for the running task to end')")
        assert "Editing 1 file(s)" in page.run("return document.querySelector('.lib-main .hint.warn').textContent;")
        page.open(page.url + "/#/tasks")  # the Tasks page lists the queued change beside the running task
        page.wait("[...document.querySelectorAll('#view .task-run .tag')].some(t => t.textContent === 'queued')")
        tags = page.run("return [...document.querySelectorAll('#view .task-run .tag')].map(t => t.textContent);")
        assert "queued" in tags and "running" in tags
    finally:
        release.set()
    page.wait("api('/api/jobs').then(j => j.items.every(t => t.status !== 'queued' && t.status !== 'running'))", 30)  # the queued change ran after the slow task
    page.open(page.url + "/#/library")
    page.wait("document.querySelector('.lib-main')")
    page.wait("[...document.querySelectorAll('.lib-table tbody tr')].some(r => r.textContent.includes('Un autre titre'))", 15)  # (and it was done)


def test_a_long_line_of_the_output_never_makes_the_page_wider_than_a_phone(demo, show):
    from bdnex.library.task_history import TaskHistory

    name = "Une_serie_au_nom_sans_aucun_espace_" * 5 + "T01.cbz"
    TaskHistory(str(demo.library_path) + ".tasks.sqlite").save({
        "id": 1, "command": "check", "label": "Check the library", "argv": ["check"], "status": "done", "started": time.time() - 9,
        "finished": time.time(), "exit_code": 0, "lines": [f"/comics/{name}", "", f"● failed {name}", f"  • cannot read /comics/{name}", ""]})
    page = show("#/tasks?job=1", phone=True)
    page.wait("document.querySelector('.log-problem')")
    wide = page.run("return [...document.querySelectorAll('#view, #view .task-view, #view .task-log, #view .log, #view .log-problem, #nav-toggle, .topright')]"
                    ".map(e => [e.className || e.id, e.getBoundingClientRect().right]).filter(([, right]) => right > document.documentElement.clientWidth);")
    assert wide == [] and page.run("return document.documentElement.scrollWidth <= document.documentElement.clientWidth;")
    assert page.run("const log = document.querySelector('#view .log'); return log.scrollWidth <= log.clientWidth;")  # the line wraps: nothing to scroll sideways
