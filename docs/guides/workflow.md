# The workflow: import, then review

Two tools do most of the work. **`bdnex import`** links your files to Bédéthèque albums, in bulk. **`bdnex`** (the review screen) is where you
look at the result, fix what is wrong and organise the collection. Everything else (`write`, `move`, `check`...) is a step you run when you
are happy with what you see.

![The review screen: the folder tree, the filters, the files with their album and how sure the match is, and the details of the file under the cursor](../_static/screens/review-screen.png)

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

```{how} cli tui
```

Matching works from names. When you already know the page, you can say it yourself instead of searching:

- **Bédéthèque**: for one file, `bdnex import --album https://www.bedetheque.com/BD-...-245127.html file.cbz` (the number at the end of the address,
  `245127`, works too). Nothing is asked, and a file that was already imported is redone. In the review screen it is **`i`**
  (an album's address or number) and, for a whole folder, **`a`** (the address of the series page).
- **bdtheque.com**: the address of a *series* page, with `--album` or **`i`**.
- **Comic Vine**: for American and English comics that Bédéthèque does not have. It cannot be matched by name, but it can be
  **searched**: in the review screen, **`o`** (or **`a`**) then **`F4`**, type the name, and the issues are matched to the files by
  number (or give the address of an issue or a volume with **`i`**). It needs an API key: see [Comic Vine](comicvine.md).

## 3. Review: look, fix, confirm

```{how} tui
```

```bash
bdnex                      # the first time
bdnex --continue           # every time after: back where you were
```

`--continue` opens the screen as you left it: the folder or filters you were looking at (and the page), the sort, what you typed in the
find boxes, the ticks, and the query you started with. The columns and the size of the panes are always kept.

The screen opens on the files that need a look first (doubtful matches, then files with no album). The left panel is the whole
collection: **folders** ({red}`red` where something is doubtful, {green}`green` when you confirmed everything), the **organised** tree (where
`bdnex move` would put the files) and **filters** (author, series, genre, link, review...).

What you do there:

- **Confirm** a match (`k`: the file turns {green}`green`), **unlink** a wrong one (`u`), or pick the right album (`o`, a search in the whole album list).
- **Edit** the metadata of one file, or of many at once (`e`, `E`): series, volume, collection, cycle, category, and *Version of the album*
  (dossier, cahier, black and white...). Restore puts a field back to what Bédéthèque says.
- **Duplicates** (`D`): the files of one album side by side; trash one, make one the main file, keep one as a version.
- **Find** a folder or file (`F`) or a filter value (`S`) as you type. Press `?` for every key.

### Fixing a whole folder at once

```{how} tui
```

Most collections have a folder per series with many albums in it, so you rarely fix files one by one. The routine:

1. Click a folder or subfolder in the left panel ({red}`red` means something there is doubtful). Its files, subfolders included, fill the table.
2. **`m`** marks every file on the screen (`space` one file, `Shift+↑ ↓` a run). With nothing marked, a key acts on the file under the cursor only.
3. Press the key for what you know:

| You know | Press | Result |
|---|---|---|
| the **series** (name, or the address of its page) | `a`, then the line marked `SERIES` | every file gets the album with its **volume number** (`T03`) |
| the series is on **Comic Vine** | `a`, then `F4`, type the name | the issues are matched to the files by number ([Comic Vine](comicvine.md)) |
| the **album** of one file | `i` (address) or `o` (search) | that file is linked |
| nothing: no site has it | `e` or `E` | one form for the series, a line per file for its volume |
| the files are **one-shots** (or the reverse) | `K` | series ⇄ one-shot |
| the series is right, a detail is wrong | `E` | publisher, collection, category... on all files; **Restore** puts the site's value back |
| the **collection** (or cycle) is odd and gives a bad destination path | `E`, **Clear** on that row | the value is emptied on all marked files, and, when your `paths.series` template uses `%ifdef{collection,$collection}`, its folder level is left out ([Writing](writing.md)) |
| a file is only another edition | `e`, *Version of the album* | linked as a version ([Versions](versions.md)) |

4. **Check the table** the screen shows: every file next to the album it would get ("Nains: 12 of 12 files find their volume"). **Enter** on a
   file picks another album for it by hand, **x** leaves it out, **y** links. Nothing is linked before you do.
   The question waits behind a {red}`red` **N questions waiting · w** badge until you open it.
5. **`k`** confirms the marked files ({green}`green`). Next {red}`red` folder.

```{important}
**Tip: check a series' metadata before you write or move.** Select all of its albums with **`m`**, then press **`e`** (with several files marked it opens the one form
for all of them; `E` does the same) and look at each row:

- **Collection** (and cycle): Bédéthèque is not always consistent, so the same series can carry a collection that varies from album to
  album, or one that does not fit your tree. If it is wrong, **Clear** it on that row, or set one value for the whole series.
- **Series**: rename it when the site's name differs from the one you want your folders to have.
- **Destination path**: the series name and the collection are part of the path `bdnex move` builds (`paths.series`). Check the
  destination of the files (the **Organised** tab of the left panel shows where each file would go) before you write or move anything.
```

A file whose volume the series does not have is left as it is, and the question says how many. Files that already have a site album cannot be
written by hand: unlink them (`u`) or use `E`. Comic Vine reads the volume with one request, then asks before it reads each issue.

Every decision is saved at once. You can close the screen at any time; it remembers its columns and panes, and the album pages and covers
it needs are downloaded in the background while you work. See [Checking matches](checking-matches.md) for every key.

## 4. Write and move, when you are happy

```{how} cli tui web
```

In the review screen, **W** (write) and **M** (move) act on the files of the view you are looking at: a folder, a filter, what you ticked (every
page of it), and **H** (repair) rebuilds the damaged ones. The **☰ Actions** panel has them too. A window says
what would change, and **Do it** does it. At the top of the window a choice says **this view** or **the whole collection**. The **☰ Actions** chip at the top (key **A**) lists these and a few more (measure the quality, read changed files again, undo the last delete or move). To find the damaged
files first, use the **damaged** filter (group *Other*). The same from the command line, for the whole library or a query:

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
`bdnex komga push` sends only what differs (`-n` first, to preview). It also works from the review screen's **Actions** panel and from
the web page. See [Komga](komga.md).
```

### New volumes and the collection you set by hand

What you set by hand (a collection, a cycle, a category) is kept **on each album**. A volume that arrives later is a new album: it gets
the site's own value, which may be the inconsistent one you corrected. bdnex helps, and never decides alone:

- At the end of an import, for each series whose **other albums agree** on one hand-set value, it **asks**: "Nains: your other albums have the
  collection "X". Use it for 2 albums that have none?" Say no and it will not ask again for those albums. With `--auto=all`, `--unattended`
  or no terminal it asks nothing and only says how many albums could.
- When the albums of a series hold **several** values, nothing is chosen for you: it warns, and the series waits for your check.
- Later, or if you said no: `bdnex check --inherit` lists them (`--fix` asks, series by series), and the review screen has two filters in the group
  **Other**: **to inherit** (the albums that lack the value), **values differ** (the series to check: select them with `m`, then `e`), **tags to write** (the album changed since the file's tags were written: `bdnex write` it again) and **Komga to update** (it changed since `bdnex komga push`).

```{important}
Without any of this, the **Added** filter (last 7 days) plus `m` and `e` always sets a value on all the new albums at once. For a
series that really spans several collections, answer no, and set each by hand.
```

```{important}
**Preview, write, and take back.** `-n` shows what `write` and `move` would do and changes nothing. A real run can be taken back with
`bdnex undo` (or **U** in the review screen): see [Taking a run back](writing.md#taking-a-run-back-bdnex-undo). Back up your library database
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
bdnex --continue                      # in the screen: Filters, Added, "last day" (or "last 7 days") shows exactly what just came in
```

`--auto=all` applies the strong matches and leaves the others for the review, as in step 2. Files already imported are skipped, so it is safe to
run as often as you like (`bdnex serve` can also watch the folder for you: see [Importing](importing.md#watching-the-sources-watchenabled)).
In the **Added** filter, confirm what is right (`k`), fix what is not (`o`, `e`), and the folder tree shows where the new files went.
`mode: copy` keeps the originals: they are never changed or removed.

## And after

- Two versions of a book, a replaced file, a wrong match found later: [Versions](versions.md), [Checking matches](checking-matches.md).
- Which tool does what: [Features by tool](features.md), and every entry of [How do I…?](cookbook.md) is tagged **CLI** (a command), **TUI** (the review screen) or both.
