"""The editions of an album (the original and its reprints): read from the page, stored per file, used for the tags, told apart by the cover."""


import pytest
from bs4 import BeautifulSoup

from bdnex.config import build_settings
from bdnex.importer import covers
from bdnex.importer.bedetheque.parser import parse_editions
from bdnex.library import AlbumInfo, Library, SeriesInfo, editions
from bdnex.library.editions import Ranked

cv2 = pytest.importorskip("cv2")
numpy = pytest.importorskip("numpy")

PAGE = """<section id="editions">
<article class="bdt-edition bdt-edition--detail" id="ed-2521"><div class="bdt-edition-head"><h3><span class="bdt-numa"></span> Tome 1 </h3>
<span class="bdt-badge">EO</span></div><div class="bdt-edition-body"><a class="bdt-ecov" href="https://x/gunnm01.jpg"></a><dl>
<dt>Dépôt légal</dt><dd>03/1995</dd><dt>Éditeur</dt><dd>Glénat</dd><dt>EAN/ISBN</dt><dd>2-7234-1900-2</dd><dt>Planches</dt><dd>216</dd>
<dt>Poids</dt><dd>223 g</dd><dt>Format</dt><dd>Autre format</dd></dl></div></article>
<article class="bdt-edition bdt-edition--detail" id="ed-290587"><div class="bdt-edition-head"><h3>Tome 1 b2016</h3></div>
<div class="bdt-edition-body"><a class="bdt-ecov" href="https://x/Couv_290587.jpg"></a><dl>
<dt>Dépôt légal</dt><dd>10/2016 · parution 19/10/2016</dd><dt>Éditeur</dt><dd>Glénat</dd><dt>EAN/ISBN</dt><dd>978-2-344-01754-8</dd>
<dt>Planches</dt><dd>212</dd><dt>Poids</dt><dd>192 g</dd><dt>Format</dt><dd>Format Manga</dd></dl></div></article></section>"""


def art(seed, size=(600, 900)):
    rng = numpy.random.default_rng(seed)
    width, height = size
    image = numpy.full((height, width, 3), 200, numpy.uint8)
    for _ in range(80):
        color = tuple(int(c) for c in rng.integers(0, 255, 3))
        x, y = int(rng.integers(0, width - 40)), int(rng.integers(0, height - 40))
        cv2.circle(image, (x, y), int(rng.integers(10, 60)), color, -1)
    cv2.putText(image, f"BDNEX {seed}", (40, 100), cv2.FONT_HERSHEY_SIMPLEX, 2, (0, 0, 0), 4)
    return image


def jpeg(image):
    return cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tobytes()


EDITIONS = [{"id": "2521", "label": "Tome 1", "badge": "EO", "cover_url": "https://x/gunnm01.jpg", "date": "03/1995", "publisher": "Glénat",
             "isbn": "2-7234-1900-2", "pages": "216", "weight": "223 g", "format": "Autre format"},
            {"id": "41070", "label": "Tome 1 a2005", "cover_url": "https://x/a.jpg", "date": "11/1995", "printed": "08/2005", "publisher": "Glénat",
             "isbn": "2-7234-1900-2", "pages": "216", "weight": "223 g", "format": "Format Manga"},
            {"id": "290587", "label": "Tome 1 b2016", "cover_url": "https://x/b.jpg", "date": "10/2016 · parution 19/10/2016", "publisher": "Glénat",
             "isbn": "978-2-344-01754-8", "pages": "212", "weight": "192 g", "format": "Format Manga"}]


@pytest.fixture
def env(tmp_path, make_cbz):
    root = tmp_path / "comics"
    root.mkdir()
    settings = build_settings({"config_version": 2, "collection_path": str(root), "library": str(tmp_path / "l.sqlite"),
                               "cover": {"dir": str(tmp_path / "covers")}})[0]
    library = Library.for_settings(settings)
    info = AlbumInfo("bedetheque", "2521", "L'ange rouillé", series=SeriesInfo("bedetheque", "s", "Gunnm"), volume=1, year=1995, pages=216,
                     publisher="Glénat", isbn="2723419002", format="Autre format", cover_url="https://x/gunnm01.jpg", url="https://x/p-2521.html",
                     extra={"editions": EDITIONS})
    album_id = library.add_album(info)
    path = str(root / "Gunnm 1.cbz")
    import shutil
    shutil.copy(make_cbz("Gunnm 1.cbz", pages=5), path)
    library.add_file(path, album_id)
    return settings, library, album_id, path


def test_the_page_gives_every_edition_with_its_own_facts():
    found = parse_editions(BeautifulSoup(PAGE, "lxml"))
    assert [e["id"] for e in found] == ["2521", "290587"]
    original, reprint = found
    assert original["badge"] == "EO" and original["label"] == "Tome 1" and original["cover_url"] == "https://x/gunnm01.jpg"
    assert original["pages"] == "216" and original["weight"] == "223 g" and original["isbn"] == "2-7234-1900-2"
    assert reprint["label"] == "Tome 1 b2016" and "badge" not in reprint and reprint["pages"] == "212" and reprint["cover_url"].endswith("Couv_290587.jpg")


def test_an_album_page_keeps_its_editions_and_a_page_with_none_keeps_nothing():
    from bdnex.importer.bedetheque.parser import parse_album_page

    html = open("test/bedetheque_oneshot_bibliomule.html", encoding="utf-8").read()
    fields, _ = parse_album_page(html, "https://www.bedetheque.com/BD-La-bibliomule-433432.html")
    assert [e["id"] for e in fields["editions"]] == ["433432"] and fields["editions"][0]["badge"] == "EO"
    assert parse_editions(BeautifulSoup("<html></html>", "lxml")) == []


def test_naming_an_edition_uses_the_pages_own_letters():
    assert [editions.name(e) for e in EDITIONS] == ["EO", "a2005", "b2016"]
    assert editions.describe(EDITIONS[1]) == "a2005 · Glénat · 08/2005 · 216 p. · 223 g"
    assert editions.describe(EDITIONS[2]).startswith("b2016 · Glénat · 10/2016 · 212 p.")


def test_the_editions_come_from_the_album_or_from_the_page_already_in_the_cache(env):
    settings, library, album_id, path = env
    assert [e["id"] for e in editions.editions_of(library, library.get_album(album_id))] == ["2521", "41070", "290587"]
    old = library.add_album(AlbumInfo("bedetheque", "9", "Old", series=SeriesInfo("bedetheque", "s2", "Old"), volume=1, url="https://x/old-9.html"))
    assert editions.editions_of(library, library.get_album(old)) == []  # nothing stored, nothing cached
    library.cache_put("bedetheque", "album", "https://x/old-9.html", PAGE.encode())
    assert [e["id"] for e in editions.editions_of(library, library.get_album(old))] == ["2521", "290587"]
    assert editions.editions_of(library, None) == []


def test_an_edition_changes_what_the_file_is_tagged_with_and_not_the_album(env):
    settings, library, album_id, path = env
    album = library.get_album(album_id)
    row = library.get_file(path)
    assert editions.album_for_file(library, row, album)["isbn"] == "2723419002"  # none chosen: the album's own facts
    editions.choose(library, path, "290587")
    row = library.get_file(path)
    tagged = editions.album_for_file(library, row)
    assert (tagged["isbn"], tagged["pages"], tagged["year"], tagged["month"], tagged["day"]) == ("9782344017548", 212, 2016, 10, 19)
    assert tagged["format"] == "Format Manga" and tagged["cover_url"] == "https://x/b.jpg" and tagged["extra"]["edition_info"].startswith("b2016")
    assert library.get_album(album_id)["year"] == 1995 and album["extra"].get("edition_info") is None  # the album itself is not touched


def test_the_choice_is_the_files_so_two_files_of_one_album_can_be_two_editions(env, make_cbz, tmp_path):
    settings, library, album_id, path = env
    other = str(tmp_path / "comics" / "Gunnm 1 EO.cbz")
    import shutil
    shutil.copy(make_cbz("x.cbz", pages=6), other)
    library.add_file(other, album_id)
    editions.choose(library, path, "41070")
    editions.choose(library, other, "2521")
    assert (library.get_file(path)["edition"], library.get_file(other)["edition"]) == ("41070", "2521")
    editions.choose(library, path, None)
    assert library.get_file(path)["edition"] is None and library.get_file(other)["edition"] == "2521"


def test_only_an_edition_of_the_files_own_album_can_be_chosen(env):
    settings, library, album_id, path = env
    with pytest.raises(ValueError, match="no edition 999"):
        editions.choose(library, path, "999")
    with pytest.raises(KeyError):
        editions.choose(library, path + ".none", "2521")
    assert library.get_file(path)["edition"] is None


def test_a_file_linked_to_another_album_loses_its_edition_and_one_kept_on_its_album_keeps_it(env):
    settings, library, album_id, path = env
    editions.choose(library, path, "41070")
    library.set_file_album(path, album_id)  # the same album again: nothing changes
    assert library.get_file(path)["edition"] == "41070"
    library.add_file(path, album_id)  # a re-read of the file keeps it too
    assert library.get_file(path)["edition"] == "41070"
    other = library.add_album(AlbumInfo("bedetheque", "3", "Gunnm 2", series=SeriesInfo("bedetheque", "s", "Gunnm"), volume=2))
    library.set_file_album(path, other)
    assert library.get_file(path)["edition"] is None
    editions.choose(library, path, None)
    library.set_file_album(path, album_id)
    editions.choose(library, path, "41070")
    library.add_file(path, other)  # an import links it elsewhere: the old choice is not carried over
    assert library.get_file(path)["edition"] is None


def test_the_edition_is_searchable_and_the_comicinfo_says_which_one(env):
    from bdnex.organizer import comicinfo

    settings, library, album_id, path = env
    editions.choose(library, path, "41070")
    assert [r["path"] for r in library.query(["edition:41070"], files=True)] == [path]
    assert library.query(["edition:290587"], files=True) == []
    fields = comicinfo.album_to_fields(editions.album_for_file(library, library.get_file(path)))
    assert fields["Notes"].endswith("Édition: a2005 · Glénat · 08/2005 · 216 p. · 223 g") and "ISBN: 2723419002" in fields["Notes"]


# ------------------------------------------------------------------------------------------------------------------------- covers
def test_the_covers_of_the_editions_are_downloaded_once_and_kept_beside_the_albums(env):
    settings, library, album_id, path = env
    album = library.get_album(album_id)
    asked = []

    class Source:
        fetch_errors = (OSError,)

        def fetch_cover(self, url):
            asked.append(url)
            if url.endswith("b.jpg"):
                raise OSError("gone")
            return jpeg(art(len(asked)))

    assert [e["id"] for e in editions.missing_covers(settings, album, EDITIONS)] == ["2521", "41070", "290587"]
    assert editions.download_covers(settings, Source(), album, EDITIONS) == 2  # the one that fails does not stop the rest
    assert [e["id"] for e in editions.missing_covers(settings, album, EDITIONS)] == ["290587"]
    assert editions.download_covers(settings, Source(), album, EDITIONS) == 0 and asked.count("https://x/a.jpg") == 1  # not asked again for what is kept
    assert editions.cover_file(settings, album, EDITIONS[1]).name.startswith("ed-41070")


def test_what_is_not_a_picture_is_not_kept(env):
    settings, library, album_id, path = env

    class Source:
        fetch_errors = (OSError,)

        def fetch_cover(self, url):
            return b"<html>blocked</html>"

    assert editions.download_covers(settings, Source(), library.get_album(album_id), EDITIONS) == 0
    assert len(editions.missing_covers(settings, library.get_album(album_id), EDITIONS)) == 3


def test_the_albums_own_cover_is_the_originals(env):
    settings, library, album_id, path = env
    album = library.get_album(album_id)
    relative = covers.save_cover(settings.cover_path, "bedetheque", "2521", jpeg(art(1)))
    library.set_cover_file(album_id, relative)
    album = library.get_album(album_id)
    assert editions.cover_file(settings, album, EDITIONS[0]).name == "cover.jpg" and editions.cover_file(settings, album, EDITIONS[1]) is None


def test_the_edition_whose_cover_the_file_has_is_the_one_ranked_first(env):
    settings, library, album_id, path = env
    album = library.get_album(album_id)
    for edition, seed in zip(EDITIONS, (1, 2, 3)):
        covers.save_edition_cover(settings.cover_path, "bedetheque", "2521", edition["id"], jpeg(art(seed)))
    ranked = editions.rank(settings, album, EDITIONS, jpeg(art(2)), 212)
    assert [r.edition["id"] for r in ranked][0] == "41070" and ranked[0].score > 40 > ranked[1].score
    assert [r.pages_agree for r in ranked if r.edition["id"] == "290587"] == [True]
    chosen = editions.suggest(ranked)
    assert chosen is not None and chosen.edition["id"] == "41070"


def test_editions_with_no_cover_on_disk_rank_last_and_are_never_suggested(env):
    settings, library, album_id, path = env
    album = library.get_album(album_id)
    covers.save_edition_cover(settings.cover_path, "bedetheque", "2521", "41070", jpeg(art(2)))
    ranked = editions.rank(settings, album, EDITIONS, jpeg(art(2)))
    assert [r.edition["id"] for r in ranked][0] == "41070" and [r.score for r in ranked][1:] == [None, None]
    assert editions.rank(settings, album, EDITIONS, None)[0].score is None  # the file has no readable cover


def test_the_cover_only_suggests_when_it_is_sure():
    def ranked(*scores):
        return [Ranked({"id": str(i)}, score, None) for i, score in enumerate(scores)]

    assert editions.suggest(ranked(50, 3, None)).edition["id"] == "0"
    assert editions.suggest(ranked(50)).edition["id"] == "0"  # the only one that has a cover to compare
    assert editions.suggest(ranked(11.9, 0)) is None  # too weak
    assert editions.suggest(ranked(12.0, 0)).edition["id"] == "0"  # (the boundary)
    assert editions.suggest(ranked(50, 42.5)) is None  # two editions look alike: you choose
    assert editions.suggest(ranked(50, 42)).edition["id"] == "0"  # (the lead's boundary: 8)
    assert editions.suggest(ranked(None, None)) is None and editions.suggest([]) is None


def test_a_suggestion_reads_the_files_first_page_and_changes_nothing(env, make_cbz, tmp_path):
    settings, library, album_id, path = env
    for edition, seed in zip(EDITIONS, (1, 2, 3)):
        covers.save_edition_cover(settings.cover_path, "bedetheque", "2521", edition["id"], jpeg(art(seed)))
    import zipfile

    mine = str(tmp_path / "comics" / "mine.cbz")
    with zipfile.ZipFile(mine, "w") as zf:
        zf.writestr("page000.jpg", jpeg(art(3)))
        zf.writestr("page001.jpg", jpeg(art(9)))
    library.add_file(mine, album_id)
    options, ranked, chosen = editions.suggestion_for(library, settings, library.get_file(mine))
    assert len(options) == 3 and chosen.edition["id"] == "290587" and library.get_file(mine)["edition"] is None
    lone = library.add_album(AlbumInfo("bedetheque", "5", "One", series=SeriesInfo("bedetheque", "s5", "One"), volume=1, extra={"editions": EDITIONS[:1]}))
    other = str(tmp_path / "comics" / "lone.cbz")
    import shutil
    shutil.copy(make_cbz("l.cbz"), other)
    library.add_file(other, lone)
    assert editions.suggestion_for(library, settings, library.get_file(other))[2] is None  # one edition: nothing to choose


def test_a_cover_already_weighed_is_not_weighed_again_but_a_new_picture_is(env, monkeypatch):
    settings, library, album_id, path = env
    album = library.get_album(album_id)
    for edition, seed in zip(EDITIONS, (1, 2, 3)):
        covers.save_edition_cover(settings.cover_path, "bedetheque", "2521", edition["id"], jpeg(art(seed)))
    editions._SCORES.clear()
    calls = []
    real = covers.sift_similarity
    monkeypatch.setattr(covers, "sift_similarity", lambda a, b: (calls.append(1), real(a, b))[1])
    first = editions.rank(settings, album, EDITIONS, jpeg(art(2)))
    assert len(calls) == 3
    again = editions.rank(settings, album, EDITIONS, jpeg(art(2)))
    assert len(calls) == 3 and [r.score for r in again] == [r.score for r in first]
    editions.rank(settings, album, EDITIONS, jpeg(art(3)))  # another file's picture: weighed
    assert len(calls) == 6
    covers.save_edition_cover(settings.cover_path, "bedetheque", "2521", "41070", jpeg(art(5)))  # an edition's cover replaced: weighed again
    editions.rank(settings, album, EDITIONS, jpeg(art(2)))
    assert len(calls) == 7


def test_dates_come_as_the_site_writes_them():
    assert editions._date("03/1995") == (1995, 3, None) and editions._date("10/2016 · parution 19/10/2016") == (2016, 10, 19)
    assert editions._date("1995") == (1995, None, None) and editions._date(None) == (None, None, None) and editions._date("n/a") == (None, None, None)


def test_no_edition_leaves_the_album_as_it_is(env):
    settings, library, album_id, path = env
    album = library.get_album(album_id)
    assert editions.overlay(album, None) is album


def test_a_partial_album_has_no_editions_even_when_a_page_is_cached(env):
    settings, library, album_id, path = env
    partial = library.add_album(AlbumInfo("bedetheque", "8", "Stub", series=SeriesInfo("bedetheque", "s8", "Stub"), volume=1, url="https://x/stub-8.html",
                                          extra={"partial": True}))
    library.cache_put("bedetheque", "album", "https://x/stub-8.html", PAGE.encode())
    assert editions.editions_of(library, library.get_album(partial)) == []


def test_every_edition_is_weighed_however_many_there_are(env):
    settings, library, album_id, path = env
    album = library.get_album(album_id)
    many = [{"id": str(n), "label": f"Tome 1 a{2000 + n}", "cover_url": f"https://x/{n}.jpg"} for n in range(15)]
    for n, edition in enumerate(many):
        covers.save_edition_cover(settings.cover_path, "bedetheque", "2521", edition["id"], jpeg(art(20 + n)))
    ranked = editions.rank(settings, album, many, jpeg(art(34)))
    assert all(r.score is not None for r in ranked) and ranked[0].edition["id"] == "14" and editions.suggest(ranked) is ranked[0]


def test_the_page_count_settles_covers_that_look_alike():
    def ranked(*rows):
        return [Ranked({"id": str(i)}, score, agree) for i, (score, agree) in enumerate(rows)]

    def chosen(*rows):
        found = editions.suggest(ranked(*rows))
        return found and found.edition["id"]

    assert chosen((50, False), (50, True), (3, False)) == "1"
    assert chosen((50, True), (50, True)) is None  # both have the file's pages
    assert chosen((50, False), (50, False)) is None  # neither has
    assert chosen((50, None), (50, True)) is None  # the pages of one are not known: it could be that one
    assert chosen((50, False), (3, True)) == "0"  # the cover comes first: pages only tell apart covers that look alike
    assert chosen((14, False), (11.9, True)) is None  # its cover is too weak to be named, whatever its pages
    assert chosen((14, False), (12.0, True)) == "1"  # (the boundary)
    assert [r.edition["id"] for r in editions.tied(ranked((50, None), (42.1, None), (42, None), (None, None)))] == ["0", "1"]
    assert editions.tied(ranked((11.9, None))) == []


def test_choosing_an_edition_answers_the_flag_that_asked_and_no_other(env):
    settings, library, album_id, path = env
    library.flag_review(path, editions.UNCLEAR + "too alike")
    editions.choose(library, path, None)
    assert library.get_file(path)["review"]  # nothing was chosen: the question stands
    editions.choose(library, path, "41070")
    assert library.get_file(path)["review"] is None
    library.flag_review(path, "another tome")
    editions.choose(library, path, "2521")
    assert library.get_file(path)["review"] == "another tome"

