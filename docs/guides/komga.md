# Komga: `bdnex komga`

Komga reads the `ComicInfo.xml` inside a CBZ or CBR, but **not** the one inside a PDF: for a PDF it reads only the
pages. Its API, though, can set the metadata of every book and series. `bdnex komga push` does that from your library, so
a PDF gets its title, summary, credits, release date and ISBN in Komga like any other file. It works for CBZ and CBR
too (the library often knows more than the file). No comic file is read or changed, and your library is only read.

## Set it up

In Komga, open your account settings, create an API key, and put it in the configuration (`bdnex config --edit`):

```yaml
komga:
  url: http://localhost:25600
  api_key: "..."
```

A user name and password (`komga.username`, `komga.password`) work too. The account must be allowed to edit metadata.

## Scanning: new and moved files

After a `write` or `move` task (once, when the whole task is done, and only if it changed a file; a preview never does) bdnex asks Komga to scan,
so the new and moved files show up there. It needs `komga.url` and a login (the account must be an administrator, which is what Komga asks for a
scan); without them nothing happens. `komga.scan: false` turns it off. The web page's Write and Move do the same.

Which libraries are scanned: bdnex finds them by itself, from your files. A file that is `Series/Nains/T01.cbz` in your collection and
`/books/french/Series/Nains/T01.cbz` in Komga tells it that your collection is `/books/french` for Komga (a container often mounts it elsewhere), so
every Komga library in there is scanned: Series, Comics, Manga... and no other. When Komga has none of your files yet, it goes by the folder names, and if
none looks right, nothing is scanned and one line says so. `komga.scan_libraries` (names or ids) overrides all of this.

```text
bdnex komga scan                          # the same by hand
bdnex komga scan -n                       # which libraries it would scan
bdnex komga scan --deep --library Comics  # a deep scan of one library, by name
```

Komga scans in the background and gives no way to ask when it is done, so the new files appear there a moment later. `komga push` pairs a book
with a file by name and size: if you push right after a scan, the files Komga has not read yet are counted as unknown; run it again.
`--deep` compares every book, not only the folders that changed; use it when Komga misses books.

## Look first: `bdnex komga show`

```{how} cli web
```

`show` only reads. For each file of your library it prints the Komga book it was paired with and a table, one row
per field, with the two sides apart: what **Komga** holds now, what **bdnex** (the library) would send, and what `push`
would do with it:

```text
| Field   | Komga             | bdnex          | push                       |
|---------|-------------------|----------------|----------------------------|
| title   | Le Strict Maximum | Strict maximum | push changes it            |
| authors | -                 | -              | bdnex has none: left alone |
| isbn    | -                 | 9782205073522  | push adds it               |
| number  | 1 [locked]        | -              | bdnex has none: left alone |
```

`same` means both agree. `bdnex has none` means the library has no value (an album not fetched yet, perhaps), so
`push` does not touch the field. A locked field says `[locked]`.

```bash
bdnex komga show format:pdf             # what Komga has for your PDFs
bdnex komga show series:nains -v        # with the series (title, publisher, language, genres)
bdnex komga show --json                 # the Komga books, for a script
bdnex komga show --missing              # Komga books that no file of the library matches
```

The terms are those of [`bdnex ls`](queries.md), so anything you can search (`format:`, `author:`, `year:`,
`genre:`, `series:`...) filters the files. A file Komga does not have is listed as not in Komga.

## Then send: `bdnex komga push`

```{how} cli web
```

```bash
bdnex komga push -n                          # what would change, field by field; sends nothing
bdnex komga push format:pdf                  # only the PDF files; asks before sending
bdnex komga push author:uderzo -y            # by author, without the question
bdnex komga push series:nains --only books   # only the books, leave the series alone
```

`--only books` or `--only series` limits the kind of record.

`--fields` sends only the fields you name and leaves the others as Komga has them, for instance to fill what is
missing without touching your titles:

```bash
bdnex komga push --fields summary,authors,releaseDate,isbn -n
```

The names are `title`, `number`, `releaseDate`, `authors`, `summary`, `isbn`, `links`, `tags` (the book) and
`series-title`, `publisher`, `language`, `genres`, `series-summary`, `series-status`, `series-total`, `series-link`
(the series). Naming only book fields leaves the series alone, and the other way round.

### What still has to be sent

A full push (no `--fields`, no `--only`, not `-n`) remembers, for each file whose book it brought up to date or found already right, when that was
(`files.komga_at`). When an album changes afterwards (a title, a credit, a genre, its series' name or summary, a person you merged or renamed on the People
page, the file's edition), the Library lists its files under **Other → Komga to update**: that is what a new `bdnex komga push` will send. A file never
sent since it changed is listed too; a library moved to this version owes nothing until something changes. A step that failed leaves its files listed.
The file's card says when its book was last sent (and when its tags were last written).

## How to: fill Komga from the library, step by step

1. **Make the library complete.** `bdnex ls --long series:nains` shows an album's summary, credits and date. An album
   that says `[not fetched]` has only its link: run `bdnex import` on it (or `bdnex import --select ...`) to fetch the page.
2. **Create the key.** In Komga, account settings, API keys; put it in `komga.api_key` with `komga.url`
   (`bdnex config --edit`). The account needs the ADMIN role to change metadata.
3. **Look.** `bdnex komga show series:nains`: the table says, per field, what Komga holds, what bdnex holds, and
   what `push` would do. Files marked not in Komga need a library scan in Komga first. A wrong title on the bdnex side
   means a wrong match: fix it with `bdnex edit` before pushing.
4. **Preview.** `bdnex komga push series:nains -n`.
5. **Push what you trust.** `bdnex komga push series:nains --fields summary,authors,releaseDate,isbn`, then without
   `--fields` when the titles are right too. Add `format:pdf` to the query to do only the PDFs.
6. **Look again.** `bdnex komga show series:nains`: every row says `same`. A second `push` sends nothing.

To undo a push, edit the field in Komga (the lock only keeps a rescan from replacing it) or push again after
fixing the library: `bdnex komga` never reads a comic file and never changes one.

## Which calls it makes

Checked against Komga's OpenAPI description (1.30): `POST /api/v1/books/list` to read the books (a server that
refuses it is read with the older `GET /api/v1/books`, which Komga 2.0 removes), `GET /api/v1/series/{id}`, and
`PATCH /api/v1/books/{id}/metadata` and `PATCH /api/v1/series/{id}/metadata` to write. Fields not sent are left alone.
Changing metadata needs an account with the ADMIN role. Logins: `X-API-Key` or HTTP Basic.

## How a book is found in Komga

Komga and bdnex may see the same folder under different paths (a container, another machine), so the path is not
used. A library file is paired with the Komga book that has **the same file name and the same size**. When a file
changed since Komga scanned it (another size), it is still paired if its name is unique on both sides **and the folder it
is in has the same name** (`01.cbz` of one series is not `01.cbz` of another: a generic name in another folder is left unpaired,
not guessed). Names are compared composed (`é`) and without case. When two books
share a name and size, the one whose folders end like the file's wins; a tie is left alone and counted as
ambiguous. The summary also counts the files Komga does not know yet: start a scan in Komga, then run it again.

## What is sent

| Book (Komga) | From the library |
|---|---|
| title, summary | the album's title and summary (the series' summary when the album's page has none) |
| number | the volume |
| release date | year, month and day (January and the 1st when unknown) |
| authors | writer, penciller, inker, colorist, letterer, cover artist, editor, translator and other credits, each with its role; names first name first (`Jean-Marc Rochette`), as in the `ComicInfo.xml` |
| ISBN, link | the ISBN, and the Bédéthèque page |
| tags | the album's genres, **added** to the tags Komga already has (yours are never removed; one spelling, Komga's) |

| Series (Komga) | From the library |
|---|---|
| title, publisher, language | those of its albums (the commonest title and publisher) |
| genres | every genre of its albums, **added** to the genres Komga already has (Komga's spelling wins; yours are never removed) |
| summary, link | the series page's summary, and its address |
| status | `En cours` is ongoing, `Terminée` ended, `Abandonnée` abandoned, `Suspendue` hiatus; any other word is not sent |
| total book count | the albums the series page lists that have a volume number (an integral or a special issue is not counted), so Komga can show "5 of 25" |

The series values need the series page: an album that is only linked (`bdnex ls partial:true`) has none of them, and
an album of a one-shot has no series. The status is only there when the page says it. A Komga series is a folder: when the
albums of one Komga folder belong to **several different series** (or are several one-shots), no series data is sent for it
(the report says so), since one title, summary and status would be wrong for some of its books. A status with a negation
(`Non terminée`) is not read as the word it contains.

**Doubtful matches are not pushed.** A file whose match waits for a look (`bdnex review`, `ls review:true`) is left out of
`push`, and the run says how many: a wrong match would put another album's title and credits in Komga, locked.
`--with-review` sends them anyway; `show` still lists them.

Only what differs from Komga's current value is sent, so a second run says `already up to date`. The fields sent are
**locked** (`komga.lock`, `--no-lock` to skip) so that a Komga rescan does not replace them with what it reads in the
file.

By default every field that differs is sent, **locked ones too**: a lock only keeps a Komga *rescan* from replacing a value with what the file says
(Komga's own screens and API still change it), and bdnex's own earlier pushes set those locks, so a corrected value must be able to replace
the old one. Set `komga.keep_locked: true` in the configuration to leave existing locked book and series fields alone in every push.
On the command line, `--keep-locked` and `--no-keep-locked` override that setting for one run. The summary says how
many were left (`N field(s) locked in Komga left alone`), and a preview names them. A push is not one transaction (Komga takes one request per book or series): what was sent stays, it stops after
five failures in a row (a server that is down), and running it again finishes the rest, since it only sends what still differs.

Note that, for a book, the roles the library has names for (writer, penciller...) are replaced by the library's list (a role
Komga holds that the library has no names for, a colorist added there, stays), and that your own edits in Komga for the same
fields are overwritten and locked by default. With `komga.keep_locked` enabled, bdnex keeps all existing locks, including those from its own
earlier pushes: a field it sent and locked once is not corrected any more. So use it with `komga.lock: false`, which leaves your locks as the only ones (the
locks of earlier pushes stay until you take them off in Komga). Use `-n` first. bdnex never follows a redirect from Komga (your key would go with it): if
Komga answers with one, set `komga.url` to the address it redirects to. `komga.url` can not be changed from the settings page.

## From the web page

In the Library view, the **Komga** button of a file opens its book in Komga: the file is paired with a book by name and size, the same pairing `bdnex komga show` makes, and the page is `<komga.url>/book/<id>`. The album window of the Albums view has the same button for each of its files, and the Library toolbar's **Actions ▾** sends the metadata of the ticked files, or of the whole view, to Komga (a preview first). The button carries Komga's own icon (MIT license, kept next to the picture in `bdnex/api/static/komga-logo.LICENSE.txt`). Without `komga.url` and `komga.api_key` the button says what to put, and links to the Settings page. The list of Komga's books is read in the background (when the server starts and when the Library opens), so the button answers at once; if it is still being read, the button says so and tells you when to click. For a quick look at a file's first pages, the page has its own basic reader ([The web page](webapp.md)); Komga stays the place to read.

## From the web page

```{how} web
```

In the Library, **Actions ▾ → Send the metadata to Komga** works on the ticked files, or on the whole view. It is `bdnex komga push`, so the same
rules hold: **Preview** first, then **Run for real**; only what differs is sent; files whose match waits for a review are left out. It needs
`komga.url` and a login in the configuration. To keep locked fields in every push, turn on `komga.keep_locked` in Settings.

Komga refuses a whole update for one invalid value, so an ISBN is sent only when it is a valid one (an ISBN-10 is sent as its ISBN-13); if Komga
still refuses a field, that field is left out and every other valid field is still sent (when Komga does not say which field is bad, each is tried
on its own to find it). What was left out is listed, and the log (`-v`, `--log-file`) records the field and Komga's answer.

## What you have read

With Komga set up (`komga.url` and a login), the Library of the web page shows a small eye on the files you read in Komga, a lighter
one on those you are in the middle of (hover it for the page), and the Filters have a group **Read**: read, reading, unread.

There is nothing to run and nothing is stored: it comes with the list of books bdnex already reads from Komga, so it can be a few
minutes behind. It is the reading of the account bdnex logs in with, and only for files bdnex can pair with a book (same file name and size).
