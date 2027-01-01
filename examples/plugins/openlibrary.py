"""Open Library (https://openlibrary.org) as a source of bdnex: an example that works, and a start for your own.

Try it: copy this file to the `plugins` folder beside your bdnex.yaml (`/config/plugins` in Docker). Nothing to restart.
It is free and needs no key. The guide that explains it line by line: docs/dev/first-plugin.md
"""

import re

from bdnex.importer.plugin import Site
from bdnex.importer.source import Hit, SourceError
from bdnex.library import AlbumInfo

HOME = "https://openlibrary.org"


class OpenLibrary(Site):
    name = "openlibrary"
    title = "Open Library"
    address = r"https?://openlibrary\.org/books/OL\d+M"
    search_help = "Searches the books of Open Library (one request): the title, and the author if you know it."

    def search(self, text):
        found = self.json(f"{HOME}/search.json", {"q": text, "limit": 20, "fields": "title,author_name,first_publish_year,cover_edition_key"})
        return [Hit(f"{HOME}/books/{book['cover_edition_key']}", book["title"],
                    " · ".join([*book.get("author_name", []), str(book.get("first_publish_year", ""))]).strip(" ·"))
                for book in found["docs"] if book.get("cover_edition_key")]  # (without a cover there is nothing to compare with the file)

    def book(self, address):
        number = re.search(r"OL\d+M", address, re.I).group().upper()
        found = self.json(f"{HOME}/api/books", {"bibkeys": f"OLID:{number}", "format": "json", "jscmd": "data"})
        if not found:
            raise SourceError("Open Library has no such book.")
        book = found[f"OLID:{number}"]
        year = re.search(r"\d{4}", book.get("publish_date", ""))
        numbers = book.get("identifiers", {})
        return AlbumInfo(
            self.name, number, book["title"],
            publisher=next((p["name"] for p in book.get("publishers", [])), None),
            year=int(year.group()) if year else None,
            pages=book.get("number_of_pages"),
            isbn=next(iter(numbers.get("isbn_13", []) + numbers.get("isbn_10", [])), None),
            credits={"Writer": [author["name"] for author in book.get("authors", [])]},
            cover_url=book.get("cover", {}).get("large"),
        )


def create_addresses(settings):
    return OpenLibrary(settings)
