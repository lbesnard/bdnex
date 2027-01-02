# Metadata source plugins

A *source* turns one website or database into
{py:class}`bdnex.library.AlbumInfo` objects. The importer does everything else: it asks the source for
candidates, scores them, asks you when unsure, fetches the chosen album, stores it in the library and
links the file. A source never writes to the library itself (except for its response cache).

Bédéthèque is the built-in source. Anyone can add another one, in or outside this repository.

**New to this? Start with [Write a plugin, step by step](first-plugin.md)**: it has an example that works.

There are two kinds: a **matching source** has a list to match file names against, and one is in use (`source`, below); a
[source you give an address to](#sources-you-give-an-address-to) is for the files it does not know, chosen by hand, and there can be many.

## The plugins folder

Put `mysource.py` in the `plugins` folder beside your configuration file (`~/.config/bdnex/plugins/`, `/config/plugins/` in Docker): nothing to
install, it stays when the image is updated, and it is yours alone. The file has a `create_addresses(settings)`, a `create_source(library, settings)` or
both (the contracts are below). It is read when it is needed and again when you change it: no restart. A file whose name starts with `_` is left alone, each
file stands by itself (no import of its neighbours), and a built-in source keeps its name. One that fails is left out, and the window where you choose an album says why.

A plugin is a program: it can do everything bdnex can, to your files too. Put there only what you wrote or read. Nothing on the web page can add one
or say where they are read from.

## Choosing a source

```yaml
source: bedetheque                       # the default
```

`source` can be:

| Value | Meaning |
|---|---|
| `bedetheque` | a built-in source |
| a name | a file of [the plugins folder](#the-plugins-folder), or a plugin installed with an entry point in the `bdnex.sources` group |
| `package.module:factory` | a factory found on the Python path, no installation needed |

Options of a third-party source go under `plugins:`, keyed by the source's name. They are free-form
and bdnex does not interpret them:

```yaml
source: mysource
plugins:
  mysource:
    api_key: "..."
```

## The contract

A source is created by a **factory** called as `factory(library, settings)`, where `library` is the
open {py:class}`bdnex.library.Library` and `settings` the validated configuration
(`settings.plugins["mysource"]` holds its options). It returns an object with these members
({py:class}`bdnex.importer.source.MetadataSource`):

| Member | Role |
|---|---|
| `name` | short unique name; becomes `AlbumInfo.source`, so `(name, source_id)` identifies an album |
| `fetch_errors` | tuple of exception types meaning "this page can't be fetched now" |
| `is_ready()` | `True` when the local data used for matching exists (e.g. a downloaded index) |
| `prepare(recache=False, progress=None)` | download or refresh that data; `progress(message)` shows a status line |
| `candidates(query, limit=5)` | `[(Candidate, score 0-100)]` for a file name. **No network access** |
| `album_info(url, recache=False)` | the full {py:class}`~bdnex.library.AlbumInfo`; raise one of `fetch_errors` if unavailable |
| `partial_info(candidate)` | what the candidate alone tells (must set `extra={"partial": True}`) |

A {py:class}`bdnex.importer.source.Candidate` is `(source_id, url, name, volume)`: `name` is the
normalised text compared with the file name, and `volume` is `None` for one-shots and specials.

How the importer uses them: `bdnex init` calls `prepare(recache=True)` (and `import` offers to when `is_ready()` is false); for each
file it takes `candidates`, re-ranks them with the volume found in the file name and applies the
configured thresholds; for the chosen one it calls `album_info`. If that raises one of `fetch_errors`
the album is stored from `partial_info` and reported as *matched*; a later import with the page
available upgrades it in place.

## What to put in `AlbumInfo`

- Leave `series=None` for a one-shot; give a `SeriesInfo` for a numbered album.
- Credits use the ComicInfo vocabulary (`Writer`, `Penciller`, `Inker`, `Colorist`, `Letterer`, `CoverArtist`).
- Put fields you don't map in `extra`.

```{eval-rst}
.. autoclass:: bdnex.library.AlbumInfo
   :members:
.. autoclass:: bdnex.library.SeriesInfo
   :members:
.. autoclass:: bdnex.importer.source.Candidate
   :members:
```

## The cache

Store what you download with `library.cache_put(source, kind, url, content)` and read it back with
`cache_get`. Every later import then makes no request, and `--fetch --force` calls `album_info`
with `recache=True` so you know to refetch. A response that is not the page (an error or a
challenge page) must never be cached.

## A minimal source

```python
# mysource.py
from bdnex.importer.source import Candidate
from bdnex.library import AlbumInfo


class MySource:
    name = "mysource"
    fetch_errors = (KeyError,)

    def __init__(self, library, options):
        self.library, self.options = library, options

    def is_ready(self):
        return True

    def prepare(self, recache=False, progress=None):
        pass

    def candidates(self, query, limit=5):
        return [(Candidate("1", "https://example.org/albums/1", "maus"), 90.0)]

    def album_info(self, url, recache=False):
        return AlbumInfo("mysource", "1", "Maus", credits={"Writer": ["Spiegelman, Art"]})

    def partial_info(self, candidate):
        return AlbumInfo("mysource", candidate.source_id, candidate.name, extra={"partial": True})


def create_source(library, settings):
    return MySource(library, settings.plugins.get("mysource", {}))
```

Try it without installing anything by putting `mysource.py` on the Python path and setting
`source: "mysource:create_source"`.

## Using bdnex's matcher from your own program

A program that only wants to ask "which album is this file?" does not write a source: it calls {py:class}`bdnex.offline.OfflineSearch`.
It is the importer's own matcher over the album list and the pages already stored. **No request is made** (the source is built with a fetcher that cannot reach the
network), **nothing is written** (the library is opened read-only: it is not even upgraded) and the file asked about is only read for its ComicInfo tags, as hints.
It needs `bdnex init` to have downloaded the album list once; without it, `NotReady` is raised.

```python
from bdnex.offline import OfflineSearch

with OfflineSearch() as index:                      # the user's bdnex.yaml; or OfflineSearch(settings)
    for match in index.identify("/inbox/Yoko Tsuno - T02.cbz", limit=3):
        print(match.score, match.doubt, match.candidate.url, match.parts)
    for candidate, score in index.search("batman dark victory"):
        print(score, candidate.url)
```

`identify` gives `Match` objects, scored 0-100 like an import (`doubt` is why a strong score must still not be applied unasked, `parts` what moved the score).
`search` is the free-text search of `bdnex ls --sitemap`. These two methods are the supported surface: `Bedetheque._load_index`, `_pool`, `_score` and the way `find_matches`
reads the library change between versions.

## Distributing a plugin

Put the factory in your own package and declare it:

```toml
[project.entry-points."bdnex.sources"]
mysource = "mysource:create_source"
```

After `pip install`, `source: mysource` works. A built-in source with the same name always wins.

## Sources you give an address to

A second, smaller kind of source has no list to match file names against: the person gives the address of a page (**Match with a different
album…** → **Paste a link** on the web page, or `bdnex import --album ADDRESS FILE`), or finds it with the source's own search.

Start from `Site` (`bdnex.importer.plugin`): you write how to read a page and how to search, it does the rest. A whole plugin:

```python
# plugins/mysite.py
from bdnex.importer.plugin import Book, Site
from bdnex.importer.source import Hit
from bdnex.library import AlbumInfo, SeriesInfo

API = "https://api.mysite.example"


class MySite(Site):
    name = "mysite"    # what the albums are stored under: never change it
    title = "My site"  # what people read
    address = r"https://mysite\.example/(book|series)/\d+"  # its pages

    def missing(self):
        return "" if self.options.get("key") else "set plugins.mysite.key in your configuration"

    def ask(self, path, **params):
        return self.json(API + path, params, secret={"key": self.options.get("key")})

    def search(self, text):
        return [Hit(s["url"], s["name"], str(s["year"]), series=True) for s in self.ask("/search", q=text)]

    def books(self, address):
        if "/series/" not in address:
            return None  # one book
        return [Book(b["url"], b["title"], b["number"]) for b in self.ask("/series/" + address.rsplit("/", 1)[-1])]

    def book(self, address):
        b = self.ask("/book/" + address.rsplit("/", 1)[-1])
        return AlbumInfo(self.name, str(b["id"]), b["title"], volume=b["number"], year=b["year"], isbn=b["isbn"], cover_url=b["cover"],
                         series=SeriesInfo(self.name, str(b["series_id"]), b["series"]), credits={"Writer": b["writers"]})


def create_addresses(settings):
    return MySite(settings)
```

What you write:

| Member | Role |
| --- | --- |
| `name`, `title`, `address` | above; `address` is a regular expression |
| `book(address)` | the [`AlbumInfo`](#what-to-put-in-albuminfo) of one book |
| `books(address)` (optional) | the books of a series page, `None` when the page is one book. Each file gets the one with the number in its name |
| `search(text)` (optional) | the pages these words find, best first: a list of `Hit` (an `address`, a `label`, a `detail` that tells two of the same name apart, `series` for the page of a series). The source is then in the list of **Search for an album**. Called only when the person presses **Search** |
| `search_help` (optional) | a line about that search, shown under the box |
| `missing()` (optional) | what has to be set up first, in a sentence (a key...), or `""` |

What is done for you:

| | |
| --- | --- |
| **The cover** | give `cover_url`: it is downloaded (once, checked to be a picture), kept with the other covers and compared with the file's. That gives the score |
| **The link** | the preview, the choice of the files, the album in the library, your corrections, the tags: as for any source |
| `self.json(url, params)`, `self.get(url, params)` | a request with a time limit, a size limit and a pause between two. The answer is kept `keep_days` (30), so the same question costs nothing. `secret=` holds the parameters that are never stored or shown (a key), `headers=` what goes in the headers |
| `self.page(url)` | the same for a web page that refuses programs: it goes through the person's page fetcher (`fetch`). Most sites with an API do not need it |
| `self.store.put(name, bytes)`, `self.store.get(name, days)` | keep something of your own between two runs, in place of a table |
| `self.options` | what the configuration has under `plugins: mysite:` |
| `raise SourceError("…")` | say what is wrong to the person, in a sentence (`bdnex.importer.source`) |

**No table of your own in the library.** An album of your source is a row like the others, and the fields that have no column go in `AlbumInfo.extra`. What
you keep with `store` is in `<library>.plugins.sqlite`, beside the library: the library file stays out of it, and this one can be deleted at any time.

### Without the base

`Site` is a help, not a rule. Any object with these members is a source (`AddressSource` in `bdnex.importer.source`), plus the optional ones above:

| Member | What it does |
|---|---|
| `name` | stored as `AlbumInfo.source` |
| `claims(text)` | is `text` an address of this source? |
| `canonical(text)` | that address in its one form |
| `propose(text, paths)` | a `Proposal`: which `Offer` each file would get, and the other albums of the address |
| `album(target, path)` | the `AlbumInfo` of an offer (or of the address of one album) |
| `cover(info)` (optional) | save the album's cover in `cover.dir`, return its relative path |

Raise `ValueError` or `SourceError` with a sentence for the person. In a package of your own, declare the factory in the `bdnex.address_sources` group:

```toml
[project.entry-points."bdnex.address_sources"]
mysite = "mypackage.mysite:create_addresses"
```

A plugin that does not load, or takes the name of another source, is left out with a warning.

## Looking at a cover

A third kind of plugin looks at the cover of one file, in **Search by the cover** on the web page: a search by picture, or another model that reads. It is called only when
the person presses the button, never by itself. Like the others, it is a file of the plugins folder (`create_cover_reader(settings)`) or an entry point (`bdnex.cover_readers`).

```python
from bdnex import pictures
from bdnex.importer.source import Hit, Reading


class MyFinder:
    name, title = "myfinder", "My finder"
    sends = "My finder Inc."  # who gets the picture: the person reads it before. "" when it does not leave the computer

    def look(self, page, name=""):
        small, kind = pictures.for_reading(page, 800)  # a small picture, and its type
        ...                                            # ask the service
        return Reading(hits=[Hit("https://www.bedetheque.com/BD-…-123456.html", "The album", "2001")])


def create_cover_reader(settings):
    return MyFinder()
```

A `Reading` has what there is of: `words` (put in the search box), `hits` (pages; the ones of a site that no source reads are left out), `fields` (the edit form's `title`,
`series`, `volume`, `writer`, `artist`, `publisher`, `collection`, and the form's other keys, each a `Printed(value, printed)`, or `Printed(value, source=address)` when a page says it), a `note` (how sure it is) and `cost` in dollars. `title`, `help` and `missing()` are as above, and
`SourceError` says what is wrong. Nothing is linked from it: the person chooses, and the plan does the rest.

For Google Lens, copy `examples/plugins/google_lens.py` to the plugins folder and set
`plugins.google_lens.api_key` in bdnex.yaml. Each look uploads a small cover to SerpApi and uses one search
from your quota. SerpApi [keeps uploaded images for 30 days](https://serpapi.com/blog/google-lens-api-now-supports-local-image-uploads-2026/).

## The Bédéthèque source

`bdnex.importer.bedetheque`:

- The sitemap files (55 or so, growing) are downloaded until the site serves an empty one, then matched
  locally with `rapidfuzz`. The URL slug already tells series from one-shot (`-Tome-N-`).
- Album pages come from a *page fetcher*: any callable `url -> bytes`, selected by
  `fetch.fetcher` (see `bdnex/fetchers.py`; every source can use it). The default reads pages you saved from your browser into `bedetheque.pages_dir`.
- Sitemaps wait `bedetheque.sitemap_delay` between files; pages wait `fetch.delay`.
- Both the current desktop page layout (schema.org microdata) and the former mobile layout are parsed.

bedetheque.com answers scripted page requests with an anti-bot challenge. `http_fetch` raises
`BlockedError` and caches nothing; bdnex does not try to bypass it. See *Album pages* in
[the workflow](../guides/workflow.md#album-pages-where-the-details-come-from).


## Optional: `warm()`

The importer matches file names in worker processes forked from the main one. If your source
has a slow local index to build, add a `warm(self) -> None` method that builds it: the importer
calls it once before forking, and the workers share the result instead of each building their
own. `candidates` is called from those workers, so it must not use the network or the database.

## Optional: `catalogue()`

`catalogue(self) -> list[Candidate]` returns every album the source knows locally (no network). When it
exists, the user can search the whole list by hand from the match question, with `fzf` if it is installed.
Without it the search is limited to the best hits of `candidates` for the words typed.

## Optional: `album_count()`

`bdnex init` shows a progress bar while `prepare` runs and then reports how many albums the list
holds and how many are new. If your source has such a list, add `album_count(self) -> int` (the
albums known locally, 0 when none) and, for the bar, `sitemaps_cached(self) -> int` (how many files
a refresh will go through). Both are optional; without them `init` still works, with a rough bar.

## Optional: `cover_image(url, recache=False)`

For `cover.check` the importer asks the source for an album's cover with `cover_image(url)` (the
`cover_url` you stored in `AlbumInfo`): the image bytes, or `None`. Do it through `library.cache_get` /
`cache_put` so each cover is requested once. Without it the check is skipped for that source.

