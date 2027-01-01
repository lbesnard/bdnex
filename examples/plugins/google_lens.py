"""Google Lens, through SerpApi (https://serpapi.com), as a way to look for a cover in bdnex.

Copy this file to the `plugins` folder beside your bdnex.yaml (`/config/plugins` in Docker), and put your key there: `plugins: google_lens: api_key:`.
SerpApi has a free plan with a number of searches a month. Google Lens finds the pages that show the picture; bdnex keeps those of the sites it can read.
"""

import logging

import requests

from bdnex import net, pictures
from bdnex.importer.source import Hit, Reading, SourceError

HOME = "https://serpapi.com"
LARGEST = 500_000  # bytes: SerpApi takes no bigger picture


class GoogleLens:
    name = "google_lens"
    title = "Google Lens (SerpApi)"
    sends = "SerpApi and Google"
    help = "Finds the web pages that show this cover. The name of the file is never sent. SerpApi keeps the picture for 30 days. Each look uses one search of your SerpApi plan."

    def __init__(self, settings):
        self.key = (settings.plugins.get(self.name) or {}).get("api_key")

    def missing(self):
        return "" if self.key else "set plugins.google_lens.api_key in your configuration"

    def ask(self, method, path, **more):
        log = logging.getLogger("urllib3.connectionpool")
        level = log.level
        log.setLevel(logging.INFO)  # (its debug lines have the whole address, the key included)
        try:
            with net.session() as session:
                answer = session.request(method, HOME + path, timeout=60, allow_redirects=False, **more)
        except requests.RequestException as err:  # (its text can have the key: only its kind is said)
            raise SourceError(f"SerpApi gave no answer ({type(err).__name__})") from None
        finally:
            log.setLevel(level)
        if answer.status_code in (401, 403):
            raise SourceError("SerpApi refused the key: check plugins.google_lens.api_key")
        if answer.status_code == 429:
            raise SourceError("The searches of your SerpApi plan are used up for now")
        if answer.status_code != 200:
            raise SourceError(f"SerpApi refused (error {answer.status_code})")
        try:
            found = answer.json()
        except ValueError:
            raise SourceError("SerpApi gave no answer that can be read") from None
        if found.get("error") and "returned any results" not in found["error"]:  # (that one is an answer: nobody shows this cover)
            raise SourceError("SerpApi could not search: try again later")
        return found

    def look(self, page, name=""):  # (the name of the file is not sent)
        # Always drawn again, so nothing hidden in the file goes out with the picture.
        picture = next((small[0] for width in (600, 300) if (small := pictures.small_png(page, width)) and len(small[0]) <= LARGEST), None)
        if picture is None:
            raise SourceError("This cover can not be made into a small picture")
        sent = self.ask("POST", "/image", data={"api_key": self.key}, files={"image": ("cover.png", picture, "image/png")})
        if not sent.get("image_id"):
            raise SourceError("SerpApi did not take the picture")
        found = self.ask("GET", "/search.json", params={"engine": "google_lens", "image_id": sent["image_id"], "api_key": self.key})
        pages = {match["link"]: Hit(match["link"], match.get("title") or match["link"], match.get("source") or "")
                 for match in found.get("visual_matches") or [] if match.get("link")}
        return Reading(hits=list(pages.values()))


def create_cover_reader(settings):
    return GoogleLens(settings)
