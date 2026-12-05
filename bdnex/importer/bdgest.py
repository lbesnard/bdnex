"""The readers' Top 5 of bdgest.com: the albums of a month (``https://www.bdgest.com/top?DL=09%2F2026``) or of a year
(``https://www.bdgest.com/top/annuel?annee=2026``), to put on the wishlist.

* :func:`month_url`, :func:`year_url` build the address; :func:`recognise` reads one back (and refuses anything else: only these two pages are ever
  asked for, so the page cannot be used to make the server fetch an arbitrary address).
* :func:`parse_month`, :func:`parse_year` read a saved page into plain dicts (no network, no library): a page kept in the library is read again
  with them whenever this code improves. A list is ``{"id", "label", "origin", "items"}``; an item is an album of Bédéthèque (``album_id``, ``url``,
  ``label``, ``series``, ``number``, ``subtitle``, ``authors``, ``publisher``, ``origin``, ``released``, ``rank``, ``votes``, ``note``, ``cover``).
* :class:`Bdgest` fetches a page with the fetcher of the ``fetch`` configuration (the one Bédéthèque's pages use) and keeps it compressed in the
  library's page cache (``source_cache``, kind ``bdgest_top``), like every stored page.
"""

from __future__ import annotations

import html as htmllib
import logging
import re
from typing import Callable, Optional
from urllib.parse import parse_qs, quote, urlparse

from bs4 import BeautifulSoup

SOURCE = "bdgest"
KIND = "bdgest_top"
logger = logging.getLogger(__name__)

HOSTS = ("www.bdgest.com", "bdgest.com")
ORIGINS = (0, 1, 2, 3)  # the site's `genre`: all, Franco-Belge, Manga, Comics
FIRST_YEAR = 2009  # the oldest year the site's selector offers
ALBUM_ID = re.compile(r"-(\d+)\.html(?:$|[?#])")


class NotATopPage(ValueError):
    """The page is not a Top 5 page (a challenge page, another page of the site, an empty list)."""


# ---------------------------------------------------------------------------------------------------- addresses
def month_url(year: int, month: int) -> str:
    """``month_url(2026, 9)`` -> ``https://www.bdgest.com/top?DL=09%2F2026`` (the address the site's own arrows use)."""
    if not 1 <= int(month) <= 12 or not FIRST_YEAR <= int(year) <= 2100:
        raise ValueError(f"no month {month}/{year}: months are 1 to 12, years start at {FIRST_YEAR}")
    return f"https://www.bdgest.com/top?DL={quote(f'{int(month):02d}/{int(year)}', safe='')}"


def year_url(year: int, origin: int = 0) -> str:
    """``year_url(2026)`` -> ``https://www.bdgest.com/top/annuel?annee=2026``; ``origin`` is the site's `genre` (1 Franco-Belge, 2 Manga, 3 Comics)."""
    if not FIRST_YEAR <= int(year) <= 2100:
        raise ValueError(f"no year {year}: years start at {FIRST_YEAR}")
    if int(origin) not in ORIGINS:
        raise ValueError(f"no origin {origin}: 0 all, 1 Franco-Belge, 2 Manga, 3 Comics")
    return f"https://www.bdgest.com/top/annuel?annee={int(year)}" + (f"&genre={int(origin)}" if int(origin) else "")


def recognise(text: str) -> Optional[dict]:
    """What an address stands for: ``{"kind": "month", "year", "month", "url"}`` or ``{"kind": "year", "year", "origin", "url"}``; ``None`` for
    anything else (another page, another site). The address is rebuilt, never kept as typed."""
    try:
        parts = urlparse((text or "").strip())
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or (parts.hostname or "").lower() not in HOSTS:
        return None
    query = parse_qs(parts.query)
    path = parts.path.rstrip("/")
    try:
        if path == "/top" and "DL" in query:
            month, year = query["DL"][0].split("/")
            return {"kind": "month", "year": int(year), "month": int(month), "url": month_url(int(year), int(month))}
        if path == "/top/annuel" and "annee" in query:
            origin = int(query.get("genre", ["0"])[0])
            return {"kind": "year", "year": int(query["annee"][0]), "origin": origin, "url": year_url(int(query["annee"][0]), origin)}
    except (ValueError, IndexError):
        return None
    return None


# ---------------------------------------------------------------------------------------------------- reading a page
def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", htmllib.unescape(text or "")).strip()


def _count(text: str, word: str) -> Optional[int]:
    """``356 votants`` / ``11 852 votes`` (a space, a no-break or a thin space between the thousands) -> the number."""
    found = re.search(r"([\d\s  ]+?)\s*" + word, text or "")
    digits = re.sub(r"\D", "", found.group(1)) if found else ""
    return int(digits) if digits else None


def _album_id(href: str) -> Optional[str]:
    found = ALBUM_ID.search(href or "")
    return found.group(1) if found else None


def _title_parts(node) -> tuple[str, Optional[str], Optional[str]]:
    """``Nestor Burma <em>#14</em> <span>Nestor Burma dans l'île</span>`` -> (``Nestor Burma``, ``14``, ``Nestor Burma dans l'île``)."""
    if node is None:
        return "", None, None
    number = node.find("em")
    sub = node.find("span")
    series = _clean("".join(str(s) for s in node.find_all(string=True, recursive=False)))
    return series, (_clean(number.get_text()).lstrip("#") if number else None), (_clean(sub.get_text()) if sub else None)


def _label(series: str, number: Optional[str], subtitle: Optional[str]) -> str:
    base = f"{series} #{number}" if number else series
    return f"{base} · {subtitle}" if subtitle and subtitle != series else base


def _item(link, img, title_node, **more) -> Optional[dict]:
    album_id = _album_id(link.get("href") if link else "")
    if album_id is None:
        return None
    series, number, subtitle = _title_parts(title_node)
    found = {"album_id": album_id, "url": link["href"].split("#")[0], "series": series, "number": number, "subtitle": subtitle,
             "label": _label(series, number, subtitle), "authors": None, "publisher": None, "origin": None, "released": None,
             "rank": None, "votes": None, "note": None, "cover": img.get("src") if img else None}
    found.update({k: v for k, v in more.items() if v is not None})
    return found


def _int(node) -> Optional[int]:
    digits = re.sub(r"\D", "", node.get_text()) if node is not None else ""
    return int(digits) if digits else None


def _credits(small) -> tuple[Optional[str], Optional[str]]:
    """``Pedrosa, Matsumoto · Dupuis`` -> (authors, publisher)."""
    text = _clean(small.get_text()) if small is not None else ""
    if not text:
        return None, None
    authors, _, publisher = text.rpartition(" · ")
    return (authors or None, publisher or None) if authors else (text, None)


def _soup(page: str) -> BeautifulSoup:
    return BeautifulSoup(page, "html.parser")


def _intro(soup) -> str:
    """The line under the title: ``356 votants · les albums préférés des lecteurs, parus en septembre``."""
    node = soup.select_one(".bdg-t5-podium-bloc header p")
    return _clean(node.get_text())[:300] if node is not None else ""


def parse_month(page: str) -> dict:
    """The Top 5 of a month: the readers' favourites (the podium of each origin: all, Franco-Belge, Manga, Comics) and the albums of the month the
    editors reviewed. Raises :class:`NotATopPage`."""
    soup = _soup(page)
    top = soup.select_one("#top5")
    if top is None:
        raise NotATopPage("not the monthly Top 5 page of bdgest.com")
    month, _, year = (top.get("data-dl") or "").partition("/")
    intro = _intro(soup)
    details = {}  # what the long list of the month's releases says of an album (authors, publisher, origin, day): the podium does not
    for row in soup.select("#t5-liste li[data-album]"):
        item = _item(row.select_one("a.cv"), row.select_one("a.cv img"), row.select_one(".t a"))
        if item:
            item["authors"], item["publisher"] = _credits(row.select_one(".t small"))
            origin = row.select_one(".g")
            item["origin"] = _clean(origin.get_text()) if origin else None
            released = row.select_one(".d")
            item["released"] = _clean(released.get_text()) if released else None
            item["votes"] = _int(row.select_one(".v b"))
            details[item["album_id"]] = item
    lists = []
    names = {b.get("data-panneau"): _clean(b.get_text()) for b in soup.select(".bdg-tabs button[data-panneau]")}
    for panel in soup.select(".bdg-panel[data-panneau]"):
        key = panel["data-panneau"]
        items = []
        for number, link in enumerate(panel.select("a.bdg-rank"), 1):
            item = _item(link, link.select_one("img"), link.select_one(".t"), rank=_int(link.select_one(".n")) or number,
                         votes=_int(link.select_one("[data-votes]")))
            if item:
                more = details.get(item["album_id"], {})
                item.update({k: more[k] for k in ("authors", "publisher", "origin", "released", "subtitle") if more.get(k) and not item.get(k)})
                if item.get("subtitle"):
                    item["label"] = _label(item["series"], item["number"], item["subtitle"])
                items.append(item)
        if items:
            origin = names.get(key) or key
            lists.append({"id": "readers" if origin == "Tout" else f"readers-{origin.lower()}", "origin": origin,
                          "label": "Readers' favourites" + ("" if origin == "Tout" else f" · {origin}"), "items": items})
    editorial = soup.select_one(".bdg-t5-mine--alt")
    if editorial is not None:
        items = []
        for card in editorial.select(".bdg-t5-c[data-album]"):
            link = card.select_one("a.bdt-img")
            title = card.select_one("b")
            note = card.select_one(".etoiles-note")
            found = re.search(r"([\d]+(?:[.,]\d+)?)\s*/\s*10", (note.get("title") if note else "") or "")
            item = _item(link, card.select_one("img"), None, note=float(found.group(1).replace(",", ".")) if found else None)
            if item:
                item["series"] = item["label"] = _clean(title.get_text()) if title else ""
                more = details.get(item["album_id"], {})
                item.update({k: more[k] for k in ("authors", "publisher", "origin", "released", "votes") if more.get(k)})
                items.append(item)
        if items:
            lists.append({"id": "editorial", "origin": None, "label": _clean((editorial.select_one(".lbl") or editorial).get_text())[:200] or "Chronicled by the editors",
                          "items": items})
    if not lists:
        raise NotATopPage("no Top 5 list in this page (an anti-bot page, or the layout changed)")
    heading = soup.select_one("h1 em")
    return {"kind": "month", "year": int(year) if year.isdigit() else None, "month": int(month) if month.isdigit() else None,
            "title": _clean(soup.title.get_text()) if soup.title else "", "period": _clean(heading.get_text()) if heading else "",
            "voters": _count(intro, "votants"), "intro": intro, "lists": lists}


def parse_year(page: str) -> dict:
    """The Top 100 of a year (the podium, then the places 6 to 100), for the origin the page was asked for. Raises :class:`NotATopPage`."""
    soup = _soup(page)
    if soup.select_one(".bdg-t5-annee") is None:
        raise NotATopPage("not the yearly Top 100 page of bdgest.com")
    items = []
    for number, link in enumerate(soup.select(".bdg-t5-podium a.bdg-rank"), 1):
        item = _item(link, link.select_one("img"), link.select_one(".t"), rank=_int(link.select_one(".n")) or number, votes=_int(link.select_one(".k")))
        if item:
            items.append(item)
    for row in soup.select("ol.bdg-t5-list--annee li"):
        item = _item(row.select_one("a.cv"), row.select_one("a.cv img"), row.select_one(".t a"), rank=_int(row.select_one(".r")), votes=_int(row.select_one(".v b")))
        if item:
            item["authors"], item["publisher"] = _credits(row.select_one(".t small"))
            origin, released = row.select_one(".g"), row.select_one(".d")
            item["origin"] = _clean(origin.get_text()) if origin else None
            item["released"] = _clean(released.get_text()) if released else None
            items.append(item)
    if not items:
        raise NotATopPage("no album in this yearly Top 100 (an anti-bot page, or the layout changed)")
    intro = _intro(soup)
    heading = soup.select_one("h1 em")
    chosen = soup.select_one("nav.bdg-tabs a[aria-current]")
    origin = _clean(chosen.get_text()) if chosen else "Tout"
    return {"kind": "year", "year": int(_clean(heading.get_text())) if heading and _clean(heading.get_text()).isdigit() else None,
            "title": _clean(soup.title.get_text()) if soup.title else "", "voters": _count(intro, "votants"), "votes": _count(intro.split("·")[-1], "votes"),
            "intro": intro, "origin": origin,
            "lists": [{"id": "year", "origin": origin, "label": "Top 100 of the year" + ("" if origin == "Tout" else f" · {origin}"), "items": items}]}


def parse(page: str, kind: str) -> dict:
    return parse_month(page) if kind == "month" else parse_year(page)


# ---------------------------------------------------------------------------------------------------- fetching and keeping a page
class Bdgest:
    """The pages of bdgest.com, fetched on demand and kept compressed in the library's page cache, so they are read again offline."""

    def __init__(self, library, fetch: Callable[[str], bytes]):
        self.library, self._fetch = library, fetch

    def page(self, url: str, kind: str, recache: bool = False) -> tuple[dict, Optional[str], bool]:
        """``(parsed page, when it was fetched, read from the library?)``. A stored page is parsed again with the code of today, with no request;
        ``recache`` asks the site again. A page that is not a Top 5 page (a challenge page, say) is never kept."""
        if not recache:
            stored = self.library.cache_get(SOURCE, KIND, url)
            if stored is not None:
                try:
                    return parse(stored.decode("utf-8", errors="replace"), kind), self.library.cache_fetched(SOURCE, KIND, url), True
                except NotATopPage:
                    logger.info("the stored page %s is no longer a Top 5 page: fetched again", url)
        from bdnex.importer.bedetheque.bedetheque import BlockedError, looks_blocked

        logger.debug("Fetching %s", url)
        content = self._fetch(url)
        raw = content if isinstance(content, bytes) else content.encode("utf-8")
        if looks_blocked(200, raw):
            raise BlockedError(f"{url}: the fetcher returned an anti-bot challenge page, not the page. Nothing was stored.")
        text = raw.decode("utf-8", errors="replace")
        parsed = parse(text, kind)  # raises NotATopPage: nothing is stored
        self.library.cache_put(SOURCE, KIND, url, text)
        return parsed, self.library.cache_fetched(SOURCE, KIND, url), False


def create(library, settings) -> Bdgest:
    """A reader of bdgest.com with the fetcher of the ``fetch`` configuration (FlareSolverr and all its endpoints by default)."""
    from bdnex.fetchers import build_fetcher

    return Bdgest(library, build_fetcher(settings))
