"""What a series page and an album address say: volume numbers, titles, linking by volume."""

import contextlib
import io

import pytest
import yaml

from bdnex.importer.source import Candidate
from bdnex.library import AlbumInfo, Library, SeriesInfo
from bdnex.library import review_batch as batch

FORGE = Candidate("2", "https://www.bedetheque.com/BD-Forge-2.html", "forge", 2)


class FakeSource:
    name = "bedetheque"

    def __init__(self):
        self.asked = []

    def candidates(self, text, limit=5):
        self.asked.append(text)
        return [(FORGE, 91.0)]

    def candidate_for(self, text):
        return FORGE if "Forge" in text or text == "2" else None


@pytest.fixture
def env(tmp_path, monkeypatch, make_cbz):
    db = tmp_path / "lib.sqlite"
    conf = tmp_path / "bdnex.yaml"
    conf.write_text(yaml.safe_dump({"config_version": 2, "library": str(db), "cover": {"check": False}}))
    monkeypatch.setenv("BDNEX_CONFIG", str(conf))
    files = {}
    with Library(db) as lib:
        series = SeriesInfo("bedetheque", "s1", "Nains")
        album = lib.add_album(AlbumInfo("bedetheque", "1", "Redwin", series=series, volume=1, year=2015, url="https://www.bedetheque.com/BD-Nains-Redwin-1.html"))
        other = lib.add_album(AlbumInfo("bedetheque", "2", "Forge", series=series, volume=2, year=2016, url="https://www.bedetheque.com/BD-Nains-Forge-2.html"))
        for name, (filename, target, score) in {"wrong": ("Nains - T05 - Autre.cbz", album, 78.0),
                                                "unconfirmed": ("Nains - T02 - Forge.cbz", other, 82.0)}.items():
            path = make_cbz(filename)
            lib.add_file(path, target)
            lib.log_import(path, "tagged", score, target)
            files[name] = path
        loose = make_cbz("Loose file.cbz")
        lib.add_file(loose, None)
        lib.log_import(loose, "skipped", 55.0)
        files["loose"] = loose
    return db, files


seen_calls: list = []  # the ``keep_both`` of every link the screen asked for


def _linking(monkeypatch, db, release, outcome="switch"):
    """What `import --album --database-only` does to the library, on its own connection (it runs in a thread), held until
    ``release`` is set so that the test can look at the table while the link is being made."""
    from bdnex.ui import verdicts

    def rematch(path, url, keep_both=False, verbosity=0):
        release.wait(5)
        seen_calls.append(keep_both)
        if outcome == "switch" or (outcome == "refuse" and keep_both):
            with Library(db) as lib:
                lib.set_file_album(path, lib.find_album("bedetheque", "2"))
                lib.set_file_fields(path, cover_score=66.0)  # the import compares the cover of the album it chose
        return True

    monkeypatch.setattr(verdicts, "rematch", rematch)


def test_the_batch_is_in_folder_order_so_a_series_sits_together():
    from bdnex.library.review_batch import Row

    rows = [Row("/a/b/x.cbz", "b", None, None, None, None, None, "ok"), Row("/a/a/y.cbz", "a", None, None, None, None, None, "wrong")]
    rows.sort(key=lambda row: (row.folder.casefold(), row.path))
    assert [row.folder for row in rows] == ["a", "b"]


class Catalogue(FakeSource):
    """A source that can list its albums, like the real one."""

    def __init__(self, names):
        super().__init__()
        self.items = [Candidate(str(i), f"https://www.bedetheque.com/BD-{name.replace(' ', '-')}-{i}.html", name, i)
                      for i, name in enumerate(names)]

    def catalogue(self):
        return self.items


def test_an_album_whose_page_has_no_tome_line_takes_its_tome_from_the_address():
    from bdnex.importer.bedetheque import parser

    fields = {"album_url": "https://www.bedetheque.com/BD-Rantanplan-Tome-16B6-Le-Noel-de-Rantanplan-10846.html",
              "Titre": "Rantanplan", "Série": "Rantanplan", "Identifiant": "10846"}
    info = parser.build_album_info(fields)
    assert info.series is not None and info.series.name == "Rantanplan" and info.alternate_number == "16B6" and info.volume is None
    plain = parser.build_album_info({**fields, "album_url": fields["album_url"].replace("16B6", "7")})
    assert plain.volume == 7


def test_an_integrale_is_known_from_the_address_when_the_page_has_no_tome_line():
    from bdnex.importer.bedetheque import parser

    fields = {"album_url": "https://www.bedetheque.com/BD-Chats-du-Louvre-INT-347340.html", "Titre": "Les chats du Louvre",
              "Série": "Chats du Louvre", "Identifiant": "347340"}
    info = parser.build_album_info(fields)
    assert info.alternate_number == "INT" and info.series is not None
    assert parser.build_album_info({**fields, "Série": None}).alternate_number is None  # no series: a one-shot, as before


SERIES_PAGE = "https://www.bedetheque.com/serie-18658-BD-Boys.html"


def test_a_series_page_gives_its_albums_by_volume():
    from bdnex.library import review_batch
    from bdnex.importer.bedetheque import Bedetheque
    from bdnex.importer.bedetheque import parser

    html = ('<html><body>'
            '<a href="https://www.bedetheque.com/BD-Boys-Tome-1-Un-debut-100.html">1</a>'
            '<a href="https://www.bedetheque.com/BD-Boys-Tome-2-La-suite-101.html">2</a></body></html>')
    source = Bedetheque.__new__(Bedetheque)
    source._series_details = {SERIES_PAGE: parser.parse_series_details(html)}
    assert source.series_by_address("https://www.bedetheque.com/BD-Boys-Tome-1-Un-debut-100.html") is None
    assert source.is_series_address(SERIES_PAGE) and not source.is_series_address("https://www.bedetheque.com/BD-Boys-Tome-1-Un-debut-100.html")
    key, name, albums = source.series_by_address(SERIES_PAGE)
    assert (key, name) == ("18658", "Boys") and [a.volume for a in albums] == [1, 2]
    proposal = review_batch.propose_for_series_address(source, SERIES_PAGE, ["/x/Boys T02.cbz", "/x/Boys T07.cbz"])
    assert [c.volume for c in proposal.mapping.values()] == [2] and proposal.total == 2


def test_the_number_and_title_are_read_from_the_pages_sub_title():
    from bs4 import BeautifulSoup

    from bdnex.importer.bedetheque import parser

    def read(html):
        return parser._numbered_title(BeautifulSoup(f'<section><h2 class="bdt-ah-sub">{html}</h2></section>', "lxml"))

    assert read('16<span class="bdt-numa">B6</span>. Le Noël de Rantanplan ') == ("16B6", "Le Noël de Rantanplan")
    assert read('<span class="bdt-numa">INT</span>. DK2 - L\'Intégrale') == ("INT", "DK2 - L'Intégrale")
    assert read('3<span class="bdt-numa"></span>. Toys') == ("3", "Toys")
    # no number at all: the whole sub-title is the album's title (the address of such an album has no tome either)
    assert read('<span class="bdt-numa"></span>Les 40 commandements du jardinage ') == ("", "Les 40 commandements du jardinage")


def test_the_number_of_an_author_miscellany_is_not_a_tome_and_the_title_is_still_read():
    from bdnex.importer.bedetheque import parser

    def page(series, number):
        return (f'<html><body><section class="bdt-ah"><h1><a href="https://www.bedetheque.com/serie-1-BD-x.html">{series}</a></h1>'
                f'<h2 class="bdt-ah-sub">{number}<span class="bdt-numa"></span>. Mœbius</h2></section></body></html>')

    url = "https://www.bedetheque.com/BD-AUT-Giraud-Moebius-Moebius-12345.html"
    fields, _ = parser.parse_album_page(page("(AUT) Giraud / Moebius", "1984"), url)
    info = parser.build_album_info(fields)
    assert info.title == "Mœbius" and info.volume is None and info.series is None  # a one-shot, as before; the title is the album's
    fields, _ = parser.parse_album_page(page("Astérix", "7"), url)
    assert parser.build_album_info(fields).volume == 7  # a normal series still takes its number from the page


def test_an_album_with_no_title_keeps_the_series_name_not_the_sites_tome_n():
    from bdnex.importer.bedetheque import parser

    html = ('<html><body><section class="bdt-ah"><h1><a href="https://www.bedetheque.com/serie-1-BD-x.html">Alice in Borderland</a></h1>'
            '<h2 class="bdt-ah-sub"><span class="bdt-numa"></span>Tome 9</h2></section></body></html>')
    fields, _ = parser.parse_album_page(html, "https://www.bedetheque.com/BD-Alice-in-Borderland-Tome-9-120000.html")
    info = parser.build_album_info(fields)
    assert info.title == "Alice in Borderland" and info.volume == 9 and info.series.name == "Alice in Borderland"


@pytest.mark.parametrize("sub_title,generic", [("Tome 9", True), ("Volume 2", True), ("Intégrale", True), ("Tome 1/2", True), ("Vol. 3", True),
                                                 ("N°3", True), ("1984", False), ("Tome 3 - Les Nains", False), ("Intégrale des nains", False)])
def test_the_sites_filler_titles_are_told_from_real_ones(sub_title, generic):
    from bdnex.importer.bedetheque import parser

    assert bool(parser.GENERIC_TITLE.fullmatch(sub_title)) is generic


def test_a_tome_the_site_writes_with_a_minus_is_the_number_the_address_has():
    from bdnex.importer.bedetheque import parser

    html = ('<html><body><section class="bdt-ah"><h1><a href="https://www.bedetheque.com/serie-1-BD-x.html">Donjon Potron-Minet</a></h1>'
            '<h2 class="bdt-ah-sub">-82<span class="bdt-numa"></span>. Survivre aujourd\'hui</h2></section></body></html>')
    fields, _ = parser.parse_album_page(html, "https://www.bedetheque.com/BD-Donjon-Potron-Minet-Tome-82-Survivre-aujourd-hui-437533.html")
    info = parser.build_album_info(fields)
    assert info.volume == 82 and info.alternate_number is None and info.title == "Survivre aujourd'hui"


def test_the_address_does_not_number_an_author_miscellany_nor_give_a_filler_title():
    from bdnex.importer.bedetheque import parser

    def page(series, sub):
        return (f'<html><body><section class="bdt-ah"><h1><a href="https://www.bedetheque.com/serie-1-BD-x.html">{series}</a></h1>'
                f'<h2 class="bdt-ah-sub">{sub}</h2></section></body></html>')

    fields, _ = parser.parse_album_page(page("(AUT) Manara", '<span class="bdt-numa"></span>Le feu aux entrailles'),
                                        "https://www.bedetheque.com/BD-AUT-Manara-Tome-1992-Le-feu-aux-entrailles-35079.html")
    info = parser.build_album_info(fields)
    assert info.volume is None and info.series is None and info.title == "Le feu aux entrailles"
    fields, _ = parser.parse_album_page(page("Bob Morane (10 Intégrale)", '1<span class="bdt-numa"></span>. Integrale 1'),
                                        "https://www.bedetheque.com/BD-Bob-Morane-10-Integrale-Tome-1-Integrale-1-258688.html")
    info = parser.build_album_info(fields)
    assert info.volume == 1 and info.title == "Bob Morane (10 Intégrale)"  # "Integrale 1" is the site's filler: the series name stays the title


def test_a_reparse_removes_a_series_and_a_number_an_older_parser_gave_when_the_page_has_none(tmp_path):
    from bdnex.library import AlbumInfo, Library, SeriesInfo

    with Library(tmp_path / "l.sqlite") as lib:
        wrong = AlbumInfo("bedetheque", "1", "Mœbius", series=SeriesInfo("bedetheque", "s", "(AUT) Giraud"), volume=1984)
        album = lib.add_album(wrong)
        fresh = AlbumInfo("bedetheque", "1", "Mœbius")  # what the page says now: no series, no number
        assert any("volume" in change for change in lib.preview_merge(fresh))
        lib.merge_album(fresh)
        lib.prune_orphan_series()
        now = lib.get_album(album)
        assert now["volume"] is None and now["series"] is None and now["kind"] == "oneshot"
        # a sitemap-only parse (partial) knows less: it must not erase
        lib.add_album(AlbumInfo("bedetheque", "2", "Forge", series=SeriesInfo("bedetheque", "n", "Nains"), volume=2))
        lib.merge_album(AlbumInfo("bedetheque", "2", "Forge", extra={"partial": True}))
        kept = lib.get_album(lib.find_album("bedetheque", "2"))
        assert kept["volume"] == 2 and kept["series"] == "Nains"


def test_a_reparse_drops_the_special_an_older_parser_stored_next_to_a_number(tmp_path):
    from bdnex.library import AlbumInfo, Library, SeriesInfo

    with Library(tmp_path / "l.sqlite") as lib:
        series = SeriesInfo("bedetheque", "d", "Donjon Potron-Minet")
        album = lib.add_album(AlbumInfo("bedetheque", "1", "Survivre aujourd'hui", series=series, volume=82, alternate_number="-82"))
        lib.merge_album(AlbumInfo("bedetheque", "1", "Survivre aujourd'hui", series=series, volume=82))
        now = lib.get_album(album)
        assert now["volume"] == 82 and now["alternate_number"] is None


def test_a_link_from_the_review_screen_asks_no_question(monkeypatch):
    """The screen owns the terminal: a cover question inside the import would wait for ever."""
    from bdnex.ui import import_cmd, verdicts

    seen = []
    monkeypatch.setattr(import_cmd, "run", lambda argv, out=None, configure_logging=True: seen.append(argv) or 0)
    assert verdicts.rematch("/x/a.cbz", "https://x/BD-1.html", verbosity=1)
    assert "--unattended" in seen[0] and "--database-only" in seen[0] and "-v" in seen[0]  # -v: the steps reach the log panel


def test_a_series_page_that_is_not_stored_is_fetched_with_the_real_fetcher(tmp_path, monkeypatch):
    """The screen's own source is offline and read-only: the series page is read apart, with the configured fetcher, and stored."""
    import yaml as _yaml

    import bdnex.importer.bedetheque as plugin
    from bdnex.config import load_config as _load

    conf = tmp_path / "bdnex.yaml"
    conf.write_text(_yaml.safe_dump({"config_version": 2, "library": str(tmp_path / "lib.sqlite"), "bedetheque": {"delay": [0, 0]}}))
    monkeypatch.setenv("BDNEX_CONFIG", str(conf))
    html = '<a href="https://www.bedetheque.com/BD-Boys-Tome-1-Un-debut-100.html">1</a><a href="https://www.bedetheque.com/BD-Boys-Tome-2-La-suite-101.html">2</a>'
    asked = []
    monkeypatch.setattr(plugin, "build_fetcher", lambda settings: (lambda url: asked.append(url) or html.encode()))
    monkeypatch.setattr(plugin, "uses_saved_pages", lambda settings: False, raising=False)
    monkeypatch.setattr("bdnex.importer.bedetheque.bedetheque.uniform", lambda a, b: 0)
    monkeypatch.setattr("time.sleep", lambda s: None)
    monkeypatch.setattr("bdnex.scheduler.polite_pause", lambda s, stopped=None: False)  # (the polite pause of a request)
    with Library(tmp_path / "lib.sqlite"):
        pass
    settings = _load().settings
    key, name, albums = batch.read_series_address(settings, SERIES_PAGE)
    assert (key, name) == ("18658", "Boys") and [a.volume for a in albums] == [1, 2] and asked == [SERIES_PAGE]
    batch.read_series_address(settings, SERIES_PAGE)
    assert asked == [SERIES_PAGE]  # the second time it is in the library


def test_a_series_page_without_the_files_volumes_says_what_each_side_has():
    from bdnex.importer.bedetheque import Bedetheque, parser

    html = '<a href="https://www.bedetheque.com/BD-Fell-2005-INT01-Feral-City-194887.html">intégrale</a>'
    source = Bedetheque.__new__(Bedetheque)
    source._series_details = {"https://www.bedetheque.com/serie-9-BD-Fell.html": parser.parse_series_details(html)}
    with pytest.raises(batch.NoVolumeFound) as err:
        batch.propose_for_series_address(source, "https://www.bedetheque.com/serie-9-BD-Fell.html", ["/x/Fell 02 (2005).cbz", "/x/Fell 03 (2005).cbz"])
    assert "none with a volume number" in str(err.value) and "ask for 2 and 3" in str(err.value)


def test_a_series_page_of_collected_editions_still_lists_its_albums():
    from bdnex.importer.bedetheque import parser

    html = ('<a href="https://www.bedetheque.com/BD-Fell-2005-INT01-Feral-City-194887.html">Feral City</a>'
            '<a href="https://www.bedetheque.com/BD-Batman-Tome-1-X-5.html">another series</a>')
    assert [a["source_id"] for a in parser.parse_series_details(html)["albums"]] == ["5"]  # without the name, the other series wins
    albums = parser.parse_series_details(html, "Fell")["albums"]
    assert [a["source_id"] for a in albums] == ["194887"] and albums[0]["volume"] is None


def test_a_file_the_import_skipped_has_no_record_and_gets_one_with_its_link(tmp_path, make_cbz):
    from bdnex.importer.source import Candidate

    lib = Library(":memory:")
    path = make_cbz("Feuille de chou.cbz")
    assert lib.get_file(path) is None
    row = batch.Row(path, "OneShot/Feuille", None, None, None, 65.0, None, "unmatched", [], None)
    candidate = Candidate("416850", "https://www.bedetheque.com/BD-Feuille-de-chou-INT-Gainsbourg-416850.html", "feuille", None)
    album_id = batch.link_now(lib, row, candidate)
    assert lib.get_file(path)["album_id"] == album_id and row.status == "linked" and row.file_id is not None
    assert lib.get_file(path)["md5"].startswith("unread:")  # not read: a big file on a network disk would take seconds


def test_a_quality_tag_glued_to_the_number_is_not_part_of_it():
    from bdnex.importer.folders import title_and_volume
    from bdnex.importer.matching import volumes_for

    for name, volume in (("Death_Note_-_003lq.cbz", 3), ("Death_Note-035lq.cbz", 35), ("Death_Note_-_010HQ.cbz", 10)):
        path = "/x/Death Note/" + name
        assert title_and_volume(path) == (["death", "note"], volume) and volumes_for(path) == [volume]


def test_files_numbered_past_the_last_volume_are_chapters_and_are_not_linked_by_number():

    albums = [Candidate(str(n), f"https://www.bedetheque.com/BD-Death-Note-Tome-{n}-{n}.html", "dn", n) for n in range(1, 13)]
    paths = [f"/x/Death Note/Death_Note_-_{n:03d}lq.cbz" for n in range(3, 43)]
    guarded = batch.propose_for_series_address(None, "https://www.bedetheque.com/serie-1-BD-Death-Note.html", paths, found=("1", "Death Note", albums))
    assert guarded.mapping == {} and "look like chapters" in guarded.warning  # nothing proposed by number...
    assert len(guarded.albums) == 12  # ...but each file can be given any album of the page by hand
    ok = batch.propose_for_series_address(None, "x", [f"/x/Death Note/Death Note T{n:02d}.cbz" for n in range(1, 13)],
                                          found=("1", "Death Note", albums))
    assert len(ok.mapping) == 12


def test_a_series_page_with_one_unnumbered_album_takes_one_file_even_when_its_name_has_a_number():
    import pytest

    album = Candidate("9", "https://www.bedetheque.com/BD-2001-Night-Stories-9.html", "2001 Night Stories", None)
    found = ("64477", "2001", [album])
    got = batch.propose_for_series_address(None, "https://www.bedetheque.com/serie-64477-BD-2001-5.html", ["/x/2001 Night Stories - 03.cbz"], found=found)
    assert list(got.mapping.values()) == [album]
    with pytest.raises(batch.NoVolumeFound):  # several files cannot all be that one album: the number is what tells them apart
        batch.propose_for_series_address(None, "x", ["/x/A - 01.cbz", "/x/A - 02.cbz"], found=found)


def test_a_one_shot_series_page_gives_its_only_album_to_the_one_file_without_a_volume():
    from bdnex.importer.bedetheque import Bedetheque, parser

    html = '<a href="https://www.bedetheque.com/BD-Scalp-2005-INT01-Scalp-194887.html">Scalp</a>'
    address = "https://www.bedetheque.com/serie-9-BD-Scalp.html"
    source = Bedetheque.__new__(Bedetheque)
    source._series_details = {address: parser.parse_series_details(html, "Scalp")}
    found = batch.propose_for_series_address(source, address, ["/x/Scalp.cbz"])
    assert list(found.mapping) == ["/x/Scalp.cbz"]
    two = batch.propose_for_series_address(source, address, ["/x/Scalp.cbz", "/x/Scalp bis.cbz"])  # two files: which one is it? nothing is chosen for them...
    assert not two.mapping and "asks for no volume" in two.warning and len(two.albums) == 1  # ...but each can be given the album by hand


def test_a_fetch_for_the_review_screen_does_not_reconfigure_the_logging(monkeypatch):
    from bdnex.ui import import_cmd, verdicts

    seen = {}
    monkeypatch.setattr(import_cmd, "run", lambda argv, out=None, configure_logging=True: seen.update(configure=configure_logging) or 0)
    assert verdicts.rematch("/x/a.cbz", "https://www.bedetheque.com/BD-Nains-Forge-2.html") is True
    assert seen["configure"] is False
    calls = []
    monkeypatch.undo()
    monkeypatch.setattr(import_cmd, "setup_logging", lambda verbosity: calls.append(verbosity))
    for configure in (False, True):
        with contextlib.suppress(SystemExit, Exception):
            import_cmd.run(["-n", "/nonexistent/a.cbz"], out=io.StringIO(), configure_logging=configure)
    assert calls == [0]  # only the run that was asked to set the logging up did


def test_volume_numbers_are_said_in_words():
    assert batch.span([1, 2, 3, 4]) == "1 to 4" and batch.span([5, 6]) == "5 and 6" and batch.span([5]) == "5"
    assert batch.span([1, 3, 7, 8, 9]) == "1, 3 and 7 to 9" and batch.span([9, 3, 1, 3]) == "1, 3 and 9"


def _bill_baroud_page():
    from bdnex.importer.bedetheque import Bedetheque, parser

    html = "".join(f'<a href="https://www.bedetheque.com/BD-Bill-Baroud-Tome-{n}-Titre-{n}-{6000 + n}.html">x</a>' for n in range(1, 5))
    html += '<a href="https://www.bedetheque.com/BD-Bill-Baroud-INT-L-edition-integrale-110371.html">x</a>'
    address = "https://www.bedetheque.com/serie-1-BD-Bill-Baroud.html"
    source = Bedetheque.__new__(Bedetheque)
    source._series_details = {address: parser.parse_series_details(html, "Bill-Baroud")}
    return source, address


def test_a_series_page_whose_volumes_none_of_the_files_ask_for_says_so_in_words_and_marks_it():
    source, address = _bill_baroud_page()
    paths = [f"/x/Bill Baroud #{n:03d} - Titre.cbr" for n in range(5, 10)]
    with pytest.raises(batch.NoVolumeFound) as err:
        batch.propose_for_series_address(source, address, paths)
    assert "the page lists volume(s) 1 to 4; these 5 file(s) ask for 5 to 9" in str(err.value) and "does not have" in str(err.value)
    assert err.value.none_matched and err.value.name == "Bill Baroud"  # the screen offers to write them by hand
    chapters = batch.propose_for_series_address(source, address, ["/x/Bill Baroud #001.cbr", *paths])  # some files do find their volume: the chapter guard
    assert chapters.mapping == {} and "chapters" in chapters.warning  # no match by number, the person picks by hand


def _no_volume_fits(paths, **kw):
    raise batch.NoVolumeFound(f"Bill Baroud: the page lists volume(s) 1 to 4; these {len(paths)} file(s) ask for 5 to 7. They look like "
                              "another series than this page's, or one the site does not have.", name="Bill Baroud", none_matched=True)


def comicvine_info(number, title="Feral City"):
    from bdnex.importer import comicvine
    from types import SimpleNamespace as NS
    import datetime

    vol = NS(id=18040, name="Fell", issue_count=9, start_year=2005, publisher=NS(name="Image"), summary=None, description=None,
             site_url="https://comicvine.gamespot.com/fell/4050-18040/")
    issue = NS(id=100 + number, number=str(number), name=title, cover_date=datetime.date(2005, 7, 1), store_date=None, description=None,
               summary=None, image=None, site_url=f"https://comicvine.gamespot.com/fell/4000-{100 + number}/", creators=[])
    return comicvine.album_info(issue, vol)


def comicvine_volume(monkeypatch, number=lambda path: 2):
    """Comic Vine's two steps, answered from memory: the volume (one request: which issue each file is), then each issue. Returns the lists of paths asked."""
    from types import SimpleNamespace as NS

    from bdnex.importer import comicvine

    volumes, issues = [], []

    def volume(settings, text, paths):
        volumes.append(list(paths))
        listed = NS(issues=[NS(id=100 + n, number=str(n), name="Feral City") for n in range(1, 10)])
        return comicvine.VolumeAnswer("Fell", listed, {p: NS(id=100 + number(p), number=str(number(p)), name="Feral City") for p in paths})

    def read(settings, answer, paths, progress=None):
        issues.append(list(paths))
        return comicvine.IssuesAnswer({p: comicvine_info(number(p)) for p in paths})

    monkeypatch.setattr(comicvine, "read_volume", volume)
    monkeypatch.setattr(comicvine, "read_issues", read)
    return volumes, issues


def test_a_file_with_no_number_takes_the_one_unnumbered_album_of_a_series_page_that_also_lists_volumes():
    # Domu: the page lists volumes 1 to 3 and the integral (`INT Domu`); the file is the integral and its name has no number
    import pytest

    volumes = [Candidate(str(4936 + n), f"https://www.bedetheque.com/BD-Domu-Reves-d-enfants-Tome-{n}-{4936 + n}.html", "domu", n) for n in (1, 2, 3)]
    integral = Candidate("2475", "https://www.bedetheque.com/BD-Domu-Reves-d-enfants-INT-Domu-2475.html", "domu", None)
    address = "https://www.bedetheque.com/serie-593-BD-Domu-Reves-d-enfants.html"
    got = batch.propose_for_series_address(None, address, ["/x/Domu - Rêves d'enfants (Katsuhiro Otomo).cbr"], found=("593", "Domu", [*volumes, integral]))
    assert list(got.mapping.values()) == [integral]
    with pytest.raises(batch.NoVolumeFound):  # a file that names a volume the page does not have is not the integral
        batch.propose_for_series_address(None, address, ["/x/Domu - T05.cbr"], found=("593", "Domu", [*volumes, integral]))
    two = batch.propose_for_series_address(None, address, ["/x/Domu a.cbr", "/x/Domu b.cbr"], found=("593", "Domu", [*volumes, integral]))
    assert not two.mapping and len(two.albums) == 4  # two files cannot both be it: nothing is chosen, each can be given any album by hand
    special = Candidate("77", "https://www.bedetheque.com/BD-Domu-Reves-d-enfants-HS-Special-77.html", "domu", None)
    both = batch.propose_for_series_address(None, address, ["/x/Domu.cbr"], found=("593", "Domu", [*volumes, integral, special]))
    assert not both.mapping and len(both.albums) == 5 and "asks for no volume" in both.warning  # an integral AND a special: it cannot tell which, the person picks


def test_a_file_without_a_volume_against_a_page_of_numbered_albums_offers_the_albums_by_hand():
    """Reported: `Jamais: its page lists 2 album(s), with the volumes 1 and 2; the files ask for no volume.` was a dead end. Nothing tells
    the albums apart, so none is chosen for the file, but the person must be able to pick one: the proposal carries both."""
    albums = [Candidate(str(n), f"https://www.bedetheque.com/BD-Jamais-Tome-{n}-{n}.html", "jamais", n) for n in (1, 2)]
    got = batch.propose_for_series_address(None, "https://www.bedetheque.com/serie-5-BD-Jamais.html", ["/x/Jamais.cbz"], found=("5", "Jamais", albums))
    assert got.mapping == {} and got.albums == albums  # (the volumes are said "1 and 2")
    assert "Jamais: its page lists 2 album(s), with the volumes 1 and 2" in got.warning and "Choose the album of each file yourself" in got.warning
