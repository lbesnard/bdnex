# Features by tool

bdnex has three ways in. This table says what each one can do.

- **CLI**: a command you type (the command is shown). Everything is here, and it is the one for scripts and whole libraries.
- **TUI**: the review screen, `bdnex` alone in a terminal. Made for looking at your files and fixing them as you go.
- **Web**: the page of `bdnex serve`. Reading is always on; changing needs `api.allow_changes` ([the web page](webapp.md)).

The same three tags, **CLI**, **TUI** and **WEB**, sit on the right of the section titles of the guides, so you can see at a glance where a step can be done.

✅ = available, ➖ = not available there (use the tool in the CLI column).

## Import and match

Read more: [Importing](importing.md), [The workflow](workflow.md), [Install with Docker](docker.md) for the web page in a container.

| Feature | TUI | CLI | Web |
|---|---|---|---|
| Download the album list (sitemaps) | ➖ | `init` | ✅ task |
| Keep the whole catalogue (pages, covers) | ➖ | `init --mirror` | ➖ |
| Import and match files, ask on doubt | ✅ (the welcome widget, on an empty library) | `import` | ✅ task, questions answered on the page |
| Import without questions (strong matches only) | ➖ | `import --auto=all` | ✅ task (set "never ask") |
| Record files as they are, no matching | ➖ | `import --as-is` | ✅ task |
| Rebuild the albums from stored pages, offline | ➖ | `import --reparse` | ✅ task |
| Watch the import folders | ➖ | `import --sources` | ✅ `watch.enabled` |
| Add files from outside the collection | ➖ | `import` (`import.outside`) | ✅ task |

## Check the matches

Read more: [Checking the matches](checking-matches.md), [Duplicates, versions and the trash](versions.md), [Comic Vine](comicvine.md).

| Feature | TUI | CLI | Web |
|---|---|---|---|
| Go through the doubtful matches | ✅ | `review` (one file at a time) | ✅ Review view: keep or unlink |
| Settle matches by rule | ➖ | `review --auto` | ➖ |
| See the whole collection as a folder tree, coloured by what needs a look | ✅ | ➖ | ✅ Library view |
| Filters (colour, link, review, quality, genre, author...) | ✅ | `ls` terms | ✅ Library view |
| Choose the table's columns | ✅ | ➖ | ➖ |
| Compare the file's cover with the album's | ✅ `c` | `check --matches`, `candidates --cover` | ✅ Review view |
| Confirm many matches at once by comparing covers (pairs side by side) | ➖ | ➖ | ✅ Library, fourth view button |
| Choose which edition (original, reprint) a file is | ✅ `I` | `check --editions` (`--fix` records the clear ones) | ✅ file card, *Choose the edition…* |
| Search another album, link by address, link a whole series | ✅ | `import --album` (one file) | ✅ Library view |
| Link a file to Comic Vine | ✅ | ➖ | ✅ Library view |
| Candidates for a file | ✅ | `candidates` | ✅ Library view |
| Confirm a match | ✅ | `mark`, `review` | ✅ Library view |
| Mark (tick) several files | ✅ | `mark` | ✅ Library view (tick) |
| Duplicates side by side: keep one, both, or as a version | ✅ `G` | `duplicates` (lists), the import asks | ✅ Duplicates view |
| Delete a file to the trash | ✅ | `trash` | ✅ Files view |

## Look at the library

Read more: [Querying the library](queries.md), [Maintaining](maintaining.md#series-what-you-have-and-what-is-missing).

| Feature | TUI | CLI | Web |
|---|---|---|---|
| Search and list albums and files | ✅ | `ls` | ✅ Library (with its search box) and Files views |
| Cover wall | ➖ | ➖ | ✅ |
| A series and its volumes (owned, missing); say a series is complete | ✅ | `series`, `series NAME --complete` | ✅ Series view |
| Shopping list of missing volumes | ➖ | `missing` | ➖ |
| Mark a file as a favorite (♡), list the favorites | ➖ | `mark`, `ls attr:favorite` | ✅ Library heart, Mark as favorite, filter Favorite |
| Wish for the albums of a bdgest.com Top 5 (a month, every month of a year, a whole year), after unticking what you do not want | ➖ | `wish top 09/2026` | ✅ Wishlist: Add from BDGest tops |
| Wishlist: albums you want and do not have yet (offline; their details are read afterwards, and a file you get for one clears it) | ➖ | `wish` | ✅ Wishlist view |
| Statistics (formats, sizes, by genre, year...) | ➖ | `stats --by` | ✅ Overview |
| Health report (damaged files, doubtful covers, albums to fetch) | ✅ | `check` | ✅ Health view |
| Quality (low resolution files) | ✅ | `check --quality` | ➖ |

## Change the library

Read more: [Editing and maintaining](maintaining.md), [Configuration](configuration.md).

| Feature | TUI | CLI | Web |
|---|---|---|---|
| Edit the metadata of an album | ✅ | `edit` | ✅ |
| New volume takes the collection you set by hand on its series (asked) | ✅ filters *to inherit*, *values differ* | import asks; `check --inherit` | ➖ |
| Edit many albums at once (a penciller, a publisher...) | ✅ `E` | `edit` with a query | ✅ tick files in Library, or search and press "Edit all N of this search…"; credit fields suggest existing people |
| Merge, rename or split people (authors written several ways) | ➖ | ➖ | ✅ People view (remembered for later imports) |
| Undo and redo an edit of the library | ✅ `z` | ➖ | ✅ ↶ ↷, Ctrl-Z |
| Series or one-shot, collection, category by hand | ✅ | `edit` | ✅ |
| Read files again after another tool changed them | ➖ | `update` | ✅ task |
| Fix what `check` finds | ✅ | `check --fix` | ✅ task |
| Empty the library | ➖ | `reset` | ✅ task |
| Configuration | ➖ | `config` | ✅ Settings view |

## Change the files

Read more: [Writing tags and organising files](writing.md), [Safe workflows](safe-workflows.md).

| Feature | TUI | CLI | Web |
|---|---|---|---|
| Write `ComicInfo.xml` into the files | ✅ Actions (a view or a collection) | `write` | ✅ Library Actions (ticked files or a view), task |
| Rename and move into the collection tree (the path templates) | ✅ Actions | `move` | ✅ Library Actions or task; templates edited in Paths |
| Repair a damaged archive | ✅ | `repair` | ✅ task |
| Convert PDF to CBZ | ➖ | `convert` | ✅ task |
| Take back a write, a move or a conversion | ✅ | `undo` | ✅ task (moves) |
| List, restore or empty the trash | ✅ (delete) | `trash` | ✅ Trash view |
| Tell the library the collection moved | ➖ | `relocate` | ✅ task |

## Other programs and setup

Read more: [Komga](komga.md), [The web page and API](api.md), [Configuration](configuration.md).

| Feature | TUI | CLI | Web |
|---|---|---|---|
| Compare with and send metadata to Komga (only what differs) | ✅ Actions | `komga show`, `komga push` | ✅ Library Actions, task; *Komga* button opens a book there |
| Serve the web page | ➖ | `serve` | (this is it) |
| Short commands of your own | ➖ | `aliases` | ➖ |
| Tab completion | ➖ | `completion` | ➖ |

The how-to page [How do I…?](cookbook.md) uses the same three tags, **CLI**, **TUI** and **WEB**, on every title.
