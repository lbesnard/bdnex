# Write a plugin, step by step

A plugin teaches bdnex a new site: you then search it, or paste its links, in **Match with a different album…** on the web page. It is one Python file. This
page goes from nothing to a linked comic with [Open Library](https://openlibrary.org), which is free and needs no key. Every tool and rule is in
[Metadata source plugins](plugins.md).

## 1. Try the example

Copy [`examples/plugins/openlibrary.py`](https://github.com/lbesnard/bdnex/blob/main/examples/plugins/openlibrary.py) to the `plugins` folder beside your
`bdnex.yaml` (make the folder if it is not there):

| You run bdnex | The folder |
| --- | --- |
| on your computer | `~/.config/bdnex/plugins/` |
| in Docker | `/config/plugins/` in the container: `plugins/` in the folder you gave as `/config` |

Open a file in the Library, press **Match with a different album…**, then **Search for an album**: **Open Library** is in the list. There is nothing to
restart, now or when you change the file.

You can also copy [`examples/plugins/amazon.py`](https://github.com/lbesnard/bdnex/blob/main/examples/plugins/amazon.py) to search for books
or paste a product link or an ASIN prefixed with `asin:`. Search uses Amazon France by default. Set `plugins.amazon.tld` to `com`, `de`,
`es`, `co.uk` or `co.jp` to use another market. The plugin reads Amazon web pages. It may break if the pages change, and Amazon may refuse access.
Check Amazon's terms before use. If you installed an older Amazon plugin, remove it before copying this file.

## 2. Look at what the site answers

Find out whether the site has an API, and open two addresses in your browser: a search, and one book. For Open Library:

- `https://openlibrary.org/search.json?q=maus+spiegelman`
- `https://openlibrary.org/api/books?bibkeys=OLID:OL10487209M&format=json&jscmd=data`

Read the site's rules too: some forbid programs, ask for a key, or limit the number of requests.

## 3. Read one book

This is enough for a plugin. Put it in `plugins/mysite.py`, with the name and the addresses of your site:

```python
from bdnex.importer.plugin import Site
from bdnex.library import AlbumInfo


class MySite(Site):
    name = "mysite"                             # short, and never changed: your albums are stored under it
    title = "My site"                           # what you read on the page
    address = r"https://mysite\.example/book/\d+"  # which links are its own (a regular expression)

    def book(self, address):
        book = self.json(address + ".json")     # the request: paced, and kept for 30 days
        return AlbumInfo(self.name, str(book["id"]), book["title"], year=book.get("year"), cover_url=book.get("cover"))


def create_addresses(settings):
    return MySite(settings)
```

Paste a link of the site in **Paste a link** and press **Look it up**. bdnex shows what it read, and changes nothing before you confirm. Once linked,
it downloads the cover of `cover_url` and compares it with the first page of your file: that is the cover score. [What else an album can
have](plugins.md#what-to-put-in-albuminfo).

## 4. Add the search

Return a `Hit` for each answer. Its address is one that `book` can read, and the detail is what tells two books of the same name apart:

```python
    def search(self, text):
        found = self.json("https://mysite.example/search", {"q": text})
        return [Hit(book["url"], book["title"], str(book["year"])) for book in found]
```

(with `from bdnex.importer.source import Hit` at the top). The site is now in the list of **Search for an album**.

## 5. If the site has pages of series

Write `books(address)`: the books of that page, or `None` when it is the page of one book. Let `address` accept both kinds of pages. Each file then gets the
book with the number in its name. The example of [the reference](plugins.md#sources-you-give-an-address-to) does it, with a key as well.

## A bigger example: the BnF

[`bdnex/importer/bnf.py`](https://github.com/lbesnard/bdnex/blob/main/bdnex/importer/bnf.py) is the source of the French national library that comes with bdnex, written exactly like a
plugin. It also shows how to read XML, to tell who wrote from who drew,
to clean the words before a search, and to keep the records of a search with `self.store` so that the book you choose asks the site nothing more.

## When something is wrong

| You see | Look at |
| --- | --- |
| the site is not in the list | does it have a `search`? A file that does not load is named in red under the search box, with the reason |
| "… is taken by another source" | another plugin, or bdnex, has this `name` |
| the same old answer | it is kept for 30 days. While you write, put `keep_days = 0` in the class |
| "… was asked too much at once" | the site limits how often it may be asked: wait a minute, and make fewer requests |
| no cover score | `cover_url` is empty or is not a picture, or `cover.download` is off. `bdnex serve -vv` says what happened |
| "… asked for a proof that you are not a robot" | use `self.page(address)` in place of `self.get`: it goes through your page fetcher |

A plugin is a program, with the same rights as bdnex: use only one that you wrote or read. To share yours, give the file, or open a pull request.

## The whole example

```{literalinclude} ../../examples/plugins/openlibrary.py
:language: python
```
