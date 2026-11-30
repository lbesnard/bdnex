"""The page's back and forward buttons and the Komga icon ship with it (the page itself is checked in a browser, see the check-web-page skill)."""
from pathlib import Path

STATIC = Path(__file__).resolve().parents[2] / "bdnex" / "api" / "static"


def test_the_page_has_back_and_forward_buttons_wired_in_the_script():
    page, script = (STATIC / "index.html").read_text(), (STATIC / "app.js").read_text()
    assert 'id="go-back"' in page and 'id="go-forward"' in page
    assert "history.back()" in script and "history.forward()" in script  # no inline handler: the CSP forbids it


def test_the_komga_button_uses_komgas_icon_and_its_license_travels_with_it():
    assert (STATIC / "komga-logo.png").read_bytes()[:4] == b"\x89PNG"
    assert "MIT License" in (STATIC / "komga-logo.LICENSE.txt").read_text()
    assert "/static/komga-logo.png" in (STATIC / "library.js").read_text()
