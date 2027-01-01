"""Install the copyable Amazon plugin and give it invented HTTP responses."""
import shutil
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
import requests

from bdnex.config import build_settings
from bdnex.importer import registry
from bdnex.importer.plugin import Site
from bdnex.importer.source import SourceError

EXAMPLE = Path(__file__).parents[2] / "examples" / "plugins" / "amazon.py"
URL = "https://www.amazon.fr/dp/B000000001"
SECOND = "https://www.amazon.fr/dp/B000000002"
CAPTCHA = b'<form action="/errors/validateCaptcha"><input id="captchacharacters"></form>'
BOOK = b"""
<title>Connexion with the Moon</title>
<h1 id="productTitle">A Paper Moon</h1><input name="ASIN" value="B000000001">
<div id="bylineInfo"><span class="author"><a>Kim Example</a>
<span class="contribution">(Autor/in, Dessins / Consultant)</span></span></div>
<div id="seriesBulletWidget_feature_div">Livre 1 sur 2 : <a href="/gp/product/B000000099?ref=example">Paper Moons</a></div>
<div id="detailBullets_feature_div"><ul>
<li><span class="a-text-bold">Publisher:</span> Example Press (12 March 2024)</li>
<li><span class="a-text-bold">Print length:</span> 96 pages</li>
<li><span class="a-text-bold">ISBN-13:</span> 978-0000000000</li>
<li><span class="a-text-bold">Language:</span> French</li></ul></div>
<span id="productSubtitle">Format Kindle</span>
<div id="bookDescription_feature_div"><div class="a-expander-content">A trip to the moon.</div></div>
<img id="landingImage" data-a-dynamic-image='{"https://example.invalid/s.jpg":[80,100],"https://example.invalid/l.jpg":[800,1000]}'>
"""
SPARSE = b'<h1 id="ebooksProductTitle">A Paper Moon</h1>'
SEARCH = b"""
<div id="search"><div class="s-main-slot">
<article data-component-type="s-search-result" data-asin="B000000001">
<h2>A Paper Moon</h2><a href="/s?field-author=Kim+Example">Kim Example</a>
<span itemprop="publisher">Example Press</span><span class="a-color-secondary">12 March 2024</span>
</article><article data-component-type="s-search-result" data-asin="B000000002"><h2>Second Moon</h2></article>
<article data-component-type="s-search-result" data-asin=""><h2>Unusable result</h2></article>
</div></div>
"""


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    folder = tmp_path / "plugins"
    folder.mkdir()
    shutil.copy(EXAMPLE, folder)
    monkeypatch.setattr(registry, "plugins_folder", lambda: folder)
    settings = build_settings({"config_version": 2, "collection_path": str(tmp_path), "library": str(tmp_path / "lib.sqlite")})[0]
    source = registry.address_sources(settings)["amazon"]
    monkeypatch.setitem(source.book.__globals__, "SESSION", requests.Session())
    # Only the clock in the plugin moves. All HTTP is faked at the session boundary.
    clock = [100.0]
    monkeypatch.setitem(source.book.__globals__, "time", type("Clock", (), {
        "monotonic": staticmethod(lambda: clock[0]),
        "sleep": staticmethod(lambda delay: clock.__setitem__(0, clock[0] + delay)),
    }))
    return source, source.book.__globals__["SESSION"], clock


def serve(monkeypatch, plugin, *answers):
    _, session, clock = plugin
    calls = []
    replies = iter(answers)

    def get(url, **kwargs):
        calls.append((url, clock[0]))
        assert not kwargs["allow_redirects"] and kwargs["stream"]
        body = next(replies)
        response = requests.Response()
        response.status_code, response._content = (200, body) if isinstance(body, bytes) else body
        response._content_consumed = True
        if response.status_code == 302:
            response.headers["Location"] = response._content.decode()
        if "/dp/2203001011" in url:
            session.cookies.set("session-id", "test", domain=".amazon.fr")
        return response

    monkeypatch.setattr(session, "get", get)
    return calls


def test_product_identity_fields_cache_and_proposal(monkeypatch, plugin):
    source, _, _ = plugin
    calls = serve(monkeypatch, plugin, BOOK)
    assert isinstance(source, Site)
    link = "http://amazon.fr/some-title/gp/product/b000000001?ref=example"
    assert source.claims(link) and source.claims("asin:b000000001")
    assert not source.claims("https://amazon.fr.example.invalid/dp/B000000001")
    assert not source.claims("2203001011")  # The general link input also accepts Bédéthèque numbers.
    info = source.album(link, "one.cbz")
    assert (info.source, info.source_id, info.url) == ("amazon", "www.amazon.fr-B000000001", URL)
    assert (info.title, info.volume, info.series.name) == ("A Paper Moon", 1, "Paper Moons")
    assert info.series.source_id == "https://www.amazon.fr/dp/B000000099"
    assert (info.publisher, info.year, info.month, info.day) == ("Example Press", 2024, 3, 12)
    assert (info.pages, info.isbn, info.language) == (96, "9780000000000", "fr")
    assert info.credits == {"Writer": ["Kim Example"], "Penciller": ["Kim Example"]}
    assert info.extra["other_roles"] == {"consultant": ["Kim Example"]}
    assert info.extra["format"] == "Kindle" and info.extra["details"]["publisher"] == "Example Press (12 March 2024)"
    assert info.summary == "A trip to the moon." and info.cover_url == "https://example.invalid/l.jpg"
    assert source.book("B000000001").source_id == info.source_id
    plan = source.propose("asin:B000000001", ["one.cbz"])
    assert plan.rows["one.cbz"].id == URL
    assert source.store.get(URL) == BOOK
    assert [url for url, _ in calls] == [URL]


def test_series_proposal_and_same_product_redirect(monkeypatch, plugin):
    source, _, _ = plugin
    book = BOOK + b'<ol id="series-list"><li>Book 2 <a href="/dp/B000000002">Second Moon</a></li></ol>'
    redirected = URL + "?ref=example"
    calls = serve(monkeypatch, plugin, (302, redirected.encode()), book)
    plan = source.propose(URL, ["Moon - T01.cbz", "Moon - T02.cbz", "Moon - T03.cbz"])
    assert {path: offer.id for path, offer in plan.rows.items()} == {"Moon - T01.cbz": URL, "Moon - T02.cbz": SECOND}
    assert [url for url, _ in calls] == [URL, redirected]
    assert calls[1][1] - calls[0][1] >= 5


def test_missing_or_unusable_optional_fields(monkeypatch, plugin):
    source, _, _ = plugin
    body = SPARSE + b"""
    <img id="landingImage" data-a-dynamic-image='[true]' src="https://example.invalid/cover.jpg">
    <div id="seriesBulletWidget">Part of: <a href="https://[">Unusable link</a></div>
    <div id="detailBullets_feature_div"><li><b class="a-text-bold">Publication date:</b> 2024-03-00</li></div>
    """
    serve(monkeypatch, plugin, body)
    info = source.book("asin:B000000001")
    assert info.title == "A Paper Moon"
    assert (info.series, info.volume, info.publisher, info.isbn, info.language) == (None,) * 5
    assert (info.year, info.month, info.day) == (2024, 3, None)
    assert not info.credits and info.cover_url == "https://example.invalid/cover.jpg"


@pytest.mark.parametrize(("reply", "error"), [
    (CAPTCHA + BOOK, "CAPTCHA"),
    (b"<title>Amazon Sign-In</title>", "sign-in"),
    (b"<p>Continue shopping</p>", "refused"),
    (b'<h1 id="productTitle">A toaster</h1>', "readable book"),
    (BOOK.replace(b'value="B000000001"', b'value="B000000002"'), "different product"),
    ((302, b"/ap/signin"), "redirected away"),
    ((302, SECOND.encode()), "redirected away"),
    ((429, b""), "HTTP 429"),
])
def test_bad_product_is_neither_cached_nor_retried(monkeypatch, plugin, reply, error):
    source, _, _ = plugin
    calls = serve(monkeypatch, plugin, reply)
    with pytest.raises(SourceError, match=error):
        source.book(URL)
    assert [url for url, _ in calls] == [URL]
    assert source.store.get(URL) is None


def test_first_search_opens_a_session_and_cache_skips_the_network(monkeypatch, plugin):
    source, session, _ = plugin
    calls = serve(monkeypatch, plugin, SPARSE, SEARCH)
    hits = source.search("paper & moon")
    assert [(hit.address, hit.label, hit.detail) for hit in hits] == [
        (URL, "A Paper Moon", "Kim Example · Example Press · 2024"),
        (SECOND, "Second Moon", ""),
    ]
    assert urlsplit(calls[0][0]).path == "/dp/2203001011"
    assert parse_qs(urlsplit(calls[1][0]).query) == {"k": ["paper & moon"], "i": ["stripbooks"]}
    assert calls[1][1] - calls[0][1] >= 5
    session.cookies.clear()
    assert source.search("paper & moon") == hits
    assert source.store.get(calls[1][0]) == SEARCH and len(calls) == 2


def test_search_stops_on_a_refused_session_open(monkeypatch, plugin):
    source, _, _ = plugin
    calls = serve(monkeypatch, plugin, CAPTCHA)
    with pytest.raises(SourceError, match="CAPTCHA"):
        source.search("moon")
    assert len(calls) == 1
    assert source.store.get(calls[0][0]) is None


@pytest.mark.parametrize(("reply", "error"), [
    (CAPTCHA + SEARCH, "CAPTCHA"),
    (b'<div class="s-main-slot">Unexpected response</div>', "no readable result list"),
    (b'<div id="search"><div class="s-no-results">No results</div></div>', None),
])
def test_search_distinguishes_empty_results_from_invalid_pages(monkeypatch, plugin, reply, error):
    source, session, _ = plugin
    session.cookies.set("session-id", "test", domain=".amazon.fr")
    calls = serve(monkeypatch, plugin, reply)
    if error:
        with pytest.raises(SourceError, match=error):
            source.search("moon")
    else:
        assert source.search("moon") == []
    assert len(calls) == 1
    assert source.store.get(calls[0][0]) == (None if error else reply)


def test_product_identity_checks_page_metadata_without_an_asin_input(monkeypatch, plugin):
    source, _, _ = plugin
    for metadata in (
        b'<link rel="canonical" href="/dp/B000000002?ref=example">',
        b'<meta property="og:url" content="https://www.amazon.fr/dp/B000000002">',
    ):
        serve(monkeypatch, plugin, SPARSE + metadata)
        with pytest.raises(SourceError, match="different product"):
            source.book(URL)
        assert source.store.get(URL) is None
    serve(monkeypatch, plugin, SPARSE + b'<link rel="canonical" href="/title/gp/product/B000000001">')
    assert source.book(URL).source_id == "www.amazon.fr-B000000001"


def test_series_proposal_keeps_the_opened_product_for_its_own_volume(monkeypatch, plugin):
    source, _, _ = plugin
    page = BOOK + b"""
    <ol id="series-list">
    <li>Book 1 <a href="/dp/B000000003">Other edition of A Paper Moon</a></li>
    <li>Book 2 <a href="/dp/B000000002">Second Moon</a></li>
    </ol>
    """
    serve(monkeypatch, plugin, page)
    plan = source.propose(URL, ["Moon - T01.cbz", "Moon - T02.cbz"])
    assert plan.rows["Moon - T01.cbz"].id == URL
    assert plan.rows["Moon - T02.cbz"].id == SECOND


def test_series_identity_keeps_the_search_filter(monkeypatch, plugin):
    source, _, _ = plugin

    def page(name):
        return SPARSE + f'<div id="seriesBulletWidget"><a href="/s?rh=p_27%3A{name}&amp;ref=example#{name}">{name}</a></div>'.encode()

    serve(monkeypatch, plugin, page("Moon"), page("Sun"))
    assert [source.book(url).series.source_id for url in (URL, SECOND)] == [
        "https://www.amazon.fr/s?rh=p_27%3AMoon",
        "https://www.amazon.fr/s?rh=p_27%3ASun",
    ]


def test_search_refuses_error_messages_inside_an_empty_search_frame(monkeypatch, plugin):
    source, session, _ = plugin
    session.cookies.set("session-id", "test", domain=".amazon.fr")
    for message in (b"Sorry! Something went wrong!", b"Continue shopping"):
        page = b'<div id="search"><div class="s-main-slot"><div class="s-no-results">' + message + b"</div></div></div>"
        calls = serve(monkeypatch, plugin, page)
        with pytest.raises(SourceError, match="refused"):
            source.search("moon")
        assert len(calls) == 1 and source.store.get(calls[0][0]) is None


def test_search_redirect_preserves_words_and_department(monkeypatch, plugin):
    source, session, _ = plugin
    session.cookies.set("session-id", "test", domain=".amazon.fr")
    for destination in (b"/s?k=toaster", b"/s?k=toaster&i=stripbooks", b"/s?k=moon&i=electronics"):
        calls = serve(monkeypatch, plugin, (302, destination), SEARCH)
        with pytest.raises(SourceError, match="redirected away"):
            source.search("moon")
        assert len(calls) == 1 and source.store.get(calls[0][0]) is None
    calls = serve(monkeypatch, plugin, (302, b"/s?i=stripbooks&ref=example&k=moon"), SEARCH)
    assert source.search("moon")[0].address == URL
    assert len(calls) == 2


def test_kindle_in_a_subtitle_does_not_make_an_accessory_a_book(monkeypatch, plugin):
    source, _, _ = plugin
    page = b'<h1 id="productTitle">A protective case</h1><p id="productSubtitle">Accessory for Kindle</p>'
    serve(monkeypatch, plugin, page)
    with pytest.raises(SourceError, match="readable book"):
        source.book(URL)
    assert source.store.get(URL) is None


def test_print_length_accepts_thousands_separators(monkeypatch, plugin):
    source, _, _ = plugin
    asins = ["B000000001", "B000000002", "B000000003", "B000000004"]
    pages = [BOOK.replace(b"B000000001", asin.encode()).replace(b"96 pages", f"{count} pages".encode())
             for asin, count in zip(asins, ("1,024", "1.024", "1 024", "1\u202f024"))]
    serve(monkeypatch, plugin, *pages)
    assert [source.book(asin).pages for asin in asins] == [1024] * len(asins)


def test_several_authors_keep_their_roles_and_a_kindle_book_needs_no_isbn(monkeypatch, plugin):
    page = b"""<h1 id="productTitle">A Paper Moon</h1><span id="productSubtitle">Kindle Edition</span>
<div id="bylineInfo"><span class="author"><a>Kim Example</a> <span class="contribution">(Auteur), </span></span>
<span class="author"><a>Lou Sample</a> <span class="contribution">(Illustrations)</span></span></div>
<div id="detailBullets_feature_div"><ul><li><span class="a-text-bold">Print length:</span> 96 pages</li></ul></div>"""
    serve(monkeypatch, plugin, page)
    info = plugin[0].book(URL)
    assert info.credits == {"Writer": ["Kim Example"], "Penciller": ["Lou Sample"]} and info.pages == 96


def test_a_site_left_alone_is_not_counted_as_another_failure(monkeypatch, plugin):
    from bdnex import net

    counted = []
    monkeypatch.setattr(net, "_answered", lambda host, ok, *more: counted.append(ok))
    monkeypatch.setattr(plugin[1], "get", lambda *args, **more: (_ for _ in ()).throw(requests.ConnectionError()))
    with pytest.raises(SourceError):
        plugin[0].book(URL)
    monkeypatch.setattr(net, "_wait_turn", lambda host: (_ for _ in ()).throw(net.SiteResting()))
    with pytest.raises(SourceError, match="SiteResting"):
        plugin[0].book(URL)
    assert counted == [False]
