"""Every GET route of the web page's API, called on a generated library whose files are really on the disk.

The unit tests of a route build the one situation it is made for. This one asks them all, with real ids, and wants none of them to fail
with a server error, none to answer something that is not JSON when it says JSON, and every route to be either asked or named in
``NOT_ASKED`` (so a new route that needs a parameter this test cannot make is noticed, not skipped in silence).
"""

import os
import sqlite3
import urllib.parse

import pytest
import world as worlds

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

from bdnex.api.app import create_app  # noqa: E402
from bdnex.config import build_settings  # noqa: E402

# routes that need a value only a running task or an outside site can give
NOT_ASKED = {
    "/api/jobs/{job_id}", "/api/jobs/{job_id}/image", "/api/jobs/{job_id}/events", "/api/imports/run/{job_id}", "/api/bdgest/cover",
}
# a refusal that says why, on a library with no downloaded album list, no Comic Vine key and no import folder: what the page shows as a sentence
REFUSED = {
    "/api/albumlist/search": (409, "not downloaded"), "/api/browse/candidates": (409, "not downloaded"), "/api/candidates": (409, "not downloaded"),
    "/api/browse/sources/search": (409, "Comic Vine API key"), "/api/imports/compare": (404, "import folder"), "/api/imports/cover": (404, "import folder"),
}
# answers that are not a failure: a picture a file does not have, a page nobody stored
MAY_BE_404 = {
    "/api/albums/{album_id}/editions/{edition_id}/cover", "/api/albums/{album_id}/cover", "/api/files/{file_id}/cover", "/api/files/{file_id}/suggestion/cover",
    "/api/people/{person_id}/author", "/api/people/{person_id}/author/series/{site_id}", "/api/dupes/group", "/api/files/{file_id}/komga",
}


@pytest.fixture(scope="module")
def smoke(tmp_path_factory):
    world = worlds.build(tmp_path_factory.mktemp("web"))
    settings = build_settings({"config_version": 2, "collection_path": str(world.comics), "library": str(world.library)})[0]
    con = sqlite3.connect(f"file:{world.library}?mode=ro", uri=True)

    def one(sql):
        row = con.execute(sql).fetchone()
        return row[0] if row else None

    file_id = one("SELECT id FROM files ORDER BY id LIMIT 1 OFFSET 3")
    path = one(f"SELECT path FROM files WHERE id = {file_id}")
    samples = {"file_id": file_id, "album_id": one(f"SELECT album_id FROM files WHERE id = {file_id}"), "series_id": one("SELECT id FROM series LIMIT 1"),
               "person_id": one("SELECT id FROM people LIMIT 1") or 1, "edition_id": 1, "number": 1, "site_id": "1"}
    queries = {"q": "series:Nains", "path": path, "folder": os.path.dirname(path), "series": "Les Nains du Nord", "name": "Les Nains du Nord",
               "limit": 20, "offset": 0, "album_id": samples["album_id"], "file_id": file_id, "id": file_id, "key": "x", "source": "comicvine"}
    con.close()
    client = TestClient(create_app(settings), base_url="http://localhost")
    client.headers["X-Bdnex-Page"] = "1"
    return client, samples, queries


def routes(client):
    spec = client.get("/openapi.json").json()
    return [(path, ops["get"]) for path, ops in sorted(spec["paths"].items()) if "get" in ops]


def test_every_get_route_answers_without_a_server_error(smoke):
    client, samples, queries = smoke
    asked, problems, not_asked = 0, [], set()
    for path, op in routes(client):
        if path in NOT_ASKED:
            continue
        params = op.get("parameters", [])
        url = path
        for p in (x for x in params if x["in"] == "path"):
            url = url.replace("{" + p["name"] + "}", urllib.parse.quote(str(samples.get(p["name"], "")), safe=""))
        wanted = {p["name"]: queries[p["name"]] for p in params if p["in"] == "query" and p.get("required") and p["name"] in queries}
        if any(p["in"] == "query" and p.get("required") and p["name"] not in queries for p in params):
            not_asked.add(path)
            continue
        answer = client.get(url, params=wanted)
        asked += 1
        if path in REFUSED:
            status, said = REFUSED[path]
            if answer.status_code != status or said not in answer.text:
                problems.append(f"{path} -> {answer.status_code} {answer.text[:150]} (expected {status}, {said!r})")
        elif answer.status_code >= 500 or (answer.status_code >= 400 and not (answer.status_code == 404 and path in MAY_BE_404)):
            problems.append(f"{path} -> {answer.status_code} {answer.text[:150]}")
        elif "json" in answer.headers.get("content-type", ""):
            try:
                answer.json()
            except ValueError:
                problems.append(f"{path} says JSON and is not")
    assert not problems, "\n".join(problems)
    assert not not_asked, f"routes this test cannot ask: {sorted(not_asked)}"
    assert asked >= 40, asked  # the page has about fifty reading routes: a number far below would mean the loop stopped asking
