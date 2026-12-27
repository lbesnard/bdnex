"""`importer/ocr.py`: the words of a first page. The engine's language file is never downloaded here."""
import hashlib
import types

import pytest

from bdnex import net
from bdnex.importer import ocr


@pytest.fixture
def settings(tmp_path):
    return types.SimpleNamespace(library_path=tmp_path / "library.sqlite")


def test_the_language_file_is_downloaded_once_and_checked(settings, monkeypatch, tmp_path):
    asked = []
    monkeypatch.setattr(net, "download", lambda url, **kw: asked.append(url) or b"words")
    assert ocr.language_folder(settings) is None and not (tmp_path / "ocr").exists()  # not the expected file: not kept
    monkeypatch.setattr(ocr, "SHA256", hashlib.sha256(b"words").hexdigest())
    assert ocr.language_folder(settings, download=False) is None and len(asked) == 1
    assert ocr.language_folder(settings) == ocr.language_folder(settings) == str(tmp_path / "ocr") and len(asked) == 2
    (tmp_path / "ocr" / "fra.traineddata").write_bytes(b"cut")  # a download that was cut short
    assert ocr.language_folder(settings) and len(asked) == 3


def test_without_the_network_nothing_is_read_and_nothing_fails(settings, monkeypatch):
    def fail(url, **kw):
        raise OSError("no network")

    monkeypatch.setattr(net, "download", fail)
    assert ocr.language_folder(settings) is None


def test_only_words_are_kept_each_once():
    assert ocr.clean(["Jarry \u2014 Goux | .~ 3. Les Nains x a1b2", "LES nains de Pierre 2015"]) == "Jarry Goux 3 Les Nains de Pierre"
    assert len(ocr.clean([" ".join("mot" + "abcdefgh"[n % 8] * (1 + n // 8) for n in range(90))]).split()) == ocr.WORDS


def test_a_page_that_cannot_be_read_gives_no_words(tmp_path):
    from importer.test_covers import art, jpeg

    assert ocr.read(b"not a picture", str(tmp_path)) == "" and ocr.read(jpeg(art(1)), str(tmp_path)) == ""
