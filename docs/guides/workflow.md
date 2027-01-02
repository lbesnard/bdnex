# The workflow: import, then review

Two steps do most of the work. **Import** links your files to Bédéthèque albums, in bulk. **The Library** of the web page is where you look at
the result, fix what is wrong and organise the collection. Writing tags, moving files and the rest are steps you run when you are happy with
what you see. Everything starts from the command line (`bdnex ...`), and the web page runs the same commands.

![The Library of the web page: folders coloured by what they need, and the files with their album](../_static/screens/web-library.png)

## 1. Set up, once

Not installed yet? See [Install](install.md) (or [Docker](docker.md)). The same path on the web page and in the terminal: [Features by tool](features.md).

```bash
bdnex config --edit        # the first time it creates ~/.config/bdnex/bdnex.yaml: set `collection_path` to your comics folder
bdnex init                 # download the album list (about a minute, 70 MB)
```

`bdnex config --path` prints where the file is and `bdnex config --defaults` lists every option ([Configuration](configuration.md)).

`bdnex init` is the one thing every other step needs: file names are matched against that list, offline. (`bdnex import` offers to run it
if you forgot, but it is easier to follow when you do it first.)

## 2. Import: link everything, ask nothing

```{how} cli web
```

For a collection that already has some order (folders by series, names with a volume number):

```bash
bdnex import -n ~/comics                        # preview: what would be matched, nothing changes
bdnex import --match --auto=all ~/comics        # link the files that match well; never asks; no page is requested
```

`--match` links each file to an album using only the album list, so it takes seconds, not days. `--auto=all` applies only the **strong**
matches that nothing contradicts; every other file is **recorded in the library with no album** and left for the review (it shows red). Nothing is moved
or written yet: your files are not changed.
It is safe to run again, and to stop with Ctrl-C.

```{important}
Step 2 changes **nothing** on your disk: it only fills the library. `--auto=all` never applies a medium match, and never asks. A wrong match
costs more than a missing one, so what is not sure waits for you in step 3.
```

### Album pages: where the details come from

```{important}
Matching works offline, from the album list. The **details** of an album (authors, publisher, ISBN, summary, genres, and so the
`ComicInfo.xml` tags) come from its page, and **bedetheque.com blocks scripted page requests**. To read the pages, bdnex needs a
**[FlareSolverr](https://github.com/FlareSolverr/FlareSolverr) instance** (or several: pages then come faster) whose address you put in
`fetch.endpoint`. Without one, you save the pages yourself, as below.
```

Without the page, an album is still imported from the list (series, volume, title, series or one-shot) and shown as *matched*, with
`[not fetched]` in `bdnex ls` (`bdnex ls complete:false` lists them). To complete them, either:

- **save the album page from your browser** (Ctrl+S, "Web page, HTML only") into `~/.local/share/bdnex/pages/` (`bedetheque.pages_dir`)
  under any name that ends with the album id (`BD-Nains-Tome-1-Redwin-de-la-Forge-245127.html`, or just `245127.html`), then run
  `bdnex import --fetch`;
- or let bdnex **fetch them through a [FlareSolverr](https://github.com/FlareSolverr/FlareSolverr) instance** (or several): give its
  address in `fetch.endpoint`, see *Page fetching* in [Configuration](configuration.md).

Pages are stored in the library: each is read once, and `bdnex import --reparse` can rebuild the albums from them later, offline.
`bdnex import ~/comics` (no `--auto`) asks about each match instead; [Importing](importing.md) explains the two steps (match, fetch) and every question.

### When you know the album: give its address

```{how} cli web
```

Matching works from names. When you already know the page, you can say it yourself instead of searching:

- **Bédéthèque**: for one file, `bdnex import --album https://www.bedetheque.com/BD-...-245127.html file.cbz` (the number at the end of the address,
  `245127`, works too). Nothing is asked, and a file that was already imported is redone. On the web page it is **Match with a different album…**,
  which takes an album's address or number, or the address of a series page (each ticked file then gets its volume).
- **BnF**, the French national library: for the French books Bédéthèque does not have. Search it by words or ISBN on the web page, or give the address of a book
  (`https://catalogue.bnf.fr/ark:/12148/cb…` or `isbn:…`, which takes the first book found).
- **bdtheque.com**: the address of a *series* page, in the same two places.
- **Comic Vine**: for American and English comics that Bédéthèque does not have. It cannot be matched by name, but it can be searched or given by
  address in the same window. It needs an API key: see [Comic Vine](comicvine.md).
- **Grand Comics Database** (GCD): comics of every country, also magazines and small publishers. Search a series by name on the web page, or give the address of an issue
  or of a series (`https://www.comics.org/issue/…/`, `https://www.comics.org/series/…/`). Each file gets the first printing of its number. The site answers 30 requests an hour;
  with a free account, put your token in `plugins: gcd: token:` for 2000 a day.

## 3. Review: look, fix, confirm

```{how} web
```

```bash
bdnex serve --allow-changes      # then open http://localhost:8765/
```

Open **Library**. The left side is the whole collection: **folders** ({red}`red` where something is doubtful, {green}`green` when you confirmed
everything) and **filters** (author, series, genre, link, review...). The **Review** view goes through the doubtful matches alone, one card at a time.

What you do there:

- **Confirm** a match (the file turns {green}`green`), **unlink** a wrong one, or **Match with a different album…** (a search of the whole album list).
- **Edit** the metadata of one file, or of many at once: series, volume, collection, cycle, category, and *Version of the album* (dossier, cahier,
  black and white...). **Restore** puts a field back to what Bédéthèque says.
- **Duplicates**: the files of one album side by side; keep one, make one a spare version or a version of its own, or trash it.
- **Compare covers** in pairs (the fourth view button) and confirm a whole page of matches at once.

### Fixing a whole folder at once

```{how} web
```

Most collections have a folder per series with many albums in it, so you rarely fix files one by one. The routine:

1. Click a folder in the left panel ({red}`red` means something there is doubtful). Its files, subfolders included, are listed.
2. Tick the files (the box at the top left of the list ticks every one of the selection).
3. Use the button for what you know:

| You know | Use | Result |
|---|---|---|
| the **series** (its name, or the address of its page) | **Match the N ticked with an album…**, pick the series | every file gets the album with its **volume number** (`T03`) |
| the series is on **Comic Vine** | the same window, **Comic Vine** | the issues are matched to the files by number ([Comic Vine](comicvine.md)) |
| nothing: no site has it | **Edit the N ticked…** | one form for the series, a volume per file |
| the series is right, a detail is wrong | **Edit the N ticked…** | publisher, collection, category... on all files; **Restore** puts the site's value back |
| the **collection** (or cycle) is odd and gives a bad destination path | the same form, **Clear** on that row | the value is emptied on all of them, and, when your `paths.series` template uses `%ifdef{collection,$collection}`, its folder level is left out ([Writing](writing.md)) |
| a file is only another edition | **Another version…** | linked as a version ([Versions](versions.md)) |

4. **Check the table** before linking: every file next to the album it would get. Untick a file to leave it, then **Link N files**.
5. **Confirm the N ticked** ({green}`green`). Next {red}`red` folder.

```{important}
**Tip: check a series' metadata before you write or move.** Tick all its albums, open **Edit the N ticked…** and look at each row:

- **Collection** (and cycle): Bédéthèque is not always consistent, so the same series can carry a collection that varies from album to
  album, or one that does not fit your tree. If it is wrong, **Clear** it on that row, or set one value for the whole series.
- **Series**: rename it when the site's name differs from the one you want your folders to have.
- **Destination path**: the series name and the collection are part of the path `bdnex move` builds (`paths.series`). The **Paths** view and each
  file's card show where a file would go: check that before you write or move anything.
```

A file whose volume the series does not have is left as it is, and the window says so. Every change is saved at once, and **↶ ↷** (Ctrl-Z,
Ctrl-Y) take it back. See [Checking matches](checking-matches.md).

## 4. Write and move, when you are happy

```{how} cli web
```

In the Library, **Actions ▾** writes, moves or repairs the files you ticked, or everything in the view (a folder, a filter) when none is ticked.
**Preview** says what would change; **Run for real** does it. To find the damaged files first, use the **damaged** filter. The same from the
command line, for the whole library or a query:

```bash
bdnex write -n        # preview the tags that would be written into the files
bdnex write           # write ComicInfo.xml into the files, where they are
bdnex move -n         # preview the new places
bdnex move            # write the tags AND rename the files into the tree of your `paths` templates
```

`write` puts the metadata in the files and leaves them where they are. `move` does that too and then renames and moves them into
the tree (so `bdnex move` alone is enough when you want both). Both take a query, so you can do a series, or what you just confirmed:
`bdnex move series:tintin`.

```{important}
**Push the metadata to Komga.** Komga ignores the tags inside a PDF, and a reader only sees what you wrote in the files. Once the
library is right, `bdnex komga show` compares what Komga holds with what bdnex knows, field by field (it only reads), and
`bdnex komga push` sends only what differs (`-n` first, to preview). It also works from the Library's **Actions** menu. See [Komga](komga.md).
```

### New volumes and the collection you set by hand

What you set by hand (a collection, a cycle, a category) is kept **on each album**. A volume that arrives later is a new album: it gets
the site's own value, which may be the inconsistent one you corrected. bdnex helps, and never decides alone:

- At the end of an import, for each series whose **other albums agree** on one hand-set value, it **asks**: "Nains: your other albums have the
  collection "X". Use it for 2 albums that have none?" Say no and it will not ask again for those albums. With `--auto=all`, `--unattended`
  or no terminal it asks nothing and only says how many albums could.
- When the albums of a series hold **several** values, nothing is chosen for you: it warns, and the series waits for your check.
- Later, or if you said no: `bdnex check --inherit` lists them (`--fix` asks, series by series), and the Library has filters in the group
  **Other**: **to inherit** (the albums that lack the value), **values differ** (the series to check: tick them, then **Edit**), **tags to write** (the
  album changed since the file's tags were written: `bdnex write` it again) and **Komga to update** (it changed since `bdnex komga push`).

```{important}
Without any of this, the **Added** filter (last 7 days), ticking all and **Edit** always set a value on all the new albums at once. For a
series that really spans several collections, answer no, and set each by hand.
```

```{important}
**Preview, write, and take back.** `-n` shows what `write` and `move` would do and changes nothing. A real run can be taken back with
`bdnex undo` (or the undo task on the web page): see [Taking a run back](writing.md#taking-a-run-back-bdnex-undo). Back up your library database
before a big run ([Safe workflows](safe-workflows.md)).
```

### What do I still miss? What is in my library?

```{how} cli
```

```bash
bdnex missing                 # the volumes of your series you do not have yet, as a shopping list (--as list|markdown|csv|json)
bdnex missing --new           # only what appeared in your series in the last 60 days
bdnex stats --by genre        # bars: how much the library holds, by genre, year, format, publisher...
```

`missing` reads the series pages (`bdnex import --fetch`), so a series whose page was not read is counted at the end, not listed. See
[Maintaining](maintaining.md#series-what-you-have-and-what-is-missing); `stats` is in [Querying](queries.md).

## 5. Later: new albums from a folder

```{how} cli web
```

Once the library is in order, new files arrive in a download folder or a NAS inbox. List that folder once as an import **source** in
`bdnex config --edit` (`import.sources`, `mode: move` or the read-only `mode: copy`: see [Importing](importing.md#your-collection-and-where-new-files-come-from)).

Then, each time something new arrives:

```bash
bdnex import --sources --auto=all     # match the new files, tag them, put them in the collection; never asks
```

`--auto=all` applies the strong matches and leaves the others for the review, as in step 2. Files already imported are skipped, so it is safe to
run as often as you like (`bdnex serve` can also watch the folder for you: see [Importing](importing.md#watching-the-sources-watchenabled)).
In the Library, the **Added** filter (last day, last 7 days) shows exactly what just came in: confirm what is right, fix what is not.
`mode: copy` keeps the originals: they are never changed or removed.

## And after

- Two versions of a book, a replaced file, a wrong match found later: [Versions](versions.md), [Checking matches](checking-matches.md).
- Which tool does what: [Features by tool](features.md), and every entry of [How do I…?](cookbook.md) is tagged **CLI** (a command), **WEB** (the web page) or both.
