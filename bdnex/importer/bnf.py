"""The French national library (https://catalogue.bnf.fr) as a source of bdnex: nearly every book published in France, so also the ones that are not comics.

It is free and needs no key. What it gives: title, series, volume, authors, publisher, year, ISBN, pages, and often the cover. No rating and no genre. It refuses
programs that ask too fast: one search is one request, and the book you choose then needs none (but for its cover). Chosen by hand only, never by an import.

It is written like a plugin, on :class:`~bdnex.importer.plugin.Site`: a good start for another one (``docs/dev/first-plugin.md``).

The records are in UNIMARC, the format of libraries: numbered fields (200 is the title) made of parts with a letter ($a, $e...).
"""

import re
import xml.etree.ElementTree as ElementTree

from bdnex.importer.plugin import Site
from bdnex.importer.source import Hit, SourceError
from bdnex.library import AlbumInfo, SeriesInfo

HOME = "https://catalogue.bnf.fr"
ROLES = {"070": "Writer", "440": "Penciller", "410": "Colorist"}  # the codes of who did what; a comic's artist is often only "070", an author
VOLUME = re.compile(r"\bT(?:ome)?\.? ?\d+\b", re.I)  # the catalogue has a field for it: `T01` in the words finds nothing


class Record:
    """One book of an answer."""

    def __init__(self, xml):
        self.ark = xml.get("id")
        self.fields = [(field.get("tag"), [(part.get("code"), (part.text or "").strip()) for part in field]) for field in xml]

    def parts(self, tags, letter):
        """Every part `letter` of the fields `tags`, in order."""
        return [text for tag, parts in self.fields if tag in tags for code, text in parts if code == letter and text]

    def first(self, tags, letter):
        return next(iter(self.parts(tags, letter)), "")

    def album(self, source):
        title, under, number = self.first(["200"], "a"), self.first(["200"], "i"), self.first(["200"], "h")
        series = self.first(["461"], "t") or (title if number else "")  # (named apart, or its title is the series' with a number)
        series = series.rstrip(" .")
        number = re.search(r"\d{1,3}(?!\d)", self.first(["461"], "v") or number)
        title = under or (title if title != series else "") or series
        more = self.first(["200"], "e")
        year = re.search(r"\d{4}", self.first(["210", "214"], "d"))
        pages = re.search(r"(\d+) p\.", self.first(["215"], "a"))
        credits = {}
        for tag, parts in self.fields:
            part = dict(parts)
            if tag in ("700", "701", "702") and part.get("4") in ROLES and part.get("a"):
                credits.setdefault(ROLES[part["4"]], []).append(", ".join(filter(None, (part["a"], part.get("b")))))
        return AlbumInfo(
            source, self.ark.rsplit("/", 1)[-1], f"{title} : {more}" if more else title,
            series=SeriesInfo(source, series.casefold(), series) if series else None,  # (the catalogue has no lasting number for a series)
            volume=int(number.group()) if number and series else None,
            publisher=self.first(["210", "214"], "c") or None, year=int(year.group()) if year else None,
            isbn=self.first(["010"], "a") or None, pages=int(pages.group(1)) if pages else None,
            language={"fre": "fr", "eng": "en"}.get(self.first(["101"], "a")), summary=self.first(["330"], "a") or None, credits=credits,
            url=f"{HOME}/{self.ark}", cover_url=f"{HOME}/couverture?appName=NE&idArk={self.ark}&couverture=1")


class Bnf(Site):
    name = "bnf"
    title = "BnF"
    address = r"https?://catalogue\.bnf\.fr/ark:/12148/cb\w+"
    search_help = "Searches the French national library (one request): words of the title, the series and the authors, all of them in the same book."

    def ask(self, question, most):
        """The records that answer, each kept: choosing one of them asks nothing more."""
        answer = self.get(f"{HOME}/api/SRU", {"version": "1.2", "operation": "searchRetrieve", "recordSchema": "unimarcxchange", "maximumRecords": most, "query": question})
        found = [xml for xml in ElementTree.fromstring(answer).iter() if xml.tag.endswith("}record") and xml.get("id")]
        for xml in found:
            self.store.put(xml.get("id"), ElementTree.tostring(xml))
        return [Record(xml) for xml in found]

    def search(self, text):
        words = VOLUME.sub(" ", text.replace("’", "'"))
        words = " ".join(re.findall(r"[\w']+", words))  # (no quote or sign: they have a meaning in the question)
        records = self.ask(f'bib.anywhere all "{words}" and bib.doctype any "a"', 20) if words else []  # (a: printed books, no film and no disc)
        hits = []
        for record in sorted(records, key=lambda r: "fre" not in r.parts(["101"], "a")):  # the French editions first, each in the catalogue's order
            album = record.album(self.name)
            number = f" - T{album.volume:02d}" if album.volume else ""
            authors = "; ".join(dict.fromkeys(name for names in album.credits.values() for name in names))
            hits.append(Hit(album.url, f"{album.series.name}{number} - {album.title}" if album.series and album.series.name != album.title else album.title + number,
                            " · ".join(str(part) for part in (authors, album.publisher, album.year, record.first(["101"], "a") if album.language != "fr" else "") if part)))
        return hits

    def book(self, address):
        ark = re.search(r"ark:/12148/cb\w+", address).group()
        kept = self.store.get(ark, self.keep_days)
        if kept:
            return Record(ElementTree.fromstring(kept)).album(self.name)
        found = self.ask(f'bib.persistentid all "{ark}"', 1)
        if not found:
            raise SourceError("The BnF has no such book.")
        return found[0].album(self.name)


def create_addresses(settings):
    return Bnf(settings)
