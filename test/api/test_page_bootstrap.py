"""The setup of the web page offers a `bootstrap.tar.gz` that was put next to the library."""

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from api.page import demo, show  # noqa: E402,F401
from browser import browse  # noqa: E402,F401
from bdnex.api import jobs  # noqa: E402


def test_the_setup_offers_the_file_and_runs_the_task(show, monkeypatch):  # noqa: F811
    ran = []
    real = jobs.SPECS["bootstrap"]
    monkeypatch.setitem(jobs.SPECS, "bootstrap", jobs.Spec(real.label, True, lambda options, settings: (lambda out: ran.append(1) or 0, []), preview=False, listed=False, exclusive=True))
    page = show("#/overview")
    page.run("app.overview = { ...app.overview, bootstrap: true, allow_changes: true }; firstRun();")
    heading = "document.querySelector('dialog.firstrun h3') && document.querySelector('dialog.firstrun h3').textContent"
    page.wait("document.querySelector('dialog.firstrun button.primary')")
    page.run("[...document.querySelectorAll('dialog.firstrun button')].find(b => b.textContent === 'Continue' || b.textContent === 'Skip' || b.textContent === 'Check again').click();")
    page.wait(f"({heading} || '').includes('Start from bootstrap.tar.gz')")
    page.run("[...document.querySelectorAll('dialog.firstrun button')].find(b => b.textContent === 'Use it').click();")
    page.wait(f"!({heading} || '').includes('Start from bootstrap.tar.gz')", 30)
    assert ran


def test_without_the_file_the_setup_does_not_mention_it(show):  # noqa: F811
    page = show("#/overview")
    assert page.run("return (await api('/api/overview')).bootstrap;") is False
