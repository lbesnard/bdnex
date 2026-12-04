"""The bdgest.com Top 5 pages: the addresses, the reader of a month and of a year, and `bdnex wish top`."""

import io
import os

import pytest

from bdnex.importer import bdgest

HERE = os.path.dirname(__file__)


def read(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as fh:
        return fh.read()


def test_the_addresses_are_built_the_way_the_site_does_and_read_back_in_any_spelling():
    assert bdgest.month_url(2026, 9) == "https://www.bdgest.com/top?DL=09%2F2026"
    assert bdgest.year_url(2026) == "https://www.bdgest.com/top/annuel?annee=2026"
    assert bdgest.year_url(2026, 2) == "https://www.bdgest.com/top/annuel?annee=2026&genre=2"
    assert bdgest.recognise("http://bdgest.com/top?DL=9/2026#sorties") == {"kind": "month", "year": 2026, "month": 9, "url": bdgest.month_url(2026, 9)}
    assert bdgest.recognise("https://www.bdgest.com/top/annuel/?annee=2025&genre=3")["origin"] == 3
    for bad in ("", "https://www.bdgest.com/top", "https://www.bdgest.com/top?DL=13%2F2026", "https://www.bdgest.com/top?DL=x", "https://bdgest.com.evil.io/top?DL=09%2F2026",
                "https://www.bdgest.com/top/annuel?annee=abc", "ftp://www.bdgest.com/top?DL=09%2F2026", "not a url"):
        assert bdgest.recognise(bad) is None, bad
    for call in (lambda: bdgest.month_url(2026, 0), lambda: bdgest.month_url(2008, 1), lambda: bdgest.year_url(2026, 4), lambda: bdgest.year_url(1900)):
        with pytest.raises(ValueError):
            call()


def test_a_month_page_is_read_into_lists_of_albums():
    page = bdgest.parse_month(read("bdgest_top_2026_09.html"))
    assert (page["year"], page["month"], page["voters"]) == (2026, 9, 356) and page["title"] == "Top 5 BD de septembre 2026"
    readers, franco, manga, comics, editorial = page["lists"]
    assert [one["origin"] for one in (readers, franco, manga, comics)] == ["Tout", "Franco-Belge", "Manga", "Comics"]
    assert [i["album_id"] for i in readers["items"]] == ["542587", "541853", "543160", "544018", "541954"] and [i["rank"] for i in readers["items"]] == [1, 2, 3, 4, 5]
    burma = readers["items"][2]
    assert (burma["series"], burma["number"], burma["subtitle"]) == ("Nestor Burma", "14", "Nestor Burma dans l'ïle") and burma["votes"] == 65
    assert burma["url"].endswith("-543160.html") and burma["cover"].startswith("https://www.bedetheque.com/cache/thb_couv/")
    assert manga["items"][0]["label"] == "Fleurs de pierre #5" and manga["items"][0]["votes"] == 7
    assert editorial["id"] == "editorial" and [i["note"] for i in editorial["items"]] == [9.1, 9.0, 9.0, 8.9, 8.5, 8.4]
    assert editorial["items"][2]["label"] == "Face A Face B" and editorial["items"][2]["authors"] is None  # not in the month's long list
    assert editorial["items"][0]["authors"] == "Rabaté" and editorial["items"][0]["votes"] == 62


def test_a_year_page_is_read_podium_and_places_six_to_a_hundred():
    page = bdgest.parse_year(read("bdgest_annuel_2026.html"))
    assert (page["year"], page["voters"], page["votes"], page["origin"]) == (2026, 921, 11852, "Tout")  # "11 852" with a thin space
    items = page["lists"][0]["items"]
    assert [i["rank"] for i in items][:5] == [1, 2, 3, 4, 5] and items[0]["votes"] == 119 and items[0]["authors"] is None
    assert items[-1]["rank"] == 100 and items[-1]["votes"] == 28 and items[-1]["publisher"] == "Soleil Productions" and items[-1]["released"] == "oct."
    assert [i["origin"] for i in items if i["rank"] == 39] == ["Comics"]


def test_a_page_that_is_not_a_top_page_is_refused_not_read_as_empty():
    for page in ("", "<html><body><p>hello</p></body></html>", "<html><body><h1>Just a moment...</h1></body></html>"):
        with pytest.raises(bdgest.NotATopPage):
            bdgest.parse_month(page)
        with pytest.raises(bdgest.NotATopPage):
            bdgest.parse_year(page)
    with pytest.raises(bdgest.NotATopPage):  # a month page is not a year page, and the other way round
        bdgest.parse_year(read("bdgest_top_2026_09.html"))
    with pytest.raises(bdgest.NotATopPage):
        bdgest.parse_month(read("bdgest_annuel_2026.html"))


def test_the_limits_of_a_month_a_year_and_an_origin():
    assert bdgest.month_url(2100, 12).endswith("DL=12%2F2100") and bdgest.year_url(2100).endswith("annee=2100")
    assert bdgest.year_url(2026, 3).endswith("&genre=3") and bdgest.year_url(2026, 0).endswith("annee=2026")
    for call in (lambda: bdgest.month_url(2101, 1), lambda: bdgest.month_url(2026, 13), lambda: bdgest.year_url(2101)):
        with pytest.raises(ValueError):
            call()
    assert bdgest.month_url(2009, 1).endswith("DL=01%2F2009")


def test_the_lists_are_named_by_their_origin():
    page = bdgest.parse_month(read("bdgest_top_2026_09.html"))
    assert [(one["id"], one["label"]) for one in page["lists"]] == [
        ("readers", "Readers' favourites"), ("readers-franco-belge", "Readers' favourites · Franco-Belge"),
        ("readers-manga", "Readers' favourites · Manga"), ("readers-comics", "Readers' favourites · Comics"),
        ("editorial", "En panne d'idée ? Les sorties de septembre chroniquées par la rédaction")]
    assert bdgest.parse_year(read("bdgest_annuel_2026.html"))["lists"][0]["label"] == "Top 100 of the year"


def test_a_year_page_for_one_origin_says_so_and_a_page_without_rank_or_year_still_reads():
    page = read("bdgest_annuel_2026.html").replace('aria-current="page">Tout', 'x>Tout').replace('&amp;genre=1">Franco-Belge', '&amp;genre=1" aria-current="page">Franco-Belge')
    year = bdgest.parse_year(page)
    assert year["origin"] == "Franco-Belge" and year["lists"][0]["label"] == "Top 100 of the year · Franco-Belge"
    bare = read("bdgest_annuel_2026.html").replace("<h1>Top 100 : <em>2026</em></h1>", "<h1>Top 100</h1>").replace('<span class="n g">1</span>', "").replace('<span class="n">2</span>', "")
    got = bdgest.parse_year(bare)
    assert got["year"] is None and [i["rank"] for i in got["lists"][0]["items"]][:3] == [1, 2, 3]  # the order on the page stands in for a missing rank
