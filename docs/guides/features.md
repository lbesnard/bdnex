# Features by tool

bdnex has two ways in. This table says what each one can do.

- **CLI**: a command you type (the command is shown). It is the core: everything the page does, it does by running these.
- **Web**: the page of `bdnex serve`. Reading is always on; changing needs `api.allow_changes` ([the web page](webapp.md)).

The same two tags, **CLI** and **WEB**, sit on the right of the section titles of the guides, so you can see at a glance where a step can be done.

✅ = available, ➖ = not available there.

## Import and match

Read more: [Importing](importing.md), [The workflow](workflow.md), [Install with Docker](docker.md) for the web page in a container.

| Feature | CLI | Web |
|---|---|---|
| Download the album list (sitemaps) | `init` | ✅ task |
| Keep the whole catalogue (pages, covers) | `init --mirror` | ➖ |
| Import and match files, ask on doubt | `import` | ✅ task, questions answered on the page |
| Import without questions (strong matches only) | `import --auto=all` | ✅ task (set "never ask") |
| Record files as they are, no matching | `import --as-is` | ✅ task |
| Rebuild the albums from stored pages, offline | `import --reparse` | ✅ task |
| Watch the import folders | `import --sources` | ✅ `watch.enabled` |
| Add files from outside the collection | `import` (`import.outside`) | ✅ task |

## Check the matches

Read more: [Checking the matches](checking-matches.md), [Duplicates, versions and the trash](versions.md), [Comic Vine](comicvine.md).

| Feature | CLI | Web |
|---|---|---|
| Go through the doubtful matches | `review` (one file at a time) | ✅ Review view: keep or unlink |
| Settle matches by rule | `review --auto` | ➖ |
| See the whole collection as a folder tree, coloured by what needs a look | ➖ | ✅ Library view |
| Filters (colour, link, review, quality, size, genre, author...) | `ls` terms | ✅ Library view |
| Choose the table's columns | ➖ | ➖ |
| Compare the file's cover with the album's | `check --matches`, `candidates --cover` | ✅ Review view |
| Confirm many matches at once by comparing covers (pairs side by side) | ➖ | ✅ Library, fourth view button |
| Choose which edition (original, reprint) a file is | `check --editions` (`--fix` records the clear ones) | ✅ file card, *Choose the edition…* |
| Search another album, link by address, link a whole series | `import --album` (one file) | ✅ Library view |
| Link a file to Comic Vine | `import --album ADDRESS` (one issue) | ✅ Library view (an issue, or a whole volume) |
| Candidates for a file | `candidates` | ✅ Library view |
| Confirm a match | `mark`, `review` | ✅ Library view |
| Mark (tick) several files | `mark` | ✅ Library view (tick) |
| Duplicates side by side: keep one, both, or as a version | `duplicates` (lists), the import asks | ✅ Duplicates view |
| Let an AI sort the copies of one book: the best kept, the others to the trash once you confirm | `duplicates --ai`, `--ai --apply` | ✅ Duplicates view |
| Delete a file to the trash | `trash` | ✅ Library (a file's card) |

## Look at the library

Read more: [Querying the library](queries.md), [Maintaining](maintaining.md#series-what-you-have-and-what-is-missing).

| Feature | CLI | Web |
|---|---|---|
| Search and list albums and files | `ls` | ✅ Library (with its search box) |
| Cover wall | ➖ | ✅ |
| A series and its volumes (owned, missing); say a series is complete | `series`, `series NAME --complete` | ✅ Series view |
| Shopping list of missing volumes | `missing` | ✅ Missing view |
| Mark a file as a favorite (♡), list the favorites | `mark`, `ls attr:favorite` | ✅ Library heart, Mark as favorite, filter Favorite |
| Wish for the albums of a bdgest.com Top 5 (a month, every month of a year, a whole year), after unticking what you do not want | `wish top 09/2026` | ✅ Wishlist: Add from BDGest tops |
| Wishlist: albums you want and do not have yet (offline; their details are read afterwards, and a file you get for one clears it) | `wish` | ✅ Wishlist view |
| Statistics (formats, sizes, by genre, year...) | `stats --by` | ✅ Overview |
| Health report (damaged files, doubtful covers, albums to fetch) | `check` | ✅ Health view |
| Series status (ongoing, finished, suspended, abandoned) | – | ✅ Status filter |
| Quality (low resolution files) | `check --quality` | ✅ Quality filter, and a task that measures |

## Change the library

Read more: [Editing and maintaining](maintaining.md), [Configuration](configuration.md).

| Feature | CLI | Web |
|---|---|---|
| Edit the metadata of an album | `edit` | ✅ |
| New volume takes the collection you set by hand on its series (asked) | import asks; `check --inherit` | ✅ filters *to inherit*, *values differ* |
| Edit many albums at once (a penciller, a publisher...) | `edit` with a query | ✅ tick files in Library, or search and press "Edit all N of this search…"; credit fields suggest existing people |
| Merge, rename or split people (authors written several ways) | ➖ | ✅ People view (remembered for later imports) |
| Undo and redo an edit of the library | ➖ | ✅ ↶ ↷, Ctrl-Z |
| Series or one-shot, collection, category by hand | `edit` | ✅ |
| Read files again after another tool changed them | `update` | ✅ task |
| Fix what `check` finds | `check --fix` | ✅ task |
| Empty the library | `reset` | ✅ task |
| Configuration | `config` | ✅ Settings view |

## Change the files

Read more: [Writing tags and organising files](writing.md), [Safe workflows](safe-workflows.md).

| Feature | CLI | Web |
|---|---|---|
| Write `ComicInfo.xml` into the files | `write` | ✅ Library Actions (ticked files or a view), task |
| Rename and move into the collection tree (the path templates) | `move` | ✅ Library Actions or task; templates edited in Paths |
| Repair a damaged archive | `repair` | ✅ task |
| Convert PDF to CBZ | `convert` | ✅ task |
| Take back a write, a move or a conversion | `undo` | ✅ task (moves) |
| List, restore or empty the trash | `trash` | ✅ Trash view |
| Tell the library the collection moved | `relocate` | ✅ task |

## Other programs and setup

Read more: [Komga](komga.md), [The web page and API](api.md), [Configuration](configuration.md).

| Feature | CLI | Web |
|---|---|---|
| Compare with and send metadata to Komga (only what differs) | `komga show`, `komga push` | ✅ Library Actions, task; *Komga* button opens a book there |
| Serve the web page | `serve` | (this is it) |
| Short commands of your own | `aliases` | ➖ |
| Tab completion | `completion` | ➖ |

The how-to page [How do I…?](cookbook.md) uses the same two tags on every title.
