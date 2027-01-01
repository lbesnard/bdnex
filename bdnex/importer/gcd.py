"""The Grand Comics Database (https://www.comics.org) as a source of bdnex: comics of every country and language, also magazines and small publishers.

It is free. Without an account it answers 30 requests an hour; a token of your account (``plugins: gcd: token:``) raises that to 2000 a day.
Chosen by hand only, never by an import. Its data is under the licence CC BY-SA 4.0, which each album keeps in ``extra``.
"""

import re

from bdnex.importer.plugin import Book, Site
from bdnex.importer.source import Hit
from bdnex.library import AlbumInfo, SeriesInfo

HOME = "https://www.comics.org"
ROLES = {"script": "Writer", "pencils": "Penciller", "inks": "Inker", "colors": "Colorist", "letters": "Letterer"}
VOLUME = re.compile(r"#\s*\d+|\b(?:T(?:ome)?|Vol(?:ume)?|v)\.? ?\d+\b", re.I)  # a search finds series: `T01` in the words finds nothing

NOT_NAMES = {"", "typeset", "various", "none", "unknown", "uncredited"}


def whole(text):
    return int(text) if re.fullmatch(r"\d+", text or "", re.A) else None


def names(values):
    """The sure names of a credit: without the notes in brackets, `?` (unknown, or a guess) and words such as `typeset`."""
    clean = [re.sub(r"\s*[\[(].*?[\])]", "", value).strip() for value in values or []]
    return [name for name in clean if "?" not in name and name.lower() not in NOT_NAMES]


class Gcd(Site):
    name = "gcd"
    title = "Grand Comics Database"
    address = r"https?://(?:www\.)?comics\.org/(?:api/v2/)?(?:issues?|series)/\d+"
    search_help = "Searches the names of the series (one request). Without a token, the site answers 30 requests an hour: one or more for a series, then one or two for each book."

    def ask(self, path, **params):
        token = self.options.get("token")
        # (without `Accept` the answer is a web page)
        return self.json(path if path.startswith(HOME + "/") else f"{HOME}/api/v2/{path}/", params,
                         headers={"Accept": "application/json", **({"Authorization": f"Token {token}"} if token else {})})

    def canonical(self, text):
        kind, number = re.search(r"/(issue|series)s?/0*(\d+)", text, re.I).groups()
        return f"{HOME}/{kind.lower()}/{number}/"

    def search(self, text):
        words = " ".join(VOLUME.sub(" ", text).split())
        found = self.ask("series", search=words, page_size=20)["results"] if words else []
        return [Hit(f"{HOME}/series/{series['id']}/", series["name"],
                    " · ".join(str(part) for part in ((series.get("publisher") or {}).get("name"), series["year_began"], series["language"], f"{series['issue_count']} issue(s)") if part),
                    series=True) for series in found]

    def books(self, address):
        if "/series/" not in address:
            return None
        page = self.ask("issues", series=address.rstrip("/").rsplit("/", 1)[-1], page_size=200)
        issues = page["results"]
        while page["next"]:
            page = self.ask(page["next"])
            issues = issues + page["results"]
        # A file gets the first printing of its number. When two have that number (a series that started again), the person chooses.
        first = [whole(issue["number"]) for issue in issues if not issue["variant_of"]]
        return [Book(f"{HOME}/issue/{issue['id']}/", f"{issue['series']['name']} - {issue['descriptor']}",
                     number if not issue["variant_of"] and first.count(number) == 1 else None)
                for issue in issues for number in [whole(issue["number"])]]

    def book(self, address):
        issue = self.ask("issues/" + address.rstrip("/").rsplit("/", 1)[-1])
        series = self.ask(f"series/{issue['series']['id']}")
        number, volume = issue["number"], whole(issue["number"])
        unnumbered = number in ("", "[nn]")
        alone = unnumbered and series["issue_count"] == 1
        inside, same_cover = issue["stories"], True
        if issue["variant_of"] and not any(story["type"]["name"] == "comic story" for story in inside):  # another printing: its story is told once, on the first
            first = self.ask(f"issues/{issue['variant_of']}")
            inside = first["stories"]
            same_cover = issue["cover_url"] and first["cover_url"].split("?")[0] == issue["cover_url"].split("?")[0]  # (what follows `?` is a signature)
        stories = [story for story in inside if story["type"]["name"] == "comic story"]  # (not who wrote the preface or drew an advertisement)
        covers = [story for story in issue["stories"] or (inside if same_cover else []) if story["type"]["name"] == "cover"]
        credits = {role: list(dict.fromkeys(name for story in stories for name in names(story[key]))) for key, role in ROLES.items()}
        credits["CoverArtist"] = list(dict.fromkeys(name for story in covers for name in names(story["pencils"])))
        # `2000-05-00`: no day known. `key_date` is made for sorting, so only its year is sure.
        year, month, day = ([(whole(part) or None) for part in (issue["on_sale_date"] or issue["key_date"][:4]).split("-")] + [None] * 3)[:3]
        month = month if year else None
        pages = re.fullmatch(r"(\d+)(?:\.0+)?", str(issue["page_count"]))
        url = f"{HOME}/issue/{issue['id']}/"
        return AlbumInfo(
            self.name, str(issue["id"]), issue["title"] or (series["name"] if unnumbered else f"#{number}"),
            series=None if alone else SeriesInfo(self.name, str(series["id"]), series["name"], url=f"{HOME}/series/{series['id']}/"),
            volume=volume, alternate_number=None if unnumbered or volume is not None else number,
            publisher=((issue["indicia_publisher"] or series["publisher"]) or {}).get("name"),
            isbn=issue["isbn"] or None, year=year, month=month, day=day if month else None, pages=int(pages.group(1)) if pages else None,
            language=series["language"] or None, summary=(stories[0]["synopsis"] or None) if len(stories) == 1 else None,
            credits={role: people for role, people in credits.items() if people}, cover_url=issue["cover_url"] or None, url=url,
            extra={"source": self.title, "licence": "CC BY-SA 4.0", "address": url, "printing": issue["variant_name"]})


def create_addresses(settings):
    return Gcd(settings)
