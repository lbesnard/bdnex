"""An author's page: the parser, what you have of each series of the bibliography, the command, and the popup's endpoints. The site is never reached."""

import json
import os

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from api.test_web_more import HEADERS, client, env  # noqa: E402,F401
from bdnex.importer.bedetheque import Bedetheque, parser  # noqa: E402
from bdnex.library import AlbumInfo, Library, SeriesInfo, authors  # noqa: E402
from bdnex.ui import author_cmd  # noqa: E402

PAGE = os.path.join(os.path.dirname(os.path.dirname(__file__)), "bedetheque_author_lepage.html")
URL = "https://www.bedetheque.com/auteur-416-BD-Lepage-Emmanuel.html"


def html() -> str:
    return open(PAGE, encoding="utf-8").read()


def album(n, series, source_id, volume, credits, **extra):
    return AlbumInfo("bedetheque", str(n), f"Album {n}", series=SeriesInfo("bedetheque", str(source_id), series, extra=extra), volume=volume, credits=credits,
                     url=f"https://www.bedetheque.com/BD-{series}-{n}.html", extra={"auteur_ids": {"Lepage, Emmanuel": 416}})


def library_with_lepage(lib):
    """Lepage of the fixture: Muchacho (site series 9206) with tome 1 owned and tome 2 missing, Névé (350) complete, Ar-Men (58153) known only by its albums
    (its page was not read). Nothing of Aire Libre, nor of the rest."""
    lib.add_series(SeriesInfo("bedetheque", "9206", "Muchacho", extra={"albums": [{"source_id": "1", "volume": 1, "title": "T1"}, {"source_id": "2", "volume": 2, "title": "T2"}]}))
    lib.add_series(SeriesInfo("bedetheque", "350", "Névé", extra={"albums": [{"source_id": "3", "volume": 1, "title": "T1"}]}))
    ids = [lib.add_album(album(1, "Muchacho", 9206, 1, {"Writer": ["Lepage, Emmanuel"]})), lib.add_album(album(3, "Névé", 350, 1, {"Penciller": ["Lepage, Emmanuel"]})),
           lib.add_album(album(9, "Ar-Men", 58153, 1, {"Writer": ["Lepage, Emmanuel"]}))]
    for n, album_id in enumerate(ids):
        lib.conn.execute("INSERT INTO files(path, md5, size, format, mtime, album_id) VALUES (?, ?, 1, 'cbz', 0, ?)", (f"/c/{n}.cbz", str(n), album_id))
    lib.conn.commit()
    lib.note_author_ids({"Lepage, Emmanuel": 416})
    return lib.conn.execute("SELECT id FROM people WHERE name = 'Lepage, Emmanuel'").fetchone()[0]


# ------------------------------------------------------------------------------------------------ the page
def test_the_page_lists_every_series_with_its_years_roles_language_and_table():
    page = parser.parse_author_page(html())
    assert (page["id"], page["name"], page["url"]) == (416, "Lepage, Emmanuel", URL)
    assert page["roles"] == ["Scénariste", "Dessinateur", "Coloriste"] and page["activity"] == "1987 – 2025" and "FRANCE" in page["born"]
    by = {s["id"]: s for s in page["series"]}
    assert len(by) == 7  # (the rows the page hides behind "show the 29 other series" are in it too: Aire Libre)
    assert (by[58153]["name"], by[58153]["from"], by[58153]["to"], by[58153]["roles"], by[58153]["popular"]) == ("Ar-Men, l'Enfer des enfers", 2017, None, ["Writer", "Penciller", "Colorist"], True)
    assert by[350]["roles"] == ["Penciller"] and by[3168]["roles"] == ["Penciller", "Colorist"] and not by[3168]["popular"]
    assert by[74035]["language"] == "autre" and by[74035]["child_of"] == "Muchacho" and by[9206]["child_of"] is None  # the Portuguese edition hangs under Muchacho
    assert (by[87932]["group"], by[87932]["roles"]) == ("other", ["Préface"])  # a role with no letter is the words the page gives
    assert by[4681]["group"] == "documents" and by[9206]["group"] == "main"


def test_a_page_that_is_not_an_authors_gives_nothing():
    assert parser.parse_author_page("<html><body><h1>Oups</h1>Erreur 404</body></html>") == {}


# ------------------------------------------------------------------------------------------------ what you have of each series
def test_each_series_says_what_you_have_of_it():
    with Library(":memory:") as lib:
        person = library_with_lepage(lib)
        lib.cache_put("bedetheque", "author", authors.address(lib, person), html())
        found = authors.overview(lib, person)
    by = {s["id"]: s for s in found["series"]}
    assert (by[9206]["state"], by[9206]["owned"], by[9206]["missing"]) == ("missing", 1, 1)  # tome 2 of Muchacho
    assert by[350]["state"] == "complete" and by[350]["missing"] == 0
    assert by[58153]["state"] == "unread" and by[58153]["missing"] is None  # in the library, but its page (the list of volumes) was never read
    assert by[3168]["state"] == "absent" and by[3168]["owned"] == 0
    assert found["owned"] == {"Writer": 2, "Penciller": 1}
    assert found["summary"] == {"series": 4, "complete": 1, "missing": 1, "unread": 1, "absent": 1, "volumes_missing": 1}  # the French series of the main table


def test_before_the_page_is_read_there_are_only_your_own_albums():
    with Library(":memory:") as lib:
        person = library_with_lepage(lib)
        found = authors.overview(lib, person)
        assert found["page"] is None and found["can_read"] and found["owned"] == {"Writer": 2, "Penciller": 1}
        lib.add_album(AlbumInfo("bedetheque", "50", "Seul", credits={"Writer": ["Doe, Jane"]}))  # a name no page named: no id, nothing to read
        doe = lib.conn.execute("SELECT id FROM people WHERE name = 'Doe, Jane'").fetchone()[0]
        assert authors.overview(lib, doe)["can_read"] is False and authors.address(lib, doe) is None
        assert authors.overview(lib, 99999) is None


def test_the_address_is_the_one_a_stored_album_page_links_to_and_the_slug_is_only_a_fallback():
    with Library(":memory:") as lib:
        person = library_with_lepage(lib)
        assert authors.address(lib, person) == "https://www.bedetheque.com/auteur-416-BD-Lepage-Emmanuel.html"  # (the made-up slug)
        page = '<a href="http://www.bedetheque.com/auteur-416-BD-Lepage-Emmanuel-le-vrai.html" title="x">Lepage, Emmanuel</a> <small>(Scénario)</small>'
        lib.cache_put("bedetheque", "album", "https://www.bedetheque.com/BD-Muchacho-1.html", page)
        assert authors.address(lib, person) == "https://www.bedetheque.com/auteur-416-BD-Lepage-Emmanuel-le-vrai.html"  # the page's own address, over https
    assert authors._slug("Lepage, Emmanuel (2)") == "Lepage-Emmanuel-2" and authors._slug("Manœuvre, Philippe") != "" and authors._slug("Rossi, Léa") == "Rossi-Lea"


# ------------------------------------------------------------------------------------------------ the command
def with_fake_site(monkeypatch, pages):
    """`bdnex author --read` with a site that serves ``pages`` and records what was asked."""
    asked = []

    def fetch(url):
        asked.append(url)
        return pages[url].encode()

    monkeypatch.setattr("bdnex.importer.registry.create_source", lambda name, library, settings: Bedetheque(library, fetch=fetch, sleep=lambda s: None))
    return asked


def test_read_fetches_the_page_once_and_keeps_it(env, monkeypatch, capsys):
    settings, _, _ = env
    asked = with_fake_site(monkeypatch, {URL: html()})
    with Library.for_settings(settings) as lib:
        person = library_with_lepage(lib)
    assert author_cmd.run(["--id", str(person), "--read"]) == 0
    assert asked == [URL]
    shown = capsys.readouterr().out
    import re

    lines = {m[2]: m[1] for m in (re.match(r"^  (\S.*?)\s{2,}(.+?)  \(", s) for s in shown.splitlines()) if m}  # {series: the state the line says}
    assert lines == {"Muchacho": "missing 1", "Névé": "complete", "Ar-Men, l'Enfer des enfers": "volumes not read yet", "Aire Libre": "not in your library"}  # (the other editions: --all)
    assert "4 main series: 1 complete, 1 missing volumes (1 in all), 1 to read, 1 not in your library" in shown
    assert author_cmd.run(["--id", str(person), "--read"]) == 0 and asked == [URL]  # the page is kept: no second request
    assert author_cmd.run(["--id", str(person), "--refresh"]) == 0 and asked == [URL, URL]  # unless asked again


def test_json_is_the_same_overview_the_page_gets(env, monkeypatch, capsys):
    settings, _, _ = env
    with_fake_site(monkeypatch, {URL: html()})
    with Library.for_settings(settings) as lib:
        person = library_with_lepage(lib)
    author_cmd.run(["--id", str(person), "--read"])
    capsys.readouterr()
    assert author_cmd.run(["--id", str(person), "--json"]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["summary"]["series"] == 4 and {s["state"] for s in printed["series"]} == {"missing", "complete", "unread", "absent"}


def test_a_page_the_site_does_not_serve_leaves_nothing_behind(env, monkeypatch, capsys):
    settings, _, _ = env
    with_fake_site(monkeypatch, {URL: "<html><body>Erreur 404</body></html>"})
    with Library.for_settings(settings) as lib:
        person = library_with_lepage(lib)
    assert author_cmd.run(["--id", str(person), "--read"]) == 1
    assert "is not an author's page" in capsys.readouterr().err
    with Library.for_settings(settings, readonly=True) as lib:
        assert lib.cache_get("bedetheque", "author", URL) is None and authors.stored_page(lib, person) is None


def test_a_name_picks_the_person_and_an_unknown_one_is_refused(env, capsys):
    settings, _, _ = env
    with Library.for_settings(settings) as lib:
        library_with_lepage(lib)
    assert author_cmd.run(["lepage"]) == 0 and "site id 416" in capsys.readouterr().out
    assert author_cmd.run(["nobody"]) == 2 and "no author fits" in capsys.readouterr().err
    assert author_cmd.run(["--id", "99999"]) == 2


# ------------------------------------------------------------------------------------------------ the web page's endpoints
def test_the_endpoint_serves_the_overview_and_the_album_names_its_people(env):
    settings, _, _ = env
    with Library.for_settings(settings) as lib:
        person = library_with_lepage(lib)
        lib.cache_put("bedetheque", "author", authors.address(lib, person), html())
        album_id = lib.conn.execute("SELECT id FROM albums WHERE source_id = '1'").fetchone()[0]
    web = client(settings)
    got = web.get(f"/api/people/{person}/author").json()
    assert got["name"] == "Lepage, Emmanuel" and got["summary"]["series"] == 4 and len(got["series"]) == 7
    assert web.get("/api/people/99999/author").status_code == 404
    assert web.get(f"/api/albums/{album_id}").json()["people"] == {"Lepage, Emmanuel": {"id": person, "site": 416}}  # a credit opens its author
    assert web.get("/api/people").json()["items"][0]["bedetheque_id"] == 416


def test_the_task_that_reads_the_page_takes_a_person_and_nothing_else(env):
    settings, _, _ = env
    from bdnex.api import jobs

    spec = jobs.SPECS["author-read"]
    _, argv = spec.build({"person": 12, "refresh": True}, settings)
    assert argv == ["--id", "12", "--read", "--refresh"] and spec.lane == "site"  # the site's lane: it reaches the page fetcher
    for bad in (None, "12", "1; rm", 0, -3, True, 1.5):
        with pytest.raises(jobs.JobError):
            spec.build({"person": bad}, settings)


# ------------------------------------------------------------------------------------------------ one-shots and series you have no row for
AIRE_LIBRE = "https://www.bedetheque.com/serie-3168-BD-Aire-Libre.html"
AIRE_PAGE = ('<html><body><h1>Aire Libre</h1><a href="https://www.bedetheque.com/BD-Aire-Libre-Tome-1-Un-titre-111.html">1</a> '
             '<a href="https://www.bedetheque.com/BD-Aire-Libre-Tome-2-Autre-222.html">2</a></body></html>')


def with_a_oneshot(lib, person):
    """An album of Lepage with no volume number: the importer gives it no series, but its stored page links to the series on the site (Aire Libre, 3168)."""
    one = AlbumInfo("bedetheque", "111", "Un titre", credits={"Writer": ["Lepage, Emmanuel"]}, url="https://www.bedetheque.com/BD-Aire-Libre-Tome-1-Un-titre-111.html")
    album_id = lib.add_album(one)
    lib.conn.execute("INSERT INTO files(path, md5, size, format, mtime, album_id) VALUES ('/c/one.cbz', 'z', 1, 'cbz', 0, ?)", (album_id,))
    lib.conn.commit()
    lib.cache_put("bedetheque", "album", one.url, f'<a href="{AIRE_LIBRE}">Aire Libre</a>')
    return album_id


def test_a_one_shot_you_have_is_not_shown_as_missing():
    with Library(":memory:") as lib:
        person = library_with_lepage(lib)
        with_a_oneshot(lib, person)
        lib.cache_put("bedetheque", "author", authors.address(lib, person), html())
        found = authors.overview(lib, person)
    row = {s["id"]: s for s in found["series"]}[3168]
    assert (row["state"], row["owned"], row["missing"], row["oneshot"]) == ("complete", 1, 0, True)  # (it said "not in your library" before)
    assert found["summary"]["absent"] == 0 and found["summary"]["complete"] == 2


def test_the_albums_of_other_authors_are_not_looked_at():
    with Library(":memory:") as lib:
        person = library_with_lepage(lib)
        other = AlbumInfo("bedetheque", "5", "Autre", credits={"Writer": ["Doe, Jane"]}, url="https://www.bedetheque.com/BD-Autre-5.html")
        album_id = lib.add_album(other)
        lib.conn.execute("INSERT INTO files(path, md5, size, format, mtime, album_id) VALUES ('/c/x.cbz', 'y', 1, 'cbz', 0, ?)", (album_id,))
        lib.cache_put("bedetheque", "album", other.url, f'<a href="{AIRE_LIBRE}">x</a>')
        assert authors.alone(lib, person) == {}


def test_the_volumes_of_a_series_come_from_its_stored_page_with_what_you_have():
    with Library(":memory:") as lib:
        person = library_with_lepage(lib)
        with_a_oneshot(lib, person)
        assert authors.series_volumes(lib, AIRE_LIBRE) is None  # the page was never read
        lib.cache_put("bedetheque", "series", AIRE_LIBRE, AIRE_PAGE)
        volumes = authors.series_volumes(lib, AIRE_LIBRE)
    assert [(v["volume"], v["owned"], v["wanted"]) for v in volumes] == [(1, True, False), (2, False, False)]
    assert volumes[1]["url"].endswith("Autre-222.html") and volumes[0]["album_id"] is not None and volumes[1]["album_id"] is None


def test_a_wished_volume_is_marked_and_the_volumes_come_in_order():
    from bdnex import wishlist

    page = ('<a href="https://www.bedetheque.com/BD-Aire-Libre-Hors-serie-444.html">special</a>'
            '<a href="https://www.bedetheque.com/BD-Aire-Libre-Carnet-555.html">carnet</a>'
            '<a href="https://www.bedetheque.com/BD-Aire-Libre-Tome-0-Zero-000.html">0</a>'
            '<a href="https://www.bedetheque.com/BD-Aire-Libre-Tome-3-C-333.html">3</a><a href="https://www.bedetheque.com/BD-Aire-Libre-Tome-1-Un-titre-111.html">1</a>'
            '<a href="https://www.bedetheque.com/BD-Aire-Libre-Tome-2-Autre-222.html">2</a>')
    with Library(":memory:") as lib:
        person = library_with_lepage(lib)
        with_a_oneshot(lib, person)
        lib.cache_put("bedetheque", "series", AIRE_LIBRE, page)
        wished = lib.add_album(AlbumInfo("bedetheque", "222", "Autre", url="https://www.bedetheque.com/BD-Aire-Libre-Tome-2-Autre-222.html"))
        lib.set_attr("album", wished, wishlist.MARK, "2026-01-01")
        volumes = authors.series_volumes(lib, AIRE_LIBRE)
    assert [(v["volume"], v["owned"], v["wanted"]) for v in volumes] == [(0, False, False), (1, True, False), (2, False, True), (3, False, False), (None, False, False), (None, False, False)]
    assert [v["title"] for v in volumes[4:]] == ["Carnet", "Hors serie"]  # a page's order is not the volumes': specials last, by title


def test_series_read_fetches_only_a_series_of_the_authors_page(env, monkeypatch, capsys):
    settings, _, _ = env
    asked = with_fake_site(monkeypatch, {URL: html(), AIRE_LIBRE: AIRE_PAGE})
    with Library.for_settings(settings) as lib:
        person = library_with_lepage(lib)
    assert author_cmd.run(["--id", str(person), "--read", "--series", "3168"]) == 1  # the author's own page is not stored yet: nothing says where it is
    assert asked == [] and "read their page first" in capsys.readouterr().err
    assert author_cmd.run(["--id", str(person), "--read"]) == 0
    assert author_cmd.run(["--id", str(person), "--read", "--series", "999"]) == 1 and asked == [URL]  # not on the page: no request
    assert author_cmd.run(["--id", str(person), "--read", "--series", "3168"]) == 0 and asked == [URL, AIRE_LIBRE]
    with Library.for_settings(settings, readonly=True) as lib:
        assert len(authors.series_volumes(lib, AIRE_LIBRE)) == 2
        assert lib.conn.execute("SELECT COUNT(*) FROM series WHERE source_id = '3168'").fetchone()[0] == 0  # kept as a page only: no series made


def test_the_series_endpoint_and_task(env):
    settings, _, _ = env
    with Library.for_settings(settings) as lib:
        person = library_with_lepage(lib)
        lib.cache_put("bedetheque", "author", authors.address(lib, person), html())
    web = client(settings)
    got = web.get(f"/api/people/{person}/author/series/3168").json()
    assert got["volumes"] is None and got["name"] == "Aire Libre"  # not read yet
    assert web.get(f"/api/people/{person}/author/series/1").status_code == 404  # not a series of this author's page
    with Library.for_settings(settings) as lib:
        lib.cache_put("bedetheque", "series", got["url"], AIRE_PAGE)
    assert len(web.get(f"/api/people/{person}/author/series/3168").json()["volumes"]) == 2
    from bdnex.api import jobs

    _, argv = jobs.SPECS["author-read"].build({"person": person, "series": 3168}, settings)
    assert argv == ["--id", str(person), "--read", "--series", "3168"]
    for bad in ("3168", 0, True, -1):
        with pytest.raises(jobs.JobError):
            jobs.SPECS["author-read"].build({"person": person, "series": bad}, settings)
