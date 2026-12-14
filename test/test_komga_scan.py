"""Komga is scanned once, after a write / move task, and the library to scan is found; never a failure of the task itself."""
import io
import types

import pytest
import yaml

from bdnex import komga
from bdnex.config import Komga
from bdnex.library import AlbumInfo, Library, SeriesInfo
from bdnex.ui import komga_cmd, write_cmd

LIBRARIES = [{"id": "L1", "name": "Comics", "root": "/data/comics"}, {"id": "L2", "name": "Books", "root": "/data/books"}]


class Answer:
    def __init__(self, data, status=200):
        self.data, self.status_code, self.text, self.headers = data, status, str(data), {}
        self.content = b"x" if data is not None else b""

    def json(self):
        return self.data


class Server:
    """A fake Komga: its libraries, and a note of every scan asked for."""

    def __init__(self, libraries=LIBRARIES, scan_status=202, down=False):
        self.headers, self.auth, self.calls = {}, None, []
        self.libraries, self.scan_status, self.down = libraries, scan_status, down

    def request(self, method, url, **kwargs):
        import requests

        if self.down:
            raise requests.ConnectionError("refused")
        path = url.split("//", 1)[1].split("/", 1)[1]
        self.calls.append((method, "/" + path, kwargs.get("params")))
        if method == "GET" and path == "api/v1/libraries":
            return Answer(self.libraries)
        if method == "POST" and path.endswith("/scan"):
            return Answer(None, self.scan_status)
        return Answer({}, 404)

    def scans(self):
        return [(p, params) for m, p, params in self.calls if m == "POST"]


def config(**kwargs):
    base = dict(url="http://k:25600", api_key="KEY", username=None, password=None, lock=True, timeout=5, scan=True, scan_libraries=[])
    return Komga(**{**base, **kwargs})


def settings(collection="/comics", **kwargs):
    return types.SimpleNamespace(komga=config(**kwargs), collection_path=collection)


# -------------------------------------------------------------------------------------------- which library
def test_named_libraries_are_exactly_the_ones_scanned_by_name_or_id():
    assert [lib["id"] for lib in komga.libraries_to_scan(LIBRARIES, "/x", ["books"])[0]] == ["L2"]
    assert [lib["id"] for lib in komga.libraries_to_scan(LIBRARIES, "/x", ["L1", "Books"])[0]] == ["L1", "L2"]
    picked, why = komga.libraries_to_scan(LIBRARIES, "/data/comics", ["Nope"])
    assert picked == [] and "Nope".lower() in why  # a wrong name scans nothing, even though the collection would have matched
    picked, why = komga.libraries_to_scan(LIBRARIES, "/x", ["Books", "Nope"])
    assert [lib["id"] for lib in picked] == ["L2"] and "nope" in why  # the one found is scanned, the typo is said
    assert komga.libraries_to_scan(LIBRARIES, "/x", ["Books"])[1] == ""


def test_the_only_library_is_scanned_whatever_its_folder():
    assert komga.libraries_to_scan(LIBRARIES[:1], "/somewhere/else")[0] == LIBRARIES[:1]


def test_the_library_whose_folder_looks_like_the_collection_is_found():
    pick = lambda collection: [lib["id"] for lib in komga.libraries_to_scan(LIBRARIES, collection)[0]]  # noqa: E731
    assert pick("/data/comics") == ["L1"]                       # the same path
    assert pick("/data/comics/french") == ["L1"]                # the collection inside a library folder
    assert pick("/data") == ["L1", "L2"]                        # a library folder inside the collection
    assert pick("/media/disk/Comics") == ["L1"]                 # another mount of the same folder: the last name
    assert pick("/MEDIA/disk/comics/") == ["L1"]                # case and a trailing slash do not matter


def test_a_library_with_no_folder_never_looks_like_the_collection():
    libraries = [{"id": "A", "name": "A", "root": ""}, {"id": "B", "name": "B", "root": None}, {"id": "C", "name": "C", "root": "/"}]
    assert komga.libraries_to_scan(libraries, "/data")[0] == []
    assert komga.libraries_to_scan(LIBRARIES, "")[0] == []  # and a collection with no folder matches none


def test_no_library_that_looks_right_scans_nothing_and_says_what_to_set():
    picked, why = komga.libraries_to_scan(LIBRARIES, "/media/disk/manga")
    assert picked == [] and "komga.scan_libraries" in why and "Comics" in why and "Books" in why


# -------------------------------------------------------------------------------------------- after a task
def test_one_scan_is_asked_for_the_library_of_the_collection():
    server, stream = Server(), io.StringIO()
    assert komga.scan_after(settings("/data/comics"), 206, "move", stream, session=server) == 1
    assert server.scans() == [("/api/v1/libraries/L1/scan", {"deep": "false"})]  # one request for 206 files
    assert "Comics" in stream.getvalue() and "after the move" in stream.getvalue()


@pytest.mark.parametrize("changed,cfg", [(0, {}), (5, {"scan": False}), (5, {"url": None}), (5, {"api_key": None}),
                                         (5, {"api_key": None, "username": "me"}), (5, {"api_key": None, "password": "pw"})])
def test_nothing_is_asked_when_nothing_changed_it_is_off_or_komga_is_not_set_up(changed, cfg):
    server, stream = Server(), io.StringIO()
    assert komga.scan_after(settings("/data/comics", **cfg), changed, "move", stream, session=server) == 0
    assert server.calls == [] and stream.getvalue() == ""  # not even a line: not using Komga is not a problem

def test_a_user_name_and_password_are_a_login_too():
    server = Server()
    assert komga.scan_after(settings("/data/comics", api_key=None, username="me", password="pw"), 2, "move", io.StringIO(), session=server) == 1


def test_a_komga_that_is_down_or_refuses_is_a_line_not_a_failure():
    for server in (Server(down=True), Server(scan_status=403)):
        stream = io.StringIO()
        assert komga.scan_after(settings("/data/comics"), 3, "write", stream, session=server) == 0
        assert "Komga was not scanned" in stream.getvalue()


def test_an_unknown_library_is_said_once_and_nothing_is_scanned():
    server, stream = Server(), io.StringIO()
    assert komga.scan_after(settings("/media/disk/manga"), 3, "move", stream, session=server) == 0
    assert server.scans() == [] and "was not scanned" in stream.getvalue() and "komga.scan_libraries" in stream.getvalue()


# -------------------------------------------------------------------------------------------- the command
def run_scan(argv, server, collection="/data/comics", **cfg):
    out = io.StringIO()
    settings_ = settings(collection, **cfg)
    import bdnex.ui.context as context

    original = context.settings
    context.settings = lambda *a, **k: settings_
    try:
        return komga_cmd.run(argv, out=out, session=server), out.getvalue()
    finally:
        context.settings = original


def test_komga_scan_asks_for_the_scan_and_deep_is_passed_on():
    server = Server()
    code, text = run_scan(["scan", "--deep"], server)
    assert code == 0 and server.scans() == [("/api/v1/libraries/L1/scan", {"deep": "true"})] and "Comics" in text


def test_komga_scan_preview_only_says_which_and_a_library_can_be_named():
    server = Server()
    code, text = run_scan(["scan", "-n"], server)
    assert code == 0 and server.scans() == [] and "would scan" in text
    code, text = run_scan(["scan", "--library", "Books"], server)
    assert code == 0 and server.scans() == [("/api/v1/libraries/L2/scan", {"deep": "false"})]


def test_komga_scan_with_no_matching_library_is_an_error_that_says_why():
    server = Server()
    code, text = run_scan(["scan"], server, collection="/media/disk/manga")
    assert code == 1 and "Nothing to scan" in text and server.scans() == []


# -------------------------------------------------------------------------------------------- the write / move task
@pytest.fixture
def library(tmp_path, monkeypatch, make_cbz):
    db = tmp_path / "lib.sqlite"
    conf = tmp_path / "bdnex.yaml"

    def configure(**komga_options):
        conf.write_text(yaml.safe_dump({"config_version": 2, "library": str(db), "collection_path": str(tmp_path / "data" / "comics"),
                                        "bedetheque": {"delay": [0, 0]},
                                        "komga": {"url": "http://k:25600", "api_key": "KEY", **komga_options}}))
    configure()
    monkeypatch.setenv("BDNEX_CONFIG", str(conf))
    with Library(db) as lib:
        for number in (1, 2, 3):
            album = lib.add_album(AlbumInfo("bedetheque", str(number), f"Tome {number}", series=SeriesInfo("bedetheque", "47467", "Nains"),
                                            volume=number, language="fr", credits={"Writer": ["Jarry, Nicolas"]}))
            lib.add_file(make_cbz(f"nains-{number}.cbz", pages=3), album)
    return configure


def test_a_write_task_scans_komga_once_after_all_its_files(library, monkeypatch):
    server = Server()
    monkeypatch.setattr(komga.net, "session", lambda *a, **k: server)
    assert write_cmd.run("move", ["--force"], out=io.StringIO()) == 0
    assert [p for p, _ in server.scans()] == ["/api/v1/libraries/L1/scan"]  # three files, one scan


def test_a_preview_or_a_switched_off_scan_asks_nothing(library, monkeypatch):
    server = Server()
    monkeypatch.setattr(komga.net, "session", lambda *a, **k: server)
    write_cmd.run("move", ["-n", "--force"], out=io.StringIO())
    assert server.calls == []
    library(scan=False)
    write_cmd.run("move", ["--force"], out=io.StringIO())
    assert server.calls == []


def test_a_komga_that_is_down_does_not_fail_the_task(library, monkeypatch):
    monkeypatch.setattr(komga.net, "session", lambda *a, **k: Server(down=True))
    assert write_cmd.run("move", ["--force"], out=io.StringIO()) == 0
