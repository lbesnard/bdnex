"""The Duplicates page: a card per album held in several files, answered file by file, then resolved."""

import pytest

pytest.importorskip("fastapi")

from api.page import demo, show, twins  # noqa: E402,F401
from browser import browse  # noqa: E402,F401

CARDS = "document.querySelectorAll('.dup-card')"
STATE = "[...document.querySelectorAll('.dup-card')[0].querySelectorAll('.dup-file')].map(f => [...f.querySelectorAll('.dup-choice')].filter(b => b.getAttribute('aria-pressed') === 'true').map(b => b.textContent).join('+'))"


@pytest.fixture
def dupes(twins, show):  # noqa: F811
    def open_(**kw):
        page = show("#/dupes", **kw)
        page.wait(f"{CARDS}.length === 2")
        return page

    return open_


def card(selector, file=0, nth=0):
    """The ``nth`` choice button of a file of the first card, by its class."""
    return f".dup-card:first-of-type .dup-file:nth-of-type({file + 1}) {selector}"


def press(page, file, action):
    page.run(f"document.querySelectorAll('.dup-card')[0].querySelectorAll('.dup-file')[{file}].querySelector('.dup-choice.{action}').scrollIntoView({{block: 'center'}});")
    page.click(f".dup-card:nth-child(1) .dup-file:nth-child({file + 1}) .dup-choice.{action}")


def resolve_state(page):
    return page.run("const c = document.querySelectorAll('.dup-card')[0], r = c.querySelector('button.primary'); return [r.textContent, r.disabled, c.querySelector('.dup-status').textContent];")


def test_resolve_waits_for_an_answer_for_every_file_and_for_a_main_file(dupes):
    page = dupes()
    assert resolve_state(page)[1] is True
    press(page, 0, "keep")
    assert resolve_state(page)[1] is True and "still need an answer" in resolve_state(page)[2]
    press(page, 1, "trash")
    page.wait("!document.querySelectorAll('.dup-card')[0].querySelector('button.primary').disabled")
    press(page, 0, "trash")  # both to the trash: nothing would stay
    page.wait("document.querySelectorAll('.dup-card')[0].querySelector('button.primary').disabled")
    assert "at least one file has to stay" in resolve_state(page)[2]
    assert page.errors == []


def test_a_second_press_on_an_answer_takes_it_back_and_keep_on_another_file_lets_go_of_the_first(dupes):
    page = dupes()
    press(page, 0, "keep")
    assert page.run(f"return {STATE};") == ["Keep", ""]
    press(page, 0, "keep")  # again: no answer
    assert page.run(f"return {STATE};") == ["", ""]
    press(page, 0, "keep")
    press(page, 1, "keep")  # one main file per album: the first lets go
    assert page.run(f"return {STATE};") == ["", "Keep"]


def test_the_suggestion_answers_for_every_file_and_resolving_trashes_the_other_and_leaves_the_second_group(dupes):
    page = dupes()
    use = "[...document.querySelectorAll('.dup-card')[0].querySelectorAll('button')].find(b => b.textContent === 'Use the suggestion')"
    page.run(f"{use}.scrollIntoView({{block: 'center'}});")
    page.run(f"{use}.click();")
    page.wait(f"{STATE}.every(s => s)")
    assert sorted(page.run(f"return {STATE};")) == ["Keep", "Trash"]
    page.run("document.querySelectorAll('.dup-card')[0].querySelector('button.primary').click();")
    page.wait(f"{CARDS}.length === 1")
    page.wait("document.querySelector('.dup-count').textContent.startsWith('1 to decide')")
    page.open(page.url + "/#/trash")
    page.wait("document.querySelector('#nav a[href=\"#/trash\"] .count')")
    assert page.run("return document.querySelector('#nav a[href=\"#/trash\"] .count').textContent;") == "1"
    assert page.errors == []


def test_the_card_says_who_made_the_album_and_whether_each_files_tags_agree(dupes):
    page = dupes()
    text = page.run("return document.querySelectorAll('.dup-card')[0].textContent;")
    assert "Writer: Jarry, Nicolas" in text and "1993" in text
    assert "identical content" in text  # why the two are listed


def test_compare_turns_the_page_of_every_file_of_a_group_at_once(dupes):
    page = dupes()
    page.click(".dup-card:nth-child(1) .dup-compare")
    page.wait("document.querySelectorAll('#dialog.compare .cmp-col').length === 2")
    state = "[...document.querySelectorAll('#dialog.compare .cmp-state')].map(s => s.textContent)"
    page.wait(f"{state}.every(s => s === 'page 1 of 2')")
    page.run("document.querySelector('#reader-box').dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));")
    page.wait(f"{state}.every(s => s === 'page 2 of 2')")
    page.wait("[...document.querySelectorAll('#dialog.compare img')].every(i => i.naturalWidth > 0)")
    assert page.errors == []


def test_the_librarys_dialogs_open_on_top_of_this_page_and_closing_them_leaves_it_as_it_was(dupes):
    page = dupes()
    page.run("const b = [...document.querySelectorAll('.dup-card')[0].querySelectorAll('.dup-tools button')].find(b => b.textContent.trim() === 'Match with an album…'); b.scrollIntoView({block: 'center'});")
    page.run("[...document.querySelectorAll('.dup-card')[0].querySelectorAll('.dup-tools button')].find(b => b.textContent.trim() === 'Match with an album…').click();")
    page.wait("document.querySelector('#dialog .link-form')")
    assert page.run("return document.querySelector('#dialog .file-name').textContent.length > 0;")  # the file's name, as on the Library's card
    page.run("document.querySelector('#dialog .d-close').click();")
    page.wait("!document.querySelector('#dialog[open]')")
    assert page.run(f"return {CARDS}.length;") == 2 and location_is(page)
    page.run("[...document.querySelectorAll('.dup-card')[0].querySelectorAll('.dup-tools button')].find(b => b.textContent.trim() === 'Edit…').click();")
    page.wait("document.querySelector('#dialog') && document.querySelector('#dialog').textContent.includes('Version of the album')")
    assert page.errors == []


def location_is(page):
    return page.run("return location.hash.startsWith('#/dupes');")


def test_compare_marks_the_file_that_is_damaged(twins, show):  # noqa: F811
    from bdnex.library import Library

    with Library.for_settings(twins) as lib:
        copy = next(f for f in lib.query(["series:nains", "volume:1"], files=True) if "(copy)" in f["path"])
        lib.conn.execute("UPDATE files SET corrupted = 1 WHERE path = ?", (lib._store(copy["path"]),))  # (a row's `id` is its album's)
        lib.conn.commit()
    page = show("#/dupes")
    page.wait(f"{CARDS}.length === 2")
    page.click(".dup-card:nth-child(1) .dup-compare")
    page.wait("document.querySelectorAll('#dialog.compare .cmp-col').length === 2")
    marked = page.run("return [...document.querySelectorAll('#dialog.compare .cmp-col')].map(c => [c.querySelector('.cmp-name').textContent.trim(), !!c.querySelector('.broken-mark')]);")
    assert sum(m[1] for m in marked) == 1, marked
    assert [m for m in marked if m[1]][0][0].endswith("(copy).cbz"), marked
    assert page.errors == []


def test_after_deciding_a_pair_of_a_view_the_count_still_counts_only_that_view(twins, show):  # noqa: F811
    """`Duplicates of this view`: the bar's numbers are asked again after a decision, with the view's search: the other album's pair is not in the view."""
    page = show("#/dupes?q=series%3Anains%20volume%3A1")
    page.wait(f"{CARDS}.length === 1")
    assert page.run("return document.querySelector('.dup-count').textContent;").startswith("1 to decide")
    use = "[...document.querySelectorAll('.dup-card')[0].querySelectorAll('button')].find(b => b.textContent === 'Use the suggestion')"
    page.run(f"{use}.scrollIntoView({{block: 'center'}});")
    page.run(f"{use}.click();")
    page.wait(f"{STATE}.every(s => s)")
    page.run("window.asked = []; const was = window.fetch; window.fetch = (u, ...rest) => { asked.push(String(u)); return was(u, ...rest); };")
    page.run("document.querySelectorAll('.dup-card')[0].querySelector('button.primary').click();")
    page.wait(f"{CARDS}.length === 0")
    page.wait("asked.some(u => u.includes('/api/dupes?') && /limit=1(&|$)/.test(u))")  # (the recount of the bar)
    asked = [u for u in page.run("return asked;") if "/api/dupes?" in u]
    assert asked and all("q=series%3Anains" in u for u in asked), asked  # (a recount without the search counts the volume 3 pair, which is not in this view)
    page.wait("document.querySelector('.dup-count').textContent.startsWith('0 to decide')")
    assert page.errors == []


def test_the_suggestion_trashes_the_other_copy_when_the_bytes_differ_too(twins, show):  # noqa: F811
    """Two copies of one edition are a CBZ and a CBR, or two scans, more often than the same bytes: the button made those spare versions."""
    from bdnex.library import Library

    with Library.for_settings(twins) as lib:
        lib.conn.execute("UPDATE files SET md5 = 'm' || id, size = 1000 + id")
        lib.conn.commit()
    page = show("#/dupes")
    page.wait(f"{CARDS}.length === 2")
    page.run("[...document.querySelectorAll('.dup-card')[0].querySelectorAll('button')].find(b => b.textContent === 'Use the suggestion').click();")
    page.wait(f"{STATE}.every(s => s)")
    assert sorted(page.run(f"return {STATE};")) == ["Keep", "Trash"] and resolve_state(page)[1] is False
    assert page.errors == []


AI = "document.querySelector('.dup-ai')"
AI_LIST = "document.querySelector('dialog.dup-ai-list')"


@pytest.fixture
def ai_twins(twins, monkeypatch):  # noqa: F811
    """The two pairs, and an AI that said they are one book each (nothing is asked for real)."""
    from bdnex.library import Library, dupes_ai

    for name in ("BDNEX_AI_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    twins.ai.provider, twins.ai.api_key = "openai", "sk-made-up"
    with Library.for_settings(twins) as lib:
        for group in dupes_ai.groups(lib, twins):
            dupes_ai.Kept(twins).add({"key": group.key, "state": group.state, "by": "model", "with": ["openai", "gpt-6-luna", ""], "answer": "same", "why": "the same names"})
    return twins


def test_the_ai_button_says_what_it_is_shows_its_prompt_and_moves_only_what_is_ticked_and_confirmed(ai_twins, show):  # noqa: F811
    page = show("#/dupes")
    page.wait(f"{CARDS}.length === 2 && {AI} && {AI}.querySelectorAll('button').length === 3")
    assert "Resolve with AI" in page.run(f"return {AI}.querySelector('button').textContent;")
    assert page.run(f"return {AI}.querySelector('.dup-ai-words').hidden;") is True
    page.run(f"{AI}.querySelectorAll('button')[1].click();")
    words = page.run(f"return {AI}.querySelector('.dup-ai-words').textContent;")
    assert page.run(f"return {AI}.querySelector('.dup-ai-words').hidden;") is False and "You help to tidy" in words and "at least 20% bigger" in words
    page.run(f"{AI}.querySelectorAll('button')[2].click();")
    page.wait(f"{AI_LIST} && {AI_LIST}.open")
    assert page.run(f"return {AI_LIST}.querySelector('.danger').textContent;") == "Keep the best, move 2 to the trash"
    page.run(f"{AI_LIST}.querySelectorAll('input')[0].click();")  # this one is left
    assert page.run(f"return {AI_LIST}.querySelector('.danger').textContent;") == "Keep the best, move 1 to the trash"
    assert page.run(f"return {CARDS}.length;") == 2  # nothing yet
    page.run(f"{AI_LIST}.querySelector('.danger').click();")
    page.wait(f"!{AI_LIST} && {CARDS}.length === 1")
    assert page.errors == []


def test_the_ai_button_asks_first_with_the_price_and_starts_the_task(ai_twins, show):  # noqa: F811
    ai_twins.ai.hints = "other advice"  # (the answers are of another question: they are asked again)
    page = show("#/dupes")
    page.wait(f"{AI} && /to ask about/.test({AI}.textContent)")
    page.run("window.asked = []; askYes = async t => { asked.push(t); return true; }; const was = api; api = (u, o) => { if (u === '/api/jobs') { asked.push(o.body); return Promise.reject(new Error('stop')); } return was(u, o); }; window.alert = () => 0;")
    page.run(f"{AI}.querySelector('button').click();")
    page.wait("asked.length === 2")
    question, body = page.run("return asked;")
    assert "OpenAI" in question and "$" in question and "No file is changed" in question and "sk-made-up" not in question
    assert body["command"] == "duplicates-ai"


def test_the_page_says_how_many_groups_are_left_for_you_and_why(ai_twins, show):  # noqa: F811
    from bdnex.library import Library, dupes_ai

    with Library.for_settings(ai_twins) as lib:  # one it was not sure of (with the words it is told now), and one answered in other words, to ask about again
        for group, prompt in zip(dupes_ai.groups(lib, ai_twins), (dupes_ai._asked_how(), "older")):
            dupes_ai.Kept(ai_twins).add({"key": group.key, "state": group.state, "by": "model", "with": ["openai", "gpt-6-luna", ""], "prompt": prompt, "answer": "left", "why": "?"})
    page = show("#/dupes")
    page.wait(f"{AI} && /to ask about/.test({AI}.textContent)")
    text = page.run(f"return {AI}.textContent;")
    assert "1 group(s) to ask about" in text and "1 other(s) are for you to decide: 1 the AI is not sure." in text
    assert page.errors == []


def test_an_ai_that_is_not_set_says_where_to_set_it(dupes):
    page = dupes()
    page.wait(f"{AI} && /The AI is off/.test({AI}.textContent)")
    assert page.run(f"return !!{AI}.querySelector('a[href=\"#/ai\"]');") is True
