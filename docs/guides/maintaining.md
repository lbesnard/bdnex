# Editing and maintaining the library

## Link everything first, read the pages later

Matching needs no network. To link a whole collection quickly, without requesting a single album
page:

```bash
bdnex import --match --auto ~/comics        # confident matches are linked unasked
bdnex import --match --auto=all ~/comics    # strong and medium matches; never asks
```

Each file is linked to the album as the album list describes it (series, volume, title). The
albums are *matched*, not yet *complete*: `bdnex import --fetch` reads their pages later, slowly
and politely, and can be interrupted and resumed. See [Importing](importing.md).

## Series: what you have, and what is missing

```{how} cli web
```

A series page lists every album of the series. bdnex reads that list when it reads one of the series' albums
(`bdnex import --fetch`; the series page was already fetched for its summary, so there is no extra request) and keeps
it in the library, next to the albums you own:

```bash
bdnex series                    # every series: "Nains  3 of 26 albums  ·  missing 23"
bdnex series --missing          # only the series that lack albums
bdnex series nains --long       # the missing albums, with their address
bdnex series --json
bdnex series nains --complete     # you are done with it (no integrale wanted...): nothing is missing from it any more
bdnex series nains --not-complete  # take that back
```

With `--long`, `bdnex series` also shows what the series page said: genres, status, origin, language, rating.
bdnex does not know the layout of the page in advance: it **harvests everything the page carries**, whatever its
layout (the Open Graph / description tags, the schema.org values such as genre, rating and language, any
`label : value` row of a list or table, any JSON-LD block), and keeps it in the library with the series. A few
values get a stable name (`genres`, `status`, `origin`, `language`, `rating`, `image`); nothing is invented when
the page lacks it.

To take the missing volumes to the shop, `bdnex missing` is the same list as a shopping list (one line each, a checklist, CSV),
and `bdnex missing --new` shows only what a series got lately:

```bash
bdnex missing                       # the missing volumes of every series, with their address
bdnex missing --as list > wanted.txt   # one line each: "Nains T04  Titre"; also --as markdown (a checklist), csv, json
bdnex missing nains                 # one series (words of its name)
bdnex missing --new                 # what appeared in the last 60 days (--new 14: two weeks); --specials adds the albums with no volume number
```

Only numbered volumes are listed (the hors-séries and intégrales are `--specials`). An album counts as new when a series page is read
again and lists it while the first reading did not: `bdnex import --fetch --force` on one of the series' albums reads the page again.
The albums a series page listed the first time are not "new", they are what was already there.

A series whose page was not read yet only shows what you own, until `bdnex import --fetch` reads it. The list comes
from the links of the page, which follow the same scheme in every layout, so it does not depend on how the page looks.

## Files without an album

```{how} cli web
```

```bash
bdnex ls --unmatched                 # skipped, failed, or registered without an album
bdnex ls --unmatched rahan           # only paths containing "rahan" (case and accents ignored)
bdnex ls --unmatched -c              # just count them
bdnex ls --unmatched --json
```

```text
skipped    62.0  /comics/Rahan/Rahan - 046 - Le retour des goraks.pdf
failed        -  /comics/Mag/broken.cbz
untagged      -  /comics/Misc/Loose.cbz
```

The number is how close the best candidate was when you skipped the file (`-` when there was
none). Only the **latest** import of a file counts: once it is linked, it leaves the list.
Re-import them with `bdnex import <folder>` (already linked files are skipped).

## Authors, and following a name

Each credited name is stored once (the `people` table), and the credits link an album, a person and a role. In the web page,
the names in an album's details are links: **a name** shows every album that person worked on, **as writer** (or penciller,
colorist...) only the albums where they have that role; a series, a publisher or a genre is a link too. The **People** page lists
everybody with how many albums they have and in which roles, with a search box. These are ordinary searches
(`bdnex ls 'author:=Moebius'`, `'writer:=Moebius'`, `'series:=Blueberry'`; `=` is an exact match, ignoring case and accents).
A name is unique by its spelling: the same person written two ways (`Moebius` and `Giraud, Jean`) is two entries, so correct a
spelling with the editor (the credits of an album, or **Edit these albums** on a search).

## The Files page

```{how} web
```

The Files page lists the files of a search (`format:pdf corrupted:true`...). With changes allowed, each row has an **Actions** menu:
open its album, write its tags, move it into place, repair it, **rematch** it (choose its album again), mark it as a spare
version, unlink it from its album, or move it to the trash (restorable from the Trash page). They are the commands of this
page's other sections on one file (`fileid:` in [queries](queries.md)). A file under a source that is only copied from is
never changed.

## Editing an album or a series

```{how} cli web
```

```bash
bdnex edit series:nains              # opens every matching album in $EDITOR (YAML)
bdnex edit 'Loup Noir'               # same query language as `bdnex ls`
bdnex edit series:nains --set publisher=Soleil --set year=2007 -y    # no editor
bdnex edit -n series:nains           # show the changes, store nothing
```

**In the web page.** Open an album and press **Edit**: a form with every field `bdnex edit` has (title, volume, publisher, date,
pages, language, format, ISBN, summary, genres, and the credits as one row per role). *Preview the changes* shows them like
`bdnex edit -n` and stores nothing; *Save* stores them as hand edits, kept across re-imports and `reparse`, with the same checks
(a month from 1 to 12, whole numbers, text where text is expected). Names such as `Jarry, Nicolas` are one name: separate several
with `;`. An emptied credit row removes the role, and renaming the series renames it for all its albums (the form says so).
In the **Library**, type a search in the box above the list (the words of `bdnex ls`), then press **Edit all N of this search…**: the Library's
form for every file found (all the fields at once, as for ticked files), checked before anything is saved. An edit changes the library only: **Write the tags into its files** (or `bdnex write`) puts the new values
into the files. Edits need `api.allow_changes` and the login, and wait while a task is running. Album numbers are `id:` in
[queries](queries.md).

In the editor, each album is a block:

```yaml
# Nains - T01 - Redwin de la Forge
- id: 12
  series: Nains          # renames the series for ALL its albums
  volume: 1
  title: Redwin de la Forge
  publisher: Soleil
  year: 2007
  summary: |-
    Several lines
    are fine.
  credits:
    Writer: ['Jarry, Nicolas']
    Translator: []        # removes the role
  genres: [Fantasy, Humour]
```

- Leave a line alone, or delete it, to keep the value. `null` (or an empty value) clears it.
- A credit role you list is **replaced** by what you write; roles you do not list are kept.
- Delete a whole `- id:` block to leave that album untouched.
- Mistakes (a `year` that is not a number, an unknown field...) reopen the editor with the
  reasons at the top; saving the text unchanged cancels.
- bdnex shows the changes and asks before storing them (`-y` skips the question).

`--set KEY=VALUE` changes one field of every matching album without the editor. Lists use `;`
(names contain commas): `--set genres='Humour; Fantasy' --set credits.Writer='Jarry, Nicolas; Co'`.

**Your edits are kept.** They are stored beside what the source said, and laid over it again
whenever the album is re-imported, re-cached or re-read with `bdnex import --reparse`; the edited
values are never reported as changes. Run `bdnex write series:nains` afterwards to put the new
values into the files.

### After an edit: rename the files

The folder and file names come from the album's metadata (`paths.series`, `paths.oneshot`, `paths.rules`), so a
changed title, series, volume or author means the files are no longer where the templates put them. Once the
library is placed, the whole round trip is:

```bash
bdnex edit series:nains --set title='New title' -y   # 1. change the library (or edit in $EDITOR)
bdnex move -n series:nains                           # 2. preview: each file shows `from` and `to`
bdnex move series:nains                              # 3. rename the files; the new ComicInfo.xml is written too
```

`move` works out the destination again for every file it is given. A file already in the right place says
`stays where it is`; the others are renamed or moved, the library follows, and the folders left empty are removed
(see [Folders left behind](writing.md)). Renaming a series with `--set series=...` moves all of its albums.
Use `bdnex write <query>` instead if you only want the tags updated and the names left alone.

## Paths, and moving your collection

```{how} cli web
```

The library stores each file's path in one of three forms:

| Where the file is | Stored as |
|---|---|
| under `collection_path` | the path **relative to it** |
| under an [import source](importing.md) | `@name/path below the source`, with the source's folder recorded once |
| anywhere else | the full path |

**Moving the whole collection** is one edit:

```bash
mv ~/comics /mnt/nas/comics
bdnex config --edit              # collection_path: /mnt/nas/comics
bdnex ls --missing               # nothing listed: every file was found
```

**Moving a source folder** is one command, and it does not touch your configuration:

```bash
mv ~/Downloads/comics /mnt/nas/new-downloads
bdnex relocate ~/Downloads/comics /mnt/nas/new-downloads   # updates the one record of that source
bdnex config --edit              # and the path of the source in import.sources, so the two agree
```

If the configuration and the library disagree about where a source is, bdnex warns at the next command and tells you
the `relocate` line to run. Nothing in the rest of the database is rewritten, and `relocate` reads and writes nothing
on disk.

- **`collection_path` never rewrites the database.** If it points at the wrong place, the files show up in
  `bdnex ls --missing` (and nothing is lost): fix `collection_path` and they are found again.
- **First start after upgrading.** The first command that runs with your `collection_path` set stores the paths under it
  relative to it, once. A library with relative paths cannot be opened without `collection_path`; bdnex says so and stops.
  An older bdnex refuses the database (schema v2).
- **Other files outside the collection** (full paths, not in a source): moved folders, or paths you want to change one
  by one, are handled by the same command:

```bash
bdnex relocate -n /old/folder /new/folder        # preview: paths affected, how many found
bdnex relocate /old/folder /new/folder           # rewrite them (files and import log)
```

For these, `relocate` rewrites the stored paths; it refuses to run if a new path is already registered, and only matches
whole folders (`/comics` does not rewrite `/comics2`). A path that lands under `collection_path` or a source is stored in
that form.

### Files moved or renamed by hand: `bdnex relocate --find`

```{how} cli web
```

If you moved or renamed files outside bdnex (a file manager, another tool), they show in `bdnex ls --missing`.
`relocate --find` looks for them by content:

```bash
bdnex relocate --find -n ~/comics            # preview: which missing file was found where
bdnex relocate --find ~/comics ~/Downloads   # link them again (default folder: `collection_path`)
```

A missing file is looked for by size and checksum in the folders you give (only files of a size a missing file had are
read, several at a time: `--workers N`, default `import.workers`). When exactly one copy is found, the
library points at it again, keeping its album, import history and edits. Several copies are listed and left alone,
and what is not found stays in `ls --missing`. Nothing on disk is touched.

`bdnex ls --files` and `path:` queries match the **stored** form, so `path:Series/Nains`
works for files in the tree, whatever `collection_path` is.

## Is the library healthy? `bdnex check`

```{how} cli web
```

```bash
bdnex check          # a report; changes nothing
bdnex check --fix    # also settles what is safe
```

`check` looks at the database itself (integrity, links between tables), at the files it points to (missing from disk;
changed in size since they were recorded; without an album; waiting for [`bdnex review`](importing.md)), at spare versions whose album has no main file left, at albums
with no file and series with no album, at cover files (an album pointing to one that is gone, files in the covers folder that bdnex did not make), at comic files in your collection folder that the library has no row for (told apart by what the last import said: **skipped** or failed, a **duplicate** of an album you already have, or never seen), at the [trash](versions.md#the-trash) (records whose file is gone), at the undo journal (entries whose files are at neither path) and at temporary files left by an interrupted
write. Each finding says what to do about it. It exits with status 1 when it finds something, so it can run from a
script.

The checks come in six groups: `database`, `files` (the only one that looks at every file on the disk: slow on a big library), `matches`, `albums`, `covers` and
`trash`. `bdnex check --only files` runs one (repeat `--only` for more); the web page's Health view does the same, one button per group, and checks nothing until
you press one. Files that did not open cleanly are a finding of the `files` group (`bdnex repair` rebuilds the ones that can be saved; `bdnex ls --files corrupted:true` lists them).

`--fix` only does what cannot lose anything, and marks it `[fixable]` in the report: remove empty series, **make a spare file the main file of its album** when it is alone on it (an album has one main file; when it went away, linked elsewhere, unlinked or trashed, the file left was still marked spare, and `bdnex move` would have put the only copy of a book in the spare versions folder), **take the review flag off the files you confirmed** (an older version flagged a file again after you chose its album by hand, so it was green in the library and still listed in Review), **give an album its own address back** (a page read through another edition's address used to replace it, and a file linked from that address stayed on an empty record that looks unfetched: the file moves to the real album and the empty record goes), forget cover
files that are gone (the next `bdnex import --fetch` downloads them), remove dead trash records, **forget the albums no file is linked to** that hold nothing of yours (left behind when a file was linked to another album or unlinked; their pages stay cached), **forget undo journal entries whose files are nowhere** (what `bdnex undo` reads; kept when the collection seems not to be mounted), and delete the
temporary files (bdnex's own `.bdnex-tmp` in your collection, and the `.part` and `.bdnex-tmp` files of the covers folder: a `.part`
file of yours in the collection, a download that is still going on, is left alone). Files, albums and covers that exist are never
touched. It also **refuses to forget records when most of them are gone** (half or more of at least ten), or when the collection
folder is not there: that is a disk that is not mounted, not lost files, and the records are what lets `bdnex trash --restore` work
when it is back; the report says it kept them.

## The same book twice: `bdnex duplicates`

```{how} cli web
```

```bash
bdnex duplicates            # identical files, and albums with several (non-spare) files
bdnex duplicates --covers   # also files whose first pages look alike (reads each file once, several at a time)
```

It only reports, in groups: *identical content* (same checksum at several paths, with the space they waste), *same
album* (several files linked to one album that are not marked as spare versions) and, with `--covers`, *similar
cover* (spare versions are left out of it, as they share their album's cover on purpose, and so are blank or uniform first pages). `--workers N` sets how many files are read at once with `--covers` (default `import.workers`; `1` is one by one);
the hashes are stored, so the next run only reads new files. Deciding is done on the web page's Duplicates view, by [`bdnex import`](versions.md), which compares the files and asks, and by
`bdnex trash` for what was replaced.

`bdnex check --editions` is another: for the files whose album has several editions (the original and its reprints) it names the edition each file's cover looks like (`--fetch` downloads the covers of the editions first, it reaches the site; `--fix` records the clear ones; `--recheck` also changes an edition that is already chosen when another's cover is clearly closer, except one you picked yourself; [Editions](checking-matches.md#editions)). In the Library this is **Actions → Recheck the editions by the cover**, on the ticked files or the whole selection.

`bdnex check --inherit` is a different check: it lists the albums that lack the collection, cycle or category you set by hand on the rest of their series, and the series whose albums disagree ([the workflow](workflow.md#new-volumes-and-the-collection-you-set-by-hand)).

## Upgrades keep a copy

When a new bdnex has to change the structure of your library (the schema version), it first copies the database to
`<library>.bak-v<old version>` (for example `bdnex.sqlite.bak-v6`) and says so. An older bdnex cannot open the
upgraded file; to go back, put the copy in place of `bdnex.sqlite`. There is one copy per version, never overwritten,
and nothing is copied when the library is already current. The copy is written under a temporary name and renamed only when it is
whole; if it cannot be made (not enough room: it needs about the size of the library, or a write error) **the upgrade is not done**
and bdnex says so. A copy left by an earlier bdnex that does not open, or says another schema, is set aside as `.bak-vN.unusable` and
made again. Delete the copies when you no longer need them.

## Backups

```{how} cli web
```

The library is one SQLite file: if it is damaged (a disk fault, a copy made while it was in use, a mount that cannot lock files), the whole
library is. So bdnex keeps copies, apart from the ones it makes when the schema is upgraded (those stop at the day of the upgrade):

- `bdnex serve` (the Docker container too) makes a copy every `backup.every_hours` (8), **only when the library changed** since the last one,
  and keeps the last `backup.keep_days` (4) days (the newest two always stay, however old).
- A command that changes the library makes the first copy when there is none (a minute, once).
- `bdnex backup` makes one now, `bdnex backup --list` lists them. `bdnex check` says when there is none, when the newest is old, or when the
  last try failed.

A copy is taken with SQLite's own online backup, so nothing is stopped and nothing waits; it is **checked** (`PRAGMA quick_check`) before it is
kept, and gzipped (`bdnex-YYYYmmdd-HHMMSS.sqlite.gz`, in `backups/` beside the library; `/data/backups` in Docker; `backup.folder` moves it to
another disk, which is better). A copy that fails the check, or a library that cannot be copied whole, is **said** (`bdnex check`, the server's log)
and never replaces or removes a good copy: a backup that starts failing is often the first sign of a damage. With less than `backup.min_free_space`
MiB left after the copy, none is made, and that is said too.

**Going back to a copy** (stop the container and every `bdnex` first):

```bash
cd ~/.local/share/bdnex                       # the folder of bdnex.sqlite
mkdir -p ~/bdnex-damaged && mv bdnex.sqlite bdnex.sqlite-wal bdnex.sqlite-shm ~/bdnex-damaged/ 2>/dev/null
gunzip -c backups/bdnex-20261207-013005.sqlite.gz > bdnex.sqlite
bdnex ls -c                                    # the album count; then start the container
```

Move the `-wal` and `-shm` files away with the old file: a new file beside an old `-shm` is how a library gets damaged again. To save as much
as possible of a damaged file instead of going back, work on a copy: `sqlite3 bdnex.sqlite ".recover" | sqlite3 recovered.sqlite`, then
`PRAGMA integrity_check` and `PRAGMA user_version` on it (`.recover` may leave the version at 0: set it to the value of your latest copy before
bdnex opens it), `PRAGMA foreign_key_check` for links that point nowhere (rows lost with the damage: delete them, and link the files again).
Without the `sqlite3` program, or when `.recover` leaves too much out, the repository's `tools/salvage_library.py` does the same with Python's standard
library only (`python3 tools/salvage_library.py -h` lists its options). Run it on a copy of the damaged file made while nothing used it:
`python3 tools/salvage_library.py bdnex-copy.sqlite clean.sqlite` makes `clean.sqlite` with the same tables and `user_version`, copies each table whole, copies a damaged
one row by row around the unreadable pages (and says how many rows it lost, or that the damage runs to the end of the table), rebuilds every index, and ends with
`quick_check`. It never changes the damaged file and refuses to overwrite its target. It can leave out a table (`undo_log`, the undo history, is of no use after a
repair) and top the damaged tables up from a backup (a `.sqlite.gz` of `backups/` is read as it is: the rows the backup has and the copy has not are added, a row of the copy
is never replaced, a row that points at a file this library does not have is dropped). Once `clean.sqlite` passes, put it in place of `bdnex.sqlite` as in *Going back to a
copy* above. What was written after the last backup, in the tables that were damaged, is what is lost: the changes you made in the web page are listed in
`bdnex.sqlite.changes.jsonl` beside the library.
To copy the library by hand while bdnex runs, use `sqlite3 bdnex.sqlite ".backup copy.sqlite"`, never a plain `cp` of the `.sqlite` file alone.

**Going back to a copy:** in the web page, the menu at the top right: *Database*, pick a copy in the list, *Restore this copy*. On a terminal,
`bdnex backup --restore bdnex-20261207-013005.sqlite.gz` (a name from `bdnex backup --list`; it asks first). The copy is checked, the library as
it is now is copied first (so you can come back), and then the library is put back as the copy has it. What changed since that copy (matches,
confirmations, edits) is no longer in the library; your comic files are not touched, so files that were moved or renamed since then are found
again with `bdnex relocate --find`. Stop imports and other commands first (in the web page the restore waits for its tasks by itself). If the library is
so damaged that it cannot be copied first, the restore refuses: follow the steps by hand above.

**Making a copy now:** `bdnex backup` (in Docker, `docker exec bdnex bdnex backup`) or, in the web page, the menu at the top right: *Database*, *Back up the library now*
(a wheel while it runs, a green tick when it is done). `bdnex backup --list` lists the copies.

## Reading the files again: `bdnex update`

```{how} cli web
```

When another tool changed your files (a page added, a tag edited, a repair), the library still holds what it recorded:
size, checksum, page count, whether the file is damaged, what its own `ComicInfo.xml` says. `bdnex update` reads them
again. It is the opposite of `bdnex write`: `write` puts the library's metadata into the files, `update` records what the
files are now.

```bash
bdnex update -n                 # which files changed (size or date differ from the record); reads nothing
bdnex update                    # read those, and say what is different
bdnex update --all series:nains # read every file of a query, changed or not
bdnex update --all --not-read-for 10h   # go on with a long --all that was stopped: skip what was read in the last 10 hours
```

The albums are never touched and no file is changed; a file that is gone is listed (`bdnex relocate --find` finds moved files).
`bdnex check` lists files that changed or went missing, and also the comic files of your collection folder that the
library does not know (`bdnex import --as-is` records them).

## Your own marks: `bdnex mark`

```{how} cli
```

A mark is a name and a text value that bdnex keeps with a file (or an album) and never changes by itself: a way to
remember that you looked at something, or to set files aside. They are not written into the files.

```bash
bdnex mark filename:valise --set checked=keep         # the files whose name has "valise"
bdnex mark series:nains --albums --set wanted         # a mark on albums, without a value
bdnex mark series:nains --remove wanted --albums
bdnex ls --files attr:checked=keep                    # find them again, in any query
bdnex ls --files ^attr:checked -c                     # how many nobody looked at
```

Names are lower case letters, digits and `_`; a value is up to 200 characters. `attr:name` in a query also matches
the marks of the file's album (and, for albums, of their files). `bdnex ls -l` shows them. Deleting a file or an album
deletes its marks; `bdnex reset` deletes them all.

## Starting from scratch

```{how} cli web
```

```bash
bdnex reset -n         # show what would be forgotten, and what is kept
bdnex reset            # asks, copies the database aside, then empties the library
```

`reset` forgets your collection: the files, albums, series, credits, genres, publishers, your
`bdnex edit` changes, the import history, the trash records, the undo journal (what `bdnex undo` reads),
the import source folders and the saved views. It **keeps everything that was downloaded**: the
Bédéthèque sitemaps and every album / series page and cover already fetched. Importing again
therefore needs no network for them, and matching starts at once.

Your comic files are not touched, and neither is the `ComicInfo.xml` inside them. The [trash](versions.md#the-trash) folder is not
touched either, but its **records are forgotten**: `bdnex trash --restore` and `--empty` no longer know those files (the backup copy
keeps the records), so delete the trash folder by hand when you are sure. A library that is reset to start again on another collection
folder then holds nothing of the old one: records of a test copy would otherwise show up, in the Trash page for instance, as if they
belonged to the collection you have now.

Before deleting, `reset` copies the whole database next to it as
`<library>.before-reset-<date>` (`--no-backup` skips this; the copy includes the downloaded data,
so it is as large as the library). To go back, replace the library file by that copy. `-y` skips
the question.

A typical fresh start with a library of any size:

```bash
bdnex reset
bdnex import --match --auto ~/comics        # seconds, no page requested
bdnex import --fetch                        # pages already stored are read offline; only new ones are fetched
```
