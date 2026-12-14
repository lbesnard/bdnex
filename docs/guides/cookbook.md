# How do I…?

Short answers to the things you will actually want to do, with the commands. Every command has
`--help`, and `-n` (`--pretend`) shows what would happen without changing anything.

On the right of each title, a tag says **where** it is done:

- **CLI**: with a command you type in the terminal (the only way for some).
- **TUI**: in the review screen, `bdnex` (the way to do it while you look at your files; see [the workflow](workflow.md)).
- **WEB**: on the web page, `bdnex serve` (changes need `api.allow_changes`; see [the web page](api.md)).
- Several tags: any of them does it. The command is for a script or a whole library at once, the screen for looking as you go.

[Features by tool](features.md) lists everything in one table.

## …get started? Where do the sitemaps come from?

```{how} cli web
```

```bash
bdnex config --edit        # first time: set `collection_path` to your comics folder
bdnex init                 # download the album list (the Bédéthèque sitemaps), with a progress bar
bdnex import ~/comics      # match your files and read their album pages
```

`bdnex init` downloads the Bédéthèque **sitemaps** (the album list, 70 MB, about a minute) into the library; matching then works offline.
Run it again to pick up new albums. See [The album list](importing.md#the-album-list-bdnex-init).

## …find my configuration file?

```{how} cli web
```

```bash
bdnex config --path        # where it is   (default: ~/.config/bdnex/bdnex.yaml)
bdnex config --edit        # open it in $EDITOR
bdnex config --defaults    # every option with its default value
```

Your file only lists what you change. bdnex checks it on every start and tells you about
unknown options, wrong values, or a file written by an older version. See
[Configuration](configuration.md).

## …keep a second library (another database, another collection folder)?

```{how} cli tui
```

One config file per library, chosen with `$BDNEX_CONFIG`. The second file only lists what differs:

```yaml
# ~/.config/bdnex/kids.yaml
config_version: 2
library: ~/.local/share/bdnex/kids.sqlite     # its own database
collection_path: /media/comics/kids           # its own collection folder
cover:
  dir: ~/.local/share/bdnex/kids-covers       # its own covers
```

```bash
alias bdkids='BDNEX_CONFIG=~/.config/bdnex/kids.yaml uv run bdnex'    # one alias per library
bdkids init            # once: the album list is downloaded into this database
bdkids import --match --auto=all ~/comics/kids
bdkids review          # the title says "bdnex · kids.sqlite"
bdkids config --path   # which file this is (and whether it came from $BDNEX_CONFIG)
bdkids config --update # adds the options this file does not list yet; each file has its own
```

Give each library its own `collection_path` and `import.sources`, or the same folder would be imported into both. Without the variable,
bdnex uses `~/.config/bdnex/bdnex.yaml`, your first library. `bdnex serve` follows the variable too (use another `api.port` for a second page).

## …import my comics, and check each match myself?

```{how} cli web
```

```bash
bdnex import ~/comics
```

By default **you check every file**. The best match is pre-selected; press enter to accept, pick
another candidate, or skip. While you decide, the next files are already being matched in the
background, so you never wait for the matching. After the last decision, bdnex fetches the
album pages one by one (slowly on purpose) and completes the albums.

```bash
bdnex import --auto ~/comics     # strong matches (score >= match.strong_threshold) are applied
                                 # unasked; you are only asked about the doubtful ones
bdnex import --auto=all ~/comics # never ask: strong matches applied, the rest skipped (their covers vote at the end)
bdnex import -n ~/comics         # preview, change nothing
```

Details and the settings (`import.auto`, `import.workers`, `import.lookahead`) are in
[Importing](importing.md). Ctrl-C is safe at any time: every decision is already saved.

## …pick the album myself when the right one is not offered?

```{how} cli tui
```

In the match question, press **E** (*Enter a search in the album list...*). With `fzf`
installed (any recent version), it searches all ~370,000 albums as you type, ignoring case, starting from the
file's name. Without `fzf` you type a few words and filter their best hits. **O** (or Ctrl-O) opens the highlighted
album's page in your browser so you can check it before choosing. Esc goes back to the list. Pressed a wrong key? **B** goes back to the previous file and undoes what was decided for it.

## …import a folder that holds a series?

```{how} cli
```

Nothing to do for the usual case: a folder whose files are `T01`, `T02`, `T03`... is taken for a series and every
file is matched by volume number inside it. When the names do not make it obvious, bdnex lists the files and asks
*Is this one series?*. `bdnex import --series` assumes yes for every such folder; `--no-series` never groups. See
[Importing](importing.md#folders-with-several-files).

## …stop an import half way and continue later?

```{how} cli
```

Choose **Abort the import** in the match question (or press Ctrl-C while pages are being fetched). What you
decided is kept; run the same command again and it resumes from the file where you stopped. Files you
*skipped* stay skipped; the file you aborted on is asked about again.

## …import a very large collection quickly?

```{how} cli
```

Importing is two steps, **match** (file to album, offline, seconds) and **fetch** (read the album
pages, slow on purpose). Do the first now and the second whenever you like:

```bash
bdnex import --match --auto ~/comics     # link everything; no page is requested
bdnex import --fetch                     # later, as long as you like; Ctrl-C and resume
```

## …do the first import of a big, already tidy collection?

```{how} cli
```

Do it in two passes. The first one is slow and needs no attention; the second one is quick and is where you decide.

```bash
# pass 1: let it run, for days if need be (Ctrl-C and run it again whenever you like)
bdnex import --database-only --auto=all -vv ~/comics

# pass 2: forget the matches, keep everything downloaded, check them yourself
bdnex reset
bdnex import --database-only --auto ~/comics
```

Pass 1 matches every file by itself, reads the album pages and fills the library. It changes no comic file
(`--database-only`) and asks nothing (`--auto=all`): only the strong matches are applied, the files in the middle stay
skipped, and at the end of the run the covers of their best candidates decide some of them (the *cover vote*, see
[Importing](importing.md#the-cover-vote-deciding-what-the-title-could-not)). Most matches are right, and what matters is
that their pages and covers are now stored on your disk.

`bdnex reset` forgets the matches and keeps the stored pages and covers. Pass 2 matches again, but a page that is
already stored is read from disk, so it needs no network and no waiting. With `--auto`, strong matches are applied
without a question and you are asked only about the doubtful ones, which is the few percent that pass 1 got wrong.
Use `--no-auto` instead if you want to see every file. Only the right albums of those few files are new to the
cache, so those are the only requests.

Before you start pass 2:

- `reset` also forgets your `bdnex edit` changes and the files you skipped, so do it **before** you edit anything.
  It copies the database aside first (`.before-reset-<date>`).
- A wrong match in pass 1 only cost a download: nothing was written to a file.
- To see the doubtful ones without resetting, run `bdnex check --matches`: it weighs every match against its album
  page (credits, year, volume, the file's own tags) and lists the ones that look wrong (`--fix` flags them), then `bdnex review` goes
  through them with the two covers side by side (`bdnex candidates --low` lists the other albums each could be) (`bdnex import --select` redoes chosen files).

## …settle the doubtful matches (an older import's, or the flagged ones) without going through each?

```{how} cli
```

Before `--auto=all` became strict, it applied the matches in the middle (a score under `match.strong_threshold`)
without asking, and a cover check flags files whose cover is not like their album's. `bdnex review --auto` weighs all
of them (the album page's year and authors, the file's own tags, its cover against the saved cover, and the covers
of other candidates for the contradicted ones) and settles them by rule.

```bash
bdnex review --auto -n                # confirmed, contradicted (switched or unlinked), unconfirmed; changes nothing
bdnex review --auto                   # settle them (asks once)
bdnex import --skipped --auto=all     # decide the unlinked ones again: strict, then the covers of the best candidates vote
```

The ones nothing confirms are left alone: no evidence is no reason to ask you. See
[Checking the matches](checking-matches.md).

## …go through thousands of doubtful matches without doing it one by one?

```{how} cli tui
```

```bash
bdnex --batch 50                      # a table of the next 50, folder by folder; each decision is saved at once
bdnex --unmatched                     # with the files that have no album
```

`k` keeps, `u` unlinks, `o` searches another album (`O` for fzf), `c` shows the file's cover next to the album's, `p` copies or opens the album's
page, `space` marks files and `a` gives them all the album of one series by volume number, a click on a header sorts. Stop with `q`
and come back later: you continue with the files not checked yet. See [the table](checking-matches.md#the-review-screen-bdnex).

## …shorten a command I type often?

```{how} cli
```

Add an alias to your configuration (`bdnex config --edit`): `aliases: ["settle-doubtful-matches = review --auto  # what it does"]`.
Then `bdnex settle-doubtful-matches -n` is `bdnex review --auto -n`, and `bdnex --help` lists it with its explanation. See [Aliases](configuration.md#aliases-commands-with-a-name-that-says-what-they-do).

## …import again? Redo a file?

```{how} cli
```

Running `bdnex import ~/comics` again is cheap: files already done are only counted, new files are matched, a skipped file is not asked again.
Plain `bdnex import` does the same on `collection_path`. How a step is skipped or redone: [Importing](importing.md#two-steps).

| I want to… | Command |
|---|---|
| import only the new files | `bdnex import ~/comics` |
| read the pages of albums that are only matched | `bdnex import --fetch` (or the same command again) |
| redo the match of a file that got the wrong album | `bdnex import --match --force file.cbz` (you choose again) |
| read the pages again from the site | `bdnex import --fetch --force ~/comics/Series/Nains` |
| redo everything for some files | `bdnex import --force file.cbz` |
| look again at the files I skipped | `bdnex import --skipped ~/comics` (or `bdnex init` first, if new albums may exist now) |
| see which files were already done | `bdnex import -v ~/comics` |

## …know how much of my library has been read?

```{how} cli
```

```bash
bdnex stats                 # albums complete (page read) or only matched, files by format and size
bdnex stats series:nains    # for part of it
bdnex stats --by publisher  # your albums by publisher, a bar each (--by decade, genre, author...)
bdnex ls partial:true -c    # how many albums still wait for their page
```

## …tell Komga (or anything else) every time I import or write?

```{how} cli
```

```yaml
hooks:
  after_import: ["bdnex komga push -y"]
```

See [Hooks](configuration.md#hooks-your-own-commands-after-bdnex-did-something): the command runs after an import that
linked files, never for a preview, and its failure never fails the import.

## …link a whole folder (a series) to its albums in a few keys?

```{how} tui
```

In `bdnex` (the screen): click the folder, **`m`** to mark all its files, **`a`** and pick the series (or `e` to write it by hand), answer yes, **`k`** to
confirm. The table of keys is in [Fixing a whole folder at once](workflow.md#fixing-a-whole-folder-at-once).

## …say which album a file is, when the match is wrong?

```{how} cli tui
```

```bash
bdnex candidates filename:valise            # the other albums that file could be (a query, not a path)
bdnex import --album 245127 ~/comics/La\ Valise.cbz
```

## …see what is in my library?

```{how} cli tui web
```

```bash
bdnex ls                              # albums
bdnex ls series:nains                 # a series;  author:uderzo  year:2010..2015  ^genre:humour
bdnex ls --long series:nains          # everything known about each album
bdnex ls --files series:nains         # the files instead of the albums
bdnex ls complete:false               # albums matched but whose page was not read yet
bdnex ls --unmatched                  # files with no album
bdnex ls --missing                    # files that are no longer on disk
bdnex ls --json 'Loup Noir'           # for scripts
```

The query language (accents and case are ignored, ranges, exact and regex matches, negation) is
in [Querying](queries.md).

## …write the metadata into my files, without moving anything?

```{how} cli tui web
```

In the review screen, press **W** (or click **Write** under the table): it writes the tags of every file of the view on the screen (a folder, a
filter, what you ticked: all its pages, not only the page you see). A window says what would change first, then **Do it**. The command line is
for the whole library or a query:

```bash
bdnex write -n               # preview
bdnex write                  # write ComicInfo.xml into every matched file, where it is
bdnex write series:nains     # only some files (same query as `bdnex ls --files`)
```

CBZ files are updated in place with all their pages kept byte for byte. A CBR or a PDF becomes a
CBZ next to the original, and you are asked whether to delete the original (`write.delete_original`).

If a file already has a different `ComicInfo.xml`, bdnex shows a colored, git-style difference and
asks which one wins (**Database**, **File** or **Skip**). A field the library does not have is never
erased from the file. `--force` lets the database win without asking. See
[Writing](writing.md#conflicts).

## …rename and organise my files into a tree?

```{how} cli tui web
```

In the review screen, press **M** (or click **Move** under the table): it moves the files of the view on the screen to where your `paths`
templates put them (the **Organised** tab of the left panel shows the result before you do it), writing their tags too. A window lists what
would change, then **Do it**. From the command line:

```bash
bdnex move -n                # preview: each file's new path on the `->` line, nothing is touched
bdnex move                   # write the tags, then rename into `collection_path` following `paths`
bdnex move --copy            # leave the originals alone; the copy is what the library tracks
```

The names come from templates (`paths.series`, `paths.oneshot`); an empty author or title is
handled by `paths.missing_field`. See [Path templates](writing.md#path-templates).

## …put my mangas in a Manga folder, my comics in a Comics folder?

```{how} cli tui web
```

The site does not say whether an album is a manga, a comic or a BD, and it is not a *genre* (that is polar, humour…). bdnex has a field for it that
is **yours**: the **category**. You set it on the albums you choose, and the path templates can use it (`$category`).

1. **Set the category.** In the web page: **Library**, choose the folder or the filter (a Series folder, a *Genre*, a publisher), **Tick all**, then
   **Edit the N ticked…**, choose `Manga` in *Category* (the box lists the categories you already have, with their number of albums; typing a new name adds it, and a spelling that differs only by its capitals warns you) and **Save**. In the review screen: `space` marks files (`m` marks all the files not decided yet), `E`,
   *Category*. From the command line: `bdnex edit --set category=Manga 'series:/^(naruto|bleach)$/' -y`. Only the fields you type change: the series, titles,
   volumes and authors of the albums stay as they are, files that have no album are left alone (and named), and a category never confirms a match.
   Nothing is written into the comic files and nothing moves yet.
2. **Say where each category goes.** In the web page, **Paths**: press **Folder by category** (it writes
   `%ifdef{category,$category,Series}/$series/$series - T$volume:02 - $title`: the category, or `Series` when there is none), and **Add: Comics one-shots**
   if you also want one-shots of a category in their own folder. The page shows, before you save, where every file of your library would go. In the
   file: see [Path templates](writing.md#path-templates) and [other templates for some albums](configuration.md#other-templates-for-some-albums-paths-rules).
3. **Check, then move.** The **Paths** page and `bdnex move -n` show the new paths and move nothing. Then run `move` (web: **Tasks**, preview first, then
   **Run for real**; or `bdnex move`).

A volume that arrives later is a new album: it has no category yet. The Library filter **to inherit** (*Other*) lists the albums that lack what the rest of their series
has, and `bdnex edit` or the form puts it on them ([the workflow](workflow.md#new-volumes-and-the-collection-you-set-by-hand)).

## …fix a wrong or incomplete metadata?

```{how} cli tui web
```

```bash
bdnex edit series:nains                       # all its albums, as YAML in your editor
bdnex edit 'Loup Noir' --set publisher=Soleil -y
bdnex write series:nains                      # then put the change into the files
```

Your edits are kept when an album is re-imported or re-read. See
[Editing](maintaining.md#editing-an-album-or-a-series).

## …make a shopping list of the volumes I am missing?

```{how} cli
```

```bash
bdnex missing                        # every series: the volumes you lack, with their address
bdnex missing --as list > wanted.txt # one line each, to print or paste: "Nains T04  Titre"
bdnex missing --as markdown          # a checklist ("- [ ] Nains T04 ...") for your notes
bdnex missing --new                  # only what appeared in your series in the last 60 days
bdnex author lepage --read           # an author's whole bibliography on the site: which series you lack, and how many volumes of each
bdnex author --id 1234 --read --series 3168  # read one series' page of that bibliography, to see its volumes
bdnex author --id 1234 --refresh     # a person by their number in the library (the People page shows it), and ask the site again
```

It lists the numbered volumes of the series whose page was read (`bdnex import --fetch`); the number of series without a list is
said at the end. See [Maintaining](maintaining.md#series-what-you-have-and-what-is-missing).

## …find the files that did not match?

```{how} cli tui web
```

```bash
bdnex ls --unmatched                # skipped, failed, or never linked, with the best score
bdnex ls --unmatched rahan -c       # how many under a name
```

Then import the folder again and choose the right candidate by hand. Files that are *not* in the
Bédéthèque sitemaps (magazines, scans, foreign editions) will stay unmatched.

## …get the details of an album when Bédéthèque blocks my requests?

```{how} cli
```

Album pages are protected against scripts. Three
options, all in [the workflow](workflow.md#album-pages-where-the-details-come-from) and
[Configuration](configuration.md):

1. save the page from your browser into `~/.local/share/bdnex/pages/`, then
   `bdnex import --fetch`;
2. give the address of a [FlareSolverr](https://github.com/FlareSolverr/FlareSolverr) instance (or several) in `fetch.endpoint`;
3. do nothing: the album stays *matched* (series, volume, title) and is still usable.

## …rebuild my albums from what is already stored, offline?

```{how} cli web
```

Every page ever read is stored as received. When bdnex learns to read more of a page:

```bash
bdnex import --reparse -n             # preview, album by album
bdnex import --reparse                # update the albums from the stored pages; no network
bdnex write                  # push the new details (format, edition note, translator…) to the files
```

Reparse never erases a value the library already has, and keeps your `bdnex edit` changes.

## …keep my PDFs as PDFs, and convert them later?

```{how} cli web
```

```bash
bdnex config --edit                  # write: pdf: tag   (tags go into the PDF; skip: leave it alone)
bdnex move                           # PDFs are tagged and placed in the tree, still PDFs
bdnex ls --files format:pdf          # which ones are PDFs
bdnex convert -n                     # later: what would become a CBZ
bdnex convert series:nains           # convert some, or all, of them
```

`convert` writes the CBZ next to the PDF and follows `write.delete_original` for the PDF. A drawn page is not a
copy of the PDF's own picture: see [Writing](writing.md#formats).

## …repair a damaged archive?

```{how} cli tui web
```

In the review screen: the **damaged** filter (group *Other*) lists them, and **H** (the **Repair** chip) rebuilds the damaged files of the
view, or of the whole collection (a choice at the top of the window), after a preview. From the command line:

```bash
bdnex repair -n
bdnex repair                 # rebuild archives with a wrong page checksum as a clean CBZ
```

`bdnex import` reports such files; `bdnex write` and `move` repair them first, and ask what to do
(`write.corrupted`) when a file cannot be repaired. See [Writing](writing.md#damaged-archives).

## …fill the library without touching my files?

```{how} cli web
```

```bash
bdnex import --database-only -n ~/comics     # preview
bdnex import --database-only --auto=all ~/comics
```

Matches every file, reads the album pages and fills the library, and changes **no comic file**: not moved,
copied, tagged, converted or replaced, whatever your configuration says (a duplicate is skipped, not replaced).
Drop `--auto=all` to check each match yourself. Only bdnex's own data is written: the library and the cover folder.
For a hard guarantee, run it on a read-only mount or on a copy first. See
[Importing](importing.md#filling-the-library-without-touching-a-file-database-only).

To keep all that was downloaded and start the library again:

```bash
bdnex reset            # backs the database up, then empties it; pages and covers stay
bdnex import --database-only ~/comics    # no network for the pages already fetched
```

## …add comics I just downloaded to my collection?

```{how} cli web
```

```bash
bdnex import ~/Downloads        # match, read the pages, then ONE question about where the files go
```

Files outside your library folder (`collection_path`) are asked about once per run: **move** them in (tags
written, names from your templates, CBR and PDF converted to CBZ), **copy** them, or **leave** them. Decide
once with `import.outside: move`, or per run with `--move`, `--copy` or `--no-move`. Files you leave are
remembered ("staged") with the path they came from:

```bash
bdnex ls --files staged:true    # what is waiting
bdnex move staged:true          # place them whenever you like
```

If the album already has a file, you are shown both before anything moves: see the next entry.

## …find the files that are low quality, to get them again?

```{how} cli tui
```

Every file has a resolution in dots per inch (dpi), measured when it is imported. The ones already in your library are measured once with
`bdnex check --quality` (several at a time: `--workers`, or `write.workers`; it only does the files with no number yet, so it can be stopped
and run again).

```bash
bdnex check --quality                  # fill in the files that were there before
bdnex ls --files dpi:..120             # the soft ones (under 120 dpi)
bdnex ls --files dpi:..120 series:nains
```

In the review screen, open **Filters, Quality, low** (or *fair*, *good*, *high*, *not measured*), and add the **DPI** column (`C`). A PDF's number is
real; a CBZ's or CBR's is an estimate (shown with a `~`). When a new file arrives for an album you already have, the question shows both
numbers and suggests the sharper one. See [Quality](checking-matches.md#quality-how-sharp-a-file-is).

## …keep two versions of a book, or replace one?

```{how} cli tui
```

When an album already has a file, bdnex shows the two side by side (format, pages, size, whether the
cover matches) and suggests one: **keep the existing**, **keep the new** (the existing goes to the trash) or
**keep both**. A second file kept this way is a *spare version*, placed in `_versions/` in your library
with a number if there are several, so readers like Komga see one book.

```bash
bdnex ls --files spare:true     # the spare versions
```

See [Duplicates, versions and the trash](versions.md).

## …delete a file (a duplicate, a bad scan) from the review screen?

```{how} tui web
```

Put the cursor on the file (or mark several with space) and press **Delete**: after a yes / no it goes to the trash, never deleted for good.
**U** (or **Actions, Undo**) puts the last ones back (and takes back the last move). For the duplicates of one album, **D** shows them side by side first
(see [Checking matches](checking-matches.md)). Older ones are brought back with `bdnex trash --restore`.

## …link a file to Comic Vine (an American comic)?

```{how} tui
```

Install bdnex with the `all` extra (`uv tool install "bdnex[all] @ ..."`, see [Install](install.md)), put your key in `comicvine.api_key` (or `BDNEX_COMICVINE_API_KEY`), then
in the review screen press `i` and paste the address of the **issue** page for one file, or `a` and the address of the **volume** page for a whole
folder (mark the files with `m`). No address at hand: in `o` or `a`, **F4** searches Comic Vine by name. See [Comic Vine](comicvine.md).

## …take back a move, or find files I moved by hand?

```{how} cli tui web
```

In the review screen: **U**, or **Actions, Undo** (a preview first). Finding files moved by hand is the command line.

```bash
bdnex undo                 # the runs of write / move / convert that can be taken back
bdnex undo last -n         # preview, then without -n
bdnex relocate --find -n ~/comics   # files moved or renamed outside bdnex: found again by their content
```

`undo` puts the files back where they were, the tags a CBZ had before, and a converted CBR or PDF out of the trash. `relocate --find` touches nothing on disk. If the whole folder moved, see "move my whole collection" above
(`bdnex relocate OLD NEW` for folders stored with their full path).

## …look at the doubtful covers and the duplicates?

```{how} cli tui web
```

```bash
bdnex review --list         # list the flagged matches and why, ask nothing
bdnex review               # one by one: keep, unlink, rematch or leave
bdnex duplicates           # the same book in several files (add --covers to compare first pages)
```

## …browse my library in a browser, or complete commands with Tab?

```{how} cli web
```

```bash
pip install 'bdnex[api]'
bdnex serve                           # http://127.0.0.1:8765, read-only
eval "$(bdnex completion zsh)"        # in your shell startup file (bash and fish too)
```

## …get my PDFs' titles and summaries into Komga?

```{how} cli web
```

Komga does not read the tags inside a PDF. `bdnex komga show format:pdf` compares what Komga holds with the library,
`bdnex komga push format:pdf -n` previews, and `bdnex komga push format:pdf --fields summary,authors,releaseDate,isbn`
fills the missing data and leaves the titles alone. Step by step: [Komga](komga.md#how-to-fill-komga-from-the-library-step-by-step).

## …back up my library?

```{how} cli
```

Copy the database file (`bdnex config --defaults | grep library`, by default
`~/.local/share/bdnex/bdnex.sqlite`) while no bdnex command is running (or make the copy with `sqlite3 bdnex.sqlite ".backup copy.sqlite"`, safe
at any time: while bdnex runs the library has `-wal` and `-shm` files beside it that a plain copy would miss); `bdnex reset` also makes
a copy by itself before it deletes anything. It holds your albums,
links, edits and every stored album page; the sitemaps inside it (most of its size) can be
downloaded again.

## Something does not work

| Message or symptom | What to do |
|---|---|
| `invalid bdnex config: …` | the message names the option; `bdnex config --edit`, compare with `bdnex config --defaults` |
| `collection_path is not set` | set `collection_path` in the configuration; the library stores paths relative to it |
| `bdnex: command not found` after installing | run it with `uv run bdnex …` from a clone, or reinstall with the install script; an old install does not know the new commands |
| albums stay *matched* (`[not fetched]` in `bdnex ls`) | the page could not be fetched: see "when Bédéthèque blocks my requests", then `bdnex import --fetch` |
| `The destination is already taken by another file` | two files for one album: choose keep existing / new / both (see [Duplicates](versions.md)) |
| `This import has to ask you about a file, and there is no terminal` | run it in a terminal, or add `--auto` / `--auto=all` / `-n` |
| `There is no album list yet` | run `bdnex init` |
| a `.cbr` cannot be read (`Failed the read enough data` in the log) | install `unrar` (or `unar` / `bsdtar`); a `7z` without the RAR codec cannot read them |
| album pages are never fetched, `fetch ... failed` | the address in `fetch.endpoint` is not reachable: from Docker it is `http://flaresolverr:8191/v1` (the service name), not `localhost`; see [Install](install.md) |
| `schema v18, needs v19` (the library is newer than this bdnex) | run `bdnex` once with the **newer** version: it upgrades the library after keeping a copy; an older bdnex refuses a newer library |
| in Docker, `No such file or directory` for a folder you know exists | a path you give is a path **inside the container**: `/comics/...`, not your host path ([Docker](docker.md#host-folders-volumes-and-the-configuration-file)) |
| the web page says *read-only* and changes are refused | set `api.allow_changes: true` (see [The web page](webapp.md)) |
| a wrong match was linked | `bdnex import --match --force path/to/file` asks again and relinks it; `bdnex edit` corrects an album's metadata |
