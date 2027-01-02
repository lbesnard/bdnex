"""The example plugin examples/plugins/google_lens.py, over made-up answers of SerpApi."""
import json
from pathlib import Path

import pytest
import requests

from bdnex.config import build_settings
from bdnex.importer import registry
from bdnex.importer.source import Hit, SourceError
from conftest import make_image_bytes

EXAMPLE = Path(__file__).parents[2] / "examples" / "plugins" / "google_lens.py"


@pytest.fixture
def lens(monkeypatch):
    """The plugin, with ``says``: the answers to come, and ``asked``: what was sent."""
    registry.plugins_folder().mkdir(parents=True)
    (registry.plugins_folder() / EXAMPLE.name).write_bytes(EXAMPLE.read_bytes())
    readers, problems = registry.load_cover_readers(build_settings({"config_version": 2, "plugins": {"google_lens": {"api_key": "SECRET"}}})[0])
    assert not problems
    reader = readers["google_lens"]
    reader.asked, reader.says = [], [(200, {"image_id": "77"})]

    def request(session, method, url, **more):
        reader.asked.append((method, url, more))
        said = reader.says.pop(0)
        if isinstance(said, Exception):
            raise said
        answer = requests.Response()
        answer.status_code, body = said
        answer._content = body if isinstance(body, bytes) else json.dumps(body).encode()
        return answer
    monkeypatch.setattr(requests.Session, "request", request)
    return reader


def detailed(size):
    """A page as busy as a drawn cover: blocks of colours that no PNG makes small."""
    import random

    import pymupdf

    rng, (width, height) = random.Random(3), size
    small = pymupdf.Pixmap(pymupdf.csRGB, width // 16, height // 16, rng.randbytes(3 * (width // 16) * (height // 16)), False)
    return pymupdf.Pixmap(small, width, height).tobytes("jpeg", jpg_quality=90)


def test_one_press_is_one_search_with_a_small_picture_and_no_file_name(lens):
    lens.says.append((200, {"visual_matches": [{"link": "https://a.test/1", "title": "One", "source": "A"}, {"title": "no link"}, {"link": "https://b.test/2"},
                                               {"link": "https://a.test/1", "title": "Again"}]}))
    found = lens.look(make_image_bytes(size=(900, 1200)), "private name.cbz")
    assert [hit.address for hit in found.hits] == ["https://a.test/1", "https://b.test/2"] and found.hits[1] == Hit("https://b.test/2", "https://b.test/2")
    (_, upload, sent), (_, search, asked) = lens.asked
    assert (upload, search) == ("https://serpapi.com/image", "https://serpapi.com/search.json") and asked["params"]["image_id"] == "77"
    name, picture, _ = sent["files"]["image"]
    assert name == "cover.jpg" and picture.startswith(b"\xff\xd8") and len(picture) <= 500_000 and "private" not in repr(lens.asked)


def test_a_detailed_cover_is_sent_800_pixels_wide_and_drawn_again(lens):
    from bdnex.importer import covers

    for size in ((1600, 2200), (800, 1100)):  # (the second already has the right width: what is hidden in the file still stays here)
        page = detailed(size) + b"HIDDEN"
        lens.asked, lens.says = [], [(200, {"image_id": "77"}), (200, {})]
        lens.look(page)
        _, picture, kind = lens.asked[0][2]["files"]["image"]
        assert covers.image_size(picture)[0] == 800 and kind == "image/jpeg" and b"HIDDEN" not in picture


def test_a_cover_that_is_still_too_big_is_sent_smaller(lens, monkeypatch):
    from bdnex.importer import covers

    monkeypatch.setitem(type(lens).look.__globals__, "LARGEST", 250_000)
    lens.says.append((200, {}))
    lens.look(detailed((1600, 2200)))
    assert covers.image_size(lens.asked[0][2]["files"]["image"][1])[0] == 600


@pytest.mark.parametrize("said", [{"error": "Google Lens hasn't returned any results for this query."}, {"visual_matches": None}])
def test_a_cover_that_lens_does_not_know_gives_nothing(lens, said):
    lens.says.append((200, said))
    assert lens.look(make_image_bytes()).hits == []


@pytest.mark.parametrize("said, message", [((401, {"error": "SECRET"}), "refused the key"), ((429, b"<html>"), "used up"), ((200, {"error": "down SECRET"}), "could not search"), ((500, {}), "error 500"), ((200, b"<html>"), "no answer"),
                                           (requests.ConnectionError("…?api_key=SECRET"), "no answer"), ((200, {}), "did not take")])
def test_what_goes_wrong_is_said_once_and_without_the_key(lens, said, message):
    lens.says = [said]
    with pytest.raises(SourceError, match=message) as error:
        lens.look(make_image_bytes())
    assert "SECRET" not in str(error.value) and len(lens.asked) == 1


def test_a_picture_that_can_not_be_read_is_not_sent_and_the_key_is_asked_for(lens):
    with pytest.raises(SourceError, match="small picture"):
        lens.look(b"not a picture")
    assert lens.asked == [] and lens.missing() == ""
    lens.key = None
    assert "api_key" in lens.missing()


def test_the_key_is_not_in_the_debug_log(lens, caplog):
    import logging

    with caplog.at_level(logging.DEBUG):
        log = logging.getLogger("urllib3.connectionpool")
        log.debug('%s "GET %s"', "https://serpapi.com", "/search.json?api_key=SECRET")
        log.debug("another site")
    assert "SECRET" not in caplog.text and "another site" in caplog.text
