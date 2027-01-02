"""Amazon books for bdnex. Copy this file to the plugins folder beside bdnex.yaml."""
import json
import re
import threading
import time
from calendar import monthrange
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

from bdnex import net
from bdnex.importer.plugin import Book, Site
from bdnex.importer.source import Hit, SourceError
from bdnex.library.models import AlbumInfo, SeriesInfo

SOURCE = "amazon"
ASIN = r"[A-Z0-9]{10}"
HOST = re.compile(r"(?:www\.)?amazon\.(fr|com|de|es|co\.uk|co\.jp)", re.IGNORECASE)
PRODUCT = re.compile(rf"/(?:dp|gp/product|gp/aw/d)/({ASIN})(?:/|$)", re.IGNORECASE)
ROLES = {
    "auteur": "Writer", "author": "Writer", "writer": "Writer", "scénario": "Writer", "scenariste": "Writer",
    "scénariste": "Writer", "dessins": "Penciller", "dessin": "Penciller", "illustrations": "Penciller",
    "illustrateur": "Penciller", "illustration": "Penciller", "illustratrice": "Penciller", "illustrator": "Penciller", "artist": "Penciller",
    "penciller": "Penciller", "couleurs": "Colorist", "coloriste": "Colorist", "colorist": "Colorist",
    "encrage": "Inker", "inker": "Inker", "lettrage": "Letterer", "letterer": "Letterer",
    "couverture": "CoverArtist", "cover artist": "CoverArtist", "éditeur": "Editor", "editor": "Editor",
    "traduction": "Translator", "traducteur": "Translator", "traductrice": "Translator", "translator": "Translator",
    "autor": "Writer", "autor/in": "Writer", "ilustrador": "Penciller", "übersetzer": "Translator",
    "著者": "Writer", "イラスト": "Penciller", "翻訳": "Translator",
}
MONTHS = {
    word: number for number, words in enumerate((
        "jan janvier january enero januar", "feb février february febrero februar", "mar mars march marzo märz",
        "apr avril april abril", "may mai mayo", "jun juin june junio juni", "jul juillet july julio juli",
        "aug août august agosto", "sep sept septembre september septiembre", "oct octobre october octubre oktober",
        "nov novembre november noviembre", "dec déc décembre december diciembre dezember"), 1) for word in words.split()
}
LANGUAGES = {"français": "fr", "french": "fr", "anglais": "en", "english": "en", "deutsch": "de", "german": "de",
             "español": "es", "spanish": "es", "日本語": "ja", "japanese": "ja", "espagnol": "es", "allemand": "de", "japonais": "ja"}
LOCK = threading.Lock()
SESSION = requests.Session()
FIRST_ASIN = "2203001011"  # Product used to open the existing anonymous session.
BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
}
LOCALES = {"fr": "fr-FR,fr;q=0.9,en;q=0.7", "com": "en-US,en;q=0.9", "co.uk": "en-GB,en;q=0.9",
           "de": "de-DE,de;q=0.9,en;q=0.7", "es": "es-ES,es;q=0.9,en;q=0.7", "co.jp": "ja-JP,ja;q=0.9,en;q=0.7"}
LAST_REQUEST = 0.0
BOOK_MARKERS = "#ebooksProductTitle, #bookDescription_feature_div, [id^='rpi-attribute-book_details-']"

def joined(url, link):
    try:
        return urljoin(url, link)
    except ValueError:
        return None

def product_url(text: str | None, tld: str | None = None) -> str | None:
    text = (text or "").strip()
    if tld in LOCALES and (asin := re.fullmatch(rf"(?:asin:)?({ASIN})", text, re.I)):
        return f"https://www.amazon.{tld}/dp/{asin[1].upper()}"
    try:
        url = urlsplit(text)
    except ValueError:
        return None
    if url.scheme in ("http", "https") and (host := HOST.fullmatch(url.netloc)) and (asin := PRODUCT.search(url.path)):
        return f"https://www.amazon.{host[1].lower()}/dp/{asin[1].upper()}"
    return None

def value(node) -> str | None:
    text = node.get_text(" ") if node else ""
    return " ".join(text.replace("\u200e", "").replace("\u200f", "").split()) or None

def page_soup(page: bytes) -> BeautifulSoup:
    soup = BeautifulSoup(page.decode("utf-8", errors="replace"), "html.parser")
    heading = (value(soup.title) or "").casefold()
    if (soup.select_one("#captchacharacters, form[action*='validateCaptcha'], #ap_signin_form, #signInSubmit")
            or re.fullmatch(r"(?:amazon(?:\.[\w.]+)?(?:\s*[:–-]\s*|\s+))?(?:robot check|captcha|sign[- ]in|connexion|access denied)", heading)
            or (not soup.select_one("#productTitle, #ebooksProductTitle, [data-component-type='s-search-result'] h2")
                and re.search(r"sorry! something went wrong!|continue shopping|continuer les achats|"
                              r"enter the characters you see|saisissez les caractères", value(soup) or "", re.I))):
        raise SourceError("Amazon refused the page or asked for a CAPTCHA or sign-in.")
    return soup

def details(soup) -> dict[str, str]:
    result = {}
    for row in soup.select("#detailBullets_feature_div li, #detailBulletsWrapper_feature_div li, #productDetails_detailBullets_sections1 tr, #productDetails_techSpec_section_1 tr"):
        label, text = value(row.select_one("th, .a-text-bold")), value(row)
        if label and text and text.startswith(label):
            result[label.rstrip(": ").casefold()] = text[len(label):].lstrip(": ")
    for row in soup.select("[id^='rpi-attribute-book_details-']"):
        if (key := value(row.select_one(".rpi-attribute-label"))) and (item := value(row.select_one(".rpi-attribute-value"))):
            result.setdefault(key.casefold(), item)
    return result

def publication(text: str | None) -> tuple[int | None, int | None, int | None]:
    text = text or ""
    if iso := re.search(r"\b(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})", text):
        y, m, d = map(int, iso.groups())
    elif year := re.search(r"\b(?:19|20)\d{2}(?!\d)", text):
        y = int(year[0])
        m = next((MONTHS[word] for word in re.findall(r"[^\W\d_]+", text.casefold()) if word in MONTHS), None)
        day = re.search(r"\b\d{1,2}\b", text) if m else None
        d = int(day[0]) if day else None
    else:
        return None, None, None
    if m is None or not 1 <= m <= 12:
        return y, None, None
    if not y or d is None or not 1 <= d <= monthrange(y, m)[1]:
        d = None
    return y, m, d

def cover_url(soup) -> str | None:
    image = soup.select_one("#landingImage, #imgBlkFront, #ebooksImgBlkFront") or {}
    if hires := image.get("data-old-hires"):
        return hires
    try:
        sizes = json.loads(image.get("data-a-dynamic-image", "{}"))
        if isinstance(sizes, dict) and sizes:
            return max(sizes, key=lambda url: sizes[url][0] * sizes[url][1])
    except (ValueError, TypeError, IndexError, KeyError):
        pass
    meta = soup.select_one('meta[property="og:image"]')
    return image.get("src") or (meta.get("content") if meta else None)

def series_data(soup, url: str, title: str) -> tuple[SeriesInfo | None, int | None]:
    line = soup.select_one("#seriesBulletWidget_feature_div, #seriesBulletWidget, #rpi-attribute-book_details-series")
    if not line:
        return None, None
    link = soup.select_one("#rpi-icon-link-book_details-series[href]") or line.select_one("a[href]")
    name = re.sub(r"^(?:(?:livre|book|tome|band|libro)\s+\d+\s*(?:sur|of|von|de)\s+\d+|fait partie de|part of)\s*:\s*", "", value(link) or "", flags=re.I)
    number = re.search(r"(?:livre|book|tome|band|libro)\s+(\d+)\s*(?:sur|of|von|de|:)", value(line) or "", re.I)
    volume = int(number[1]) if number else None
    if not name or not (address := joined(url, link["href"])):
        return None, volume
    parts = urlsplit(address)
    filters = parse_qs(parts.query).get("rh", []) if parts.path == "/s" else []
    address = product_url(address) or parts._replace(query=urlencode({"rh": filters}, doseq=True), fragment="").geturl()
    if volume is None:
        volumes = {int(n) for n in re.findall(r"\b(?:tome|volume|book|band|libro)\s+(\d+)\b", title, re.I)}
        volume = volumes.pop() if len(volumes) == 1 else None
    return SeriesInfo(SOURCE, address, name, url=address), volume

def parse_album(soup, url: str) -> AlbumInfo:
    title = value(soup.select_one("#productTitle, #ebooksProductTitle"))
    asin = url.rsplit("/", 1)[-1]
    if (actual := soup.select_one("input#ASIN, input[name='ASIN']")) and (actual.get("value") or asin).upper() != asin:
        raise SourceError("Amazon returned a different product.")
    for link in soup.select('link[rel~="canonical"][href], meta[property="og:url"][content]'):
        declared = product_url(joined(url, link.get("href") or link.get("content") or ""))
        if declared and declared.rsplit("/", 1)[-1] != asin:
            raise SourceError("Amazon returned a different product.")
    fields = details(soup)

    def get(*labels):
        return next((fields[key] for key in labels if fields.get(key)), None)

    credits, unknown = {}, {}
    for author in soup.select("#bylineInfo .author"):
        name = value(author.select_one("a.a-link-normal, a, .contributorNameID"))
        role = value(author.select_one(".contribution"))
        if not name or not role:
            continue
        words = re.split(r",|/(?!in\b)", role.strip("(), ").casefold())
        for word in filter(None, map(str.strip, words)):
            names = (credits if word in ROLES else unknown).setdefault(ROLES.get(word, word), [])
            if name not in names:
                names.append(name)
    raw_date = get("date de publication", "date de parution", "publication date", "erscheinungstermin", "fecha de publicación", "発売日")
    publisher = get("éditeur", "publisher", "herausgeber", "editorial", "出版社")
    # Amazon sometimes includes the publication date in the publisher entry.
    if (parts := re.fullmatch(r"(.+?)\s*\(([^()]+)\)", publisher or "")) and publication(parts[2])[0]:
        publisher, raw_date = parts[1], raw_date or parts[2]
    year, month, day = publication(raw_date)
    raw_pages = get("nombre de pages", "nombre de pages de l'édition imprimée", "nombre de pages de l’édition imprimée",
                    "pages", "print length", "longueur d'impression", "longueur d’impression", "seitenzahl", "número de páginas", "本の長さ")
    pages = re.search(r"\d+(?:[., ]\d{3}(?!\d))*", raw_pages or "")
    raw_language = get("langue", "language", "sprache", "idioma", "言語")
    format_name = value(soup.select_one("#tmmSwatches .swatchElement.selected .a-button-text, #format, #productSubtitle"))
    if not format_name:
        label = next((span for span in soup.select("#bylineInfo > span.a-color-secondary")
                      if (value(span) or "").rstrip(": ").casefold() == "format"), None)
        format_name = value(label.find_next_sibling("span")) if label else None
    kind = re.search(r"kindle|broché|relié|paperback|hardcover|taschenbuch|gebunden|tapa dura|tapa blanda|単行本", format_name or "", re.I)
    print_format = kind and (kind[0].casefold() != "kindle" or raw_pages)
    if not title or not ((isbn := get("isbn-13", "isbn-10", "isbn")) or print_format or soup.select_one(BOOK_MARKERS)):
        raise SourceError("Amazon did not return a readable book product page.")
    series, volume = series_data(soup, url, title)
    summary = value(soup.select_one("#bookDescription_feature_div .a-expander-content")
                    or soup.select_one("#bookDescription_feature_div, #productDescription"))
    return AlbumInfo(SOURCE, urlsplit(url).netloc + "-" + asin, title, series=series, volume=volume,
                     publisher=publisher, isbn=re.sub(r"[\s-]", "", isbn) if isbn else None, year=year, month=month, day=day,
                     pages=int(re.sub(r"\D", "", pages[0])) if pages else None, language=LANGUAGES.get((raw_language or "").casefold()),
                     summary=summary, cover_url=cover_url(soup), url=url, credits=credits,
                     extra={"asin": asin, "format": kind[0] if kind else None, "format_label": format_name, "details": fields, "other_roles": unknown})

def request_page(url: str) -> bytes:
    global LAST_REQUEST
    host = (origin := urlsplit(url)).netloc
    headers = BROWSER_HEADERS | {"Accept-Language": LOCALES[HOST.fullmatch(host)[1]], "Referer": f"https://{host}/"}
    target = url
    for _ in range(4):  # Same-market redirects of this page only.
        with LOCK:
            time.sleep(max(0, 5 - (time.monotonic() - LAST_REQUEST)))
            try:
                # net.get cannot take a session or restrict redirects.
                net._wait_turn(host)
                with SESSION.get(target, headers=headers, timeout=net.TIMEOUT, stream=True, allow_redirects=False) as response:
                    status = response.status_code
                    net._answered(host, not net._is_failure(status), net._asked_to_wait(response))
                    if status == 200:
                        return net._read(response, net.MAX_BYTES)
                    if not response.is_redirect:
                        raise SourceError(f"Amazon refused the page (HTTP {status}).")
                    target = joined(target, response.headers["Location"])
            except requests.RequestException as err:
                if not isinstance(err, net.SiteResting):  # (then nothing was sent)
                    net._answered(host, False)
                raise SourceError(f"Amazon could not be read ({type(err).__name__}).") from None
            finally:
                LAST_REQUEST = time.monotonic()
        dest = urlsplit(target or "")
        same_page = product_url(target) == url
        if origin.path == dest.path == "/s":
            before, after = (parse_qs(parts.query, keep_blank_values=True) for parts in (origin, dest))
            same_page = all(before.get(key) == after.get(key) for key in ("k", "i"))
        if dest.scheme != "https" or dest.netloc != host or not same_page:
            raise SourceError("Amazon redirected away from the requested page.")
    raise SourceError("Amazon returned too many redirects.")

def search_hits(soup, url: str) -> list[Hit]:
    if not soup.select_one(".s-main-slot, #search .s-result-list, #search .s-no-results"):
        raise SourceError("Amazon did not return a readable search page.")
    hits = []
    for row in soup.select('[data-component-type="s-search-result"][data-asin]'):
        asin, title = row["data-asin"], value(row.select_one("h2"))
        if re.fullmatch(ASIN, asin) and title:
            author = value(row.select_one('[itemprop="author"], a[href*="/e/"], a[href*="/stores/author/"], a[href*="field-author="], .contributorNameID'))
            publisher = value(row.select_one('[itemprop="publisher"], [data-cy="publisher-recipe"]'))
            years = (publication(value(node))[0] for node in row.select('[itemprop="datePublished"], .a-color-secondary, .a-text-bold'))
            year = next((year for year in years if year), None)
            detail = " · ".join(str(part) for part in (author, publisher, year) if part)
            hits.append(Hit(f"https://{urlsplit(url).netloc}/dp/{asin}", title, detail))
    empty = ("no results for", "aucun résultat", "keine ergebnisse", "no hay resultados", "検索結果がありません")
    if not hits and not soup.select_one(".s-no-results, .s-no-results-result") and not any(words in (value(soup) or "").casefold() for words in empty):
        raise SourceError("Amazon search returned no readable result list.")
    return hits


class Amazon(Site):
    name = SOURCE
    title = "Amazon"

    def claims(self, text):
        market = self.options.get("tld", "fr") if (text or "").strip().lower().startswith("asin:") else None
        return product_url(text, market) is not None

    def canonical(self, text):
        if address := product_url(text, self.options.get("tld", "fr")):
            return address
        raise SourceError("Give an Amazon product address or ASIN.")

    def _read(self, url, parse, market=None):
        body = self.store.get(url, self.keep_days)
        if body is not None:
            return parse(page_soup(body), url)
        if market and not any(cookie.name == "session-id" and cookie.domain.lstrip(".") in
                              (f"www.amazon.{market}", f"amazon.{market}") for cookie in SESSION.cookies):
            first = f"https://www.amazon.{market}/dp/{FIRST_ASIN}"
            parse_album(page_soup(request_page(first)), first)
        body = request_page(url)
        result = parse(page_soup(body), url)
        self.store.put(url, body)
        return result

    def book(self, address):
        return self._read(self.canonical(address), parse_album)

    def books(self, address):
        def read(soup, url):
            info = parse_album(soup, url)
            choices = {info.volume: Book(url, info.title, info.volume)} if info.volume is not None else {}
            for row in soup.select("#seriesBulletWidget_feature_div li, #seriesBulletWidget li, #seriesAsinList li, #series-list li"):
                number = re.search(r"(?:livre|book|tome|band|libro)\s+(\d+)", value(row) or "", re.I)
                link = row.select_one("a[href]")
                if number and (volume := int(number[1])) != info.volume and (label := value(link)):
                    if target := product_url(joined(url, link["href"])):
                        choices[volume] = Book(target, label, volume)
            return list(choices.values()) if len(choices) > 1 else None
        return self._read(self.canonical(address), read)

    def search(self, text):
        tld = self.options.get("tld", "fr")
        if tld not in LOCALES:
            raise SourceError("Choose a supported Amazon market.")
        url = f"https://www.amazon.{tld}/s?" + urlencode({"k": text.strip(), "i": "stripbooks"})
        return self._read(url, search_hits, market=tld) if text.strip() else []

def create_addresses(settings):
    return Amazon(settings)
