"""The pages and windows on a phone, with names too long for it: nothing is wider than the screen (a phone shows a page as wide as its
widest box, so one of them moves the top bar and everything else off the screen)."""

import shutil
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from api.page import demo, show  # noqa: E402,F401
from browser import browse  # noqa: E402,F401

LONG = "Une_serie_au_nom_tres_long_sans_aucun_espace_du_tout"
# what sticks out of the screen, unless a box that hides or scrolls its content holds it (or it is the drawer of the folders, parked outside)
WIDE = """(() => { const W = document.documentElement.clientWidth, out = [], root = [...document.querySelectorAll('dialog[open]')].pop() || document.body;
  const held = e => { for (let p = e.parentElement; p && p !== root; p = p.parentElement) if (getComputedStyle(p).overflowX !== 'visible') return true; return false; };
  if (document.documentElement.scrollWidth > W) out.push('the page: ' + document.documentElement.scrollWidth);
  if (root.scrollWidth > root.clientWidth) out.push('the window: ' + root.scrollWidth);
  for (const e of root.querySelectorAll('*')) { const r = e.getBoundingClientRect();
    if (r.width && r.right > W + 1 && !held(e)) out.push(e.tagName + '.' + e.className + ' ' + Math.round(r.right)); }
  return out.slice(0, 5); })()"""


@pytest.fixture
def long_names(demo):  # noqa: F811
    """The demo library with an album, a series, an author and files whose names have no space to break at. Gives the album's id."""
    from bdnex.library import AlbumInfo, Library, SeriesInfo

    root = Path(demo.collection_path)
    first = next(root.rglob("*.cbz"))
    with Library.for_settings(demo) as lib:
        album = lib.add_album(AlbumInfo("bedetheque", "771", f"{LONG}_{LONG}", series=SeriesInfo("bedetheque", "long", f"{LONG}_{LONG}"), volume=1, year=2001,
                                        language="fr", credits={"Writer": [LONG]}, publisher=LONG, genres=["Humour"]))
        path = root / LONG / f"{LONG}_{LONG} - T01.cbz"
        path.parent.mkdir()
        shutil.copy(first, path)
        lib.add_file(str(path), album)
        lib.flag_review(str(path), f"the cover differs from the album's {LONG}")
    inbox = Path(demo.library_path).parent / "inbox" / f"{LONG}_{LONG}.cbz"
    shutil.copy(first, inbox)
    return album


@pytest.mark.parametrize("where, ready", [
    ("overview", ".tiles"), ("library", ".lib-table tbody tr"), ("imports", "#view select"), ("dupes", "#view h1"), ("people", ".people-table"), ("series", ".s-head"),
    ("wishlist", "#view h1"), ("missing", "#view h1"), ("review", ".r-card .facts"), ("trash", "#view .tiles"), ("tasks", "#view details.job"),
    ("health", "#view h1"), ("ai", "#view h1"), ("settings", "#view details"), ("paths", "#view input")])
def test_no_page_is_wider_than_a_phone(long_names, show, where, ready):  # noqa: F811
    page = show("#/" + where, phone=True)
    page.wait(f"document.querySelector({ready!r})")
    page.run("document.querySelectorAll('#view details').forEach(d => { d.open = true; }); await new Promise(done => setTimeout(done, 300));")
    assert page.run(f"return {WIDE};") == []
    assert page.run("return document.querySelector('.side').getBoundingClientRect().height;") == 56  # (a short page stretched the row of the top bar)
    assert page.run("return Math.round(document.querySelector('#view').getBoundingClientRect().top + scrollY);") == 56
    assert page.errors == []


def test_the_window_of_an_album_and_its_form_fit_a_phone(long_names, show):  # noqa: F811
    page = show(f"#/albums/{long_names}", phone=True)
    page.wait("document.querySelector('#dialog[open] .d-body dl')")
    assert page.run(f"return {WIDE};") == []
    text = "document.querySelector('#dialog .d-body dl').getBoundingClientRect().right"
    assert page.run(f"return {text};") > 330  # the cross does not narrow the text under it
    page.run("[...document.querySelectorAll('#dialog button')].find(b => b.textContent === 'Edit').click();")
    page.wait("document.querySelector('#dialog .f input')")
    assert page.run(f"return {WIDE};") == []


def test_the_form_of_a_file_puts_the_name_of_a_field_over_its_box_on_a_phone(long_names, show):  # noqa: F811
    page = show("#/library", phone=True)
    page.wait("document.querySelector('.lib-table tbody tr')")
    page.click(".lib-table tbody tr td:nth-child(3)")
    page.wait("[...document.querySelectorAll('.lib-detail button')].some(b => b.textContent === 'Edit…')")
    assert page.run(f"return {WIDE};") == []
    page.run("[...document.querySelectorAll('.lib-detail button')].find(b => b.textContent === 'Edit…').click();")
    page.wait("document.querySelector('#dialog .bulk-row input')")
    assert page.run(f"return {WIDE};") == []
    label, box = page.run("const r = document.querySelector('#dialog .bulk-row:has(input)'); return ['label', 'input'].map(s => r.querySelector(s).getBoundingClientRect().toJSON());")
    assert label["bottom"] <= box["top"] and box["left"] >= 14
