# The web page

`bdnex serve` (or the [Docker image](docker.md)) opens your library in a browser: browse it, check the matches, edit the metadata and
run the tasks of the command line. The JSON API behind it is in [the API guide](api.md).

```{important}
The page is **read-only** until you allow changes: `api.allow_changes: true` in the configuration, or `bdnex serve --allow-changes`
(in Docker, in `/config/bdnex.yaml`). A badge at the bottom of the left menu says which mode you are in; next to it are the
version (and the commit, when the code is not a release: useful in a bug report) and a link to the project on GitHub.
When changes are allowed, **log in**, and never open the page to a network without a password ([Docker](docker.md#behind-traefik-or-any-proxy)).
```

## First run

On an empty library a window opens by itself: **1 · Your comics folder** (which folder `collection_path` points at and how many comic files are in it; if it is wrong, change it in the configuration file and press **Check again**), **2 · Download the album list** (a minute or two), **3 · Import and match** (links the files of your collection to their albums by name; strong matches
only, no comic file is changed), **4 · Fetch the details** (reads each album's page; it reaches the site and can take hours, and goes on if you close the window). Each step has a progress
bar and a **Skip**, and the **Set up your library…** card on the Overview opens the window again. Without `api.allow_changes` the window says how to turn it on. The [Quick start](quickstart.md) has the same steps for the terminal.

## The views

| View | What it is for |
|---|---|
| **Overview** | the numbers (albums, series, files, to review, damaged files...), files by format, albums by decade. Click a tile to see its files |
| **Library** | **the main view**: your whole collection, to look at, check, edit and act on. [Below](#the-library) |
| **Imports** | what the folder watch imported, to check before it goes into the collection: the status and **Import now**, the [Library](#the-library)'s list of the files waiting in the holding folder with **Write and move**, what is left in the inbox (rejected, already in the library: compare and trash), and the activity log, a bar per run with every file by what became of it, searchable. See [importing](importing.md) |
| **Series** | each series with a progress bar; open one to see every volume, filled when you have it, dashed when you miss it, with a ♡ to put a missing one on the [wishlist](#wishlist), and **Mark this series as complete** when nothing more is wanted (no integrale, say) |
| **Wishlist** | albums you want and do not have yet: [add them from the album list](#wishlist) |
| **Missing** | the shopping list: the volumes you lack in every series, with a ♡ for the wishlist, what appeared lately, and **Copy the list** or **Download as CSV** (the same list is `bdnex missing`) |
| **People** | every credited name and their albums: [merge, rename, split](#people) |
| **Review** | the doubtful matches, one card at a time: the file's cover beside the album's, then **Keep the match** or **Unlink** |
| **Duplicates** | files that look like one book, a group at a time: compare them side by side, then keep, make a spare version, trash |
| **Health** | the report of [`bdnex check`](maintaining.md#is-the-library-healthy-bdnex-check), a group of checks at a time (nothing runs when the page opens: press **Check** on one, or **Check everything**); the damaged files are listed here with a link to the Library's *damaged* filter |
| **AI** | [the AI](checking-matches.md#let-an-ai-do-the-first-look): what it does, its settings and key, and a run to start (count, dry run, for real) |
| **Tasks** | the operations of the command line: [preview, then run](#tasks) |
| **Files** | every file (`format:cbz corrupted:true`), with an **Actions** menu per file |
| **Trash** | files that were replaced: search them, **Restore**, or **Restore and place** |
| **Paths** | where `bdnex move` would put your files; edit the templates and see where every file would go before you save |
| **Settings** | your configuration, checked as a whole before it is saved |

A link can carry a search (`#/library?q=series:nains`, `#/series?name=nains`), so you can bookmark it. **← →** under the logo are the
browser's back and forward (Alt+Left and Alt+Right too). The arrow on the edge of the menu hides it.

## The physical library and the virtual library

The first buttons above the Library's list switch between the **Physical library** (your files as they are on the disk) and the **Virtual library** (the same files as they will be
after `Write, convert and move`). It is the same table, with the same columns, ticks and actions; in the virtual library the **File** column is the new name over its new folder, the list is in the
order of the new paths, and hovering a file says where it is now. Files that can not be placed are at the end, with the reason.

Folders, filters and the search narrow both. It is a preview: nothing is moved. The first time takes a few seconds on a big collection; after that the answer is kept until something changes.

In any table of the page the header stays in view as you scroll down, and **Shift + mouse wheel** scrolls a wide table sideways.

The folders of **Folders and filters** are the virtual ones too: choose `Series/Gunnm` to see what will land there, wherever those files are today. Ticking all and the actions take the same files.
A file that can not be placed is in none of the folders.

A file that is not yet as the virtual library shows it has a mark: **move** (another folder), **rename** (same folder), and **convert** when its format changes too. Hover it for where it is now.

While that is being worked out again, the folders are greyed and say *Updating folders…*: they are the ones from before your change.

Where every file goes is worked out when `bdnex serve` starts and again every half hour if the library changed, so the virtual library opens at once. Right after a change it shows
the last answer, says *Updating after a change…* and refreshes by itself.

## The Library

**Folders and filters** on the left, **files** on the right. A folder is coloured by what it needs: {green}`green` you confirmed it, {cyan}`cyan` matched automatically,
{orange}`orange` a medium match, {red}`red` doubtful or no album. A **≠** folder holds several series, or files that would not land in one folder: open it to see why.
Tick folders or filters to list their files.

**Search.** The search box at the top of every page (press `/` to jump to it, Enter to search) opens the Library on that search, so you can search from anywhere; it is the same as the box above the files, which takes the terms of [`bdnex ls`](queries.md) (`series:nains year:2010..2015 ^genre:humour`) and combines with the
folders and filters. The address keeps the selection, so you can
bookmark it; `#/albums?q=…` links (a name in a credit, for instance) open the Library with that search.

**Size.** **Filters, Size** lists ranges to tick, with the number of files in each, and two boxes for your own range in MB: fill only the second for the files below a size,
only the first for those above it, both for those between.

**Favorites.** The transparent heart ♡ on a file (a row, an icon, its card) marks it as a favorite; **Mark as favorite** in the toolbar hearts the ticked files (or the file you are looking at) at once, and the filter **Favorite: yes** (in the Filters) lists only those. It is the mark `favorite` (`bdnex ls --files attr:favorite`); Undo takes it back, and it needs `api.allow_changes`.

**Three ways to look at the files** (buttons at the right of the toolbar; the page remembers your choice): the table, small or large icons.

**A file's card** (click a file; the series, each name of the credits and the folder in its path are links: they open the Library on every file of that series, of that person in any role, or of that folder): its cover beside the album's, what the file says next to what the album says (a different value in red), why it is
flagged, where a move would put it, and the buttons: **Confirm the match**, **Unlink**, **Match with a different album…**, **Edit…**,
**Read** (the pages one at a time, or as a grid to check the credits), **Komga**.

### Keyboard shortcuts

The Library can be driven from the keyboard (press `?`, or **More ▾ → ⌨ Keys**, for the list). One letter, when you are not typing in a box and no window is open. A key works on the **ticked** files, or on the file you are looking at when none is ticked. What a key opens is what its button opens: **write**, **convert** and **move** show their preview window first and run nothing by themselves, and unlinking and trashing ask first. On a server without `api.allow_changes`, the keys that change something only say so.

| Key | Does |
|---|---|
| `j` / `k` | the next / previous file (the first one opens the file's card) |
| `Space` | tick or untick the file you are looking at |
| `a` / `n` | tick all of this selection / untick all |
| `c` | confirm the match (the files turn green) |
| `w` / `v` / `m` | write the tags / convert to CBZ / write, convert and move: the Actions window, ready to preview |
| `e` | edit the files (the form for many) |
| `f` | put the heart on them, or take it off |
| `l` | match them with an album |
| `r` | match the ticked files again |
| `u` | unlink the ticked files (asks first) |
| `Delete` | move the ticked files to the trash (asks first) |
| `?` | the list of keys |

### Confirm many matches at once: compare covers

The fourth view button shows every file as a **pair**: its own first page on the left, the cover Bédéthèque shows for its album on the right
(the cover of the edition you chose, when you chose one), with a "covers 87%" mark. Tick the pairs that look right with the box on the cover, or Ctrl-click a pair (Shift-click for a run); a plain click opens the file, as in every view. Untick the ones that
differ, then **Confirm the N ticked**. With "only not confirmed" ticked (in every view; "only confirmed" lists the others, to push them to Komga for example), the confirmed pairs leave the list, so you can go through a letter in pages of a hundred.

### Edit many albums quickly

Tick files (a box on each row or cover; Ctrl-click an item to tick it, Shift-click for a run; the box at the top left of the table (**all N** in the views with covers) ticks every file of the selection, also the ones not loaded yet, and unticks them; with Ctrl or Shift held, a click anywhere on a file (its cover, its Read or heart button too) ticks it instead of opening it), or search and press **Edit all N of this search…**, then **Edit the N ticked…**: one form for all of them.
What they share is shown grey, where they differ orange. Type a value to set it on all (`-` or **Clear** empties it, **Restore** puts back what the site says).
Say who made them: the writer, penciller, inker, colorist, letterer and cover artist fields suggest the people already in your library as you type
(`;` between people, a name is `Last, First`); a name that is not in the list becomes a new person. Give each file its volume (or `HS 1`, `INT`).

Nothing is written until everything is checked: one refused value writes nothing. Only the fields you typed change. A file with no album gets one written by hand.
Files are confirmed only when the form says which album they are, or when you tick the box.

When other files share the album, the form has an **Only this file** box: ticked, the file gets an album of its own and the others keep theirs.
**Another version…** (a black and white edition, a dossier) does the same and links the new album to the first as its version.
A card's **Same album** section lists the other files of the album, main or spare.

An archive that did not open cleanly carries a **broken-page icon** (red) wherever the file is drawn: in the corner of its picture, in the list, on its card (which says to run `bdnex repair`), on the Files page and on Duplicates cards. The *damaged* filter lists them all.

On the **Duplicates** page each book has **Unlink** among its answers: the file is not this album (the match was wrong). It stays where it is on the disk, with no album, and the Review page and the Library list it so you can match it again. It is not deleted; Undo puts the link back.

### Choose the edition of a file

An album with several editions (the original and its reprints) shows, on each file's card, which edition it is and **Choose the edition…**: the file's cover
beside each edition's, with the publisher, date and pages, **Match by cover** and **This is it**. Nothing is written until you press **Save**.
For many files at once, tick them and choose **Actions ▾ → Choose the edition by the cover (automatic)**: the preview lists the edition each one would
get, and a real run (a task, in the background) downloads the covers of the editions that are not on disk and records the ones that clearly stand out.
A file that already has an edition is left alone. See [Editions](checking-matches.md#editions).

### Choose the album of a file

**Match with a different album…** (on a card), or **Match the N ticked with an album…** (toolbar) opens one window with: **likely albums** (best first, with a score),
**Search for an album** (Bédéthèque's whole list, offline, words in any order; or pick **Comic Vine**, [setup](comicvine.md), **BnF**, the French national library, **Grand Comics Database**, or one of your
[plugins](../dev/plugins.md) in the list beside the box), **Search by the cover** ([below](#search-by-the-cover)), and **Paste a link** (the page of an album, or of a whole series: each file gets its volume). A table shows the album each file would get; untick a file to leave it, then **Link N files**.

### Write to the files, move them, send to Komga: Actions

**Actions ▾** on the toolbar runs a task on the files you ticked, or on everything in the view (the folders and filters you picked) when none is ticked:

| Action | What it does | Command |
|---|---|---|
| **Write the tags into the files** | puts the library's metadata in each file's `ComicInfo.xml`; a CBZ is rewritten, a CBR or PDF becomes a CBZ next to the original (the original goes to the trash); nothing moves | `bdnex write` |
| **Write, convert and move** | the same, then each file goes where your path templates say (see the **Paths** view). A CBZ whose tags are already right is only moved, not rebuilt. Tick **Only move the files** to skip the tags and the conversion for this run (a CBR stays a CBR) | `bdnex move` (`--as-is`) |
| **Send the metadata to Komga** / **Compare with Komga** | updates the books in Komga through its API, only what differs (needs `komga.url` and `komga.api_key`) | `bdnex komga push` / `show` |
| Repair, convert PDF or CBR to CBZ | | `bdnex repair`, `convert` |
| Update the albums from their stored pages, read changed files again | | `bdnex import --reparse`, `update` |
| **Read again the files on the disk, and check their archives (update)** | tick *read every file again*, choose the formats (CBZ and CBR) and, for a run that was stopped, *skip the files read in the last…* | `bdnex update --all format:cbz , format:cbr --not-read-for 2d` |

**Preview** first (nothing is changed; the report is in the window), then **Run for real**, which asks once more. A view of more than 2000 files is cut to the first 2000.
Where the files go is set in **Paths** (the series and one-shot templates, with where every file would land before you save) and the
[writing guide](writing.md#path-templates). Editing a field in the library does not change the files until you run **Write**.
A single file has the same actions in the **Files** view.

## People

The People page lists every credited name, each a link to their albums. Three tools clean the list:

- **Merge**: tick two or more spellings of one author, then **Merge** and choose the name that stays. All their credits become his, and the old spellings are remembered:
  a later import that finds one credits him instead of creating it again.
- **✎ Rename**: changes one name. If the new name is someone else's, the two become one.
- **⑂ Split**: for a name that is really several people (`Moebius, Giraud`). Type who they are, separated by `;`: each gets every credit, and the old name is remembered.
  A form about to save a name like that asks first whether it is two people.

Each change is one step that Undo takes back, and needs `api.allow_changes`. The comic files keep their old tags until you write them (Tasks).

## Choose the columns of the Library's table

The **▾** on a column header opens the list of fields: **+** adds one right after that column, **−** takes one away. Volume, series, title, year, authors, publisher, collection, category, genres,
language, kind, edition, format, pages, size, added (when the file came into the library) and the usual ones. A click on a header sorts by it. The choice is kept in your browser; *Put the usual columns back* undoes it.

## Wishlist

For the albums you want to buy or find one day. **Add albums…** opens the same search of the album list as "Match with a different album…" (or give an album's address or number): **Want it** writes the album down from the list at once, offline, and
a task then reads its page and downloads its cover (**Fetch missing details (N)** appears when some album still lacks its page or its cover, say because the server was restarted before the task finished, and starts it again, for the pages that were not available). **Add from BDGest tops…** wishes for the albums of the readers' Top 5 of [bdgest.com](https://www.bdgest.com/top): choose **a month** (the readers' favourites by origin, and the albums of that month the editors reviewed), **a whole year** (the Top 100, for all origins or one) or **an address** you paste. The window shows the address it will read, then the covers: tick what you want (an album in several lists is one choice; the ones you have or already wish for are greyed out), and **Add N to the wishlist**. The page is kept compressed in your library, so asking for it again reads it offline (with the latest reader of bdnex); **Download it again** asks the site again, as the votes change during the month. The same from the terminal: `bdnex wish top 09/2026`.

Tick albums on the list and **Remove the N ticked** takes several wishes off at once (one step Undo takes back).

Each album shows its authors, year, publisher and genres. The box above the list searches the title, series, authors and publisher; **Sort** orders it (date added, title, series, year, author, publisher; the arrow flips the way; the page remembers your choice) and **genre**, **year** and **series or one-shots** narrow it (genre and year with what they hold). The list loads as you scroll: the sorting and the filters are done on the whole list by the server, so the albums that load later go on from the same order. Tick albums (a box on each; **Tick the N shown**) to **Remove** them or to **Download JSON** / **Download CSV** (title, series, volume, year, publisher, authors, genres, address, day wished: the file is made in your browser). If a task is reading the details of the wished albums (you started it, or it was started before you opened the page), its progress is shown above the list.

Click a wished album (its title or cover) to open its window: authors and genres, each a link to the albums you already have with them, the summary, the page; they are there once the task has read the album's page. When a file is linked to a wished album, by an import or by hand, the wish is granted and the album leaves the list
by itself; **Remove** takes a wish back. Each change is a step that Undo takes back, and needs `api.allow_changes`. The same list is `bdnex wish`. In **Series**, the ♡ next to a missing volume wishes for it (♥: it is wished; click again to take it off).

## Tasks

**Tasks** runs the commands of the command line: `init`, import, `reparse`, write, move, convert, repair, undo, relocate, `update`, Komga, the trash, `reset`.

**Run a task** (`#/tasks`) is where a task is started; a task's **own page** (`#/tasks?job=973`) is where it is followed.

1. **Which files?** (optional): search by series, author, title, publisher, year, file name, folder or format, or use the filters (no album, damaged, to review...). With no search, a task takes the whole collection.
2. **Which task?**: each task is a closed card, open the one you want. **Preview**, then **Run for real**: the page of the new task opens.
3. **The task's page**: its status, the output, and the questions it asks (which album is right, which side wins). A banner, the tab title and **Notify me** tell you when one waits, even from a phone. The list of runs is beside the output (and under the forms, with the ones running now first); **+ New task** goes back to the forms. Every "see the output" link opens the task's page.

**A restart while a task runs** (`docker compose up -d` with a new image, a reboot): the container is stopped (10 s to finish, then killed) and the task ends with it; it shows as **interrupted** in the runs list. Nothing is left half done in the library: every change is one SQLite transaction (`update` records each file as it reads it, so a stopped run lost at most the file it was on), and the files of `write` / `move` are built beside the original, checked, then put in place. Start the task again: `update` with *skip the files read in the last…* goes on where it was. A task never restarts by itself.

Tasks wait in **three queues that go side by side**, one task at a time in each: what **reaches the site** through the page fetcher (the album list, the pages an import, a rematch or the [wishlist](#wishlist) read), **downloading covers** (plain requests, no fetcher), and the rest (what updates the library: confirming, linking, editing...). So a long read of pages never holds up confirming files. A task that **acts on what the library holds** (writing tags, moving files, sending to Komga, converting, repairing, undoing, an import that may move files, emptying the library) waits until **every queue is done**, those queued before it included, and nothing starts beside it, so the library is in its final shape when it runs. What you ask meanwhile waits its turn (**Cancel** takes it out of the queue). Anything else (`missing`, `stats --by`, `review --auto`, `mark`, `init --mirror`) is the command line:
[Features by tool](features.md). The safety rules are in [the API guide](api.md#tasks-and-what-allow-changes-means).

## Undo and redo

The round **↶ ↷** buttons at the top right (or **Ctrl-Z** / **Ctrl-Y**) take back and redo your edits to the library: a form, linking, confirming, a kind, a version, the People tools. The last 50 steps are kept.
On a small screen they are in the **☰** menu.

- A **comic file is never touched** by undo: moves, writes and conversions are taken back with [`bdnex undo`](writing.md#taking-a-run-back-bdnex-undo), and the trash from the Trash page.
- An undo is **refused** when something else changed the same rows since (an import, a task): nothing is changed, so a newer change is never overwritten.

## Good to know

- **Pictures of your files are kept.** Opening a CBR or a PDF to read its first page is slow, so the page keeps a small JPEG (400 px, about 30 KB) of each file in the `files` folder of `cover.dir` (in Docker, the `/covers` volume).
  It is safe to delete: it is made again when needed.
- **A button that starts something** shows a spinner, and a green tick when it worked.
- **Ticks belong to the view you see**: choosing another folder or filter clears them, so a bulk action never reaches a file that is not on screen.
- **The box above the folders** finds a file by a few letters, like `fzf` (`gun t3` finds `Gunnm - T03 - …`); **Enter** opens the first hit.

## On a phone or a tablet

Open the page through your [reverse proxy](docker.md), with the login. On a small screen the **☰** button drops the menu down, windows fill the screen,
**Folders and filters** opens as a drawer, and a file you tap opens as a sheet (**‹ ›** go to the previous and next file).

```{figure} ../_static/screens/web-phone-library.png
:width: 240px
:alt: The Library on a phone, as small icons

The Library as small icons.
```

```{figure} ../_static/screens/web-phone-file.png
:width: 240px
:alt: A file next to its album on a phone

A file: both covers, what the file says and what the album says, and the buttons.
```

The screenshots use the demo library, not a real collection.

## What is not on the page

`missing` (the shopping list), `stats --by`, `review --auto`, `candidates`, `mark` and `init --mirror` are the command line (see
[Features by tool](features.md)).

## When the disk fills up

A converted or replaced file waits in the trash, so the disk holds both until the trash is emptied. When the disk of the trash has less than 20 GB free (on a small disk:
less than 5%) and the trash holds something, a red triangle appears next to **Trash** and the Trash page says how much is free and how much the trash takes. Nothing is
deleted by itself.

## Search by the cover

For a file whose name says nothing. In **Match with a different album…**, for one file at a time and only when you press **Read the cover**:

| Who reads it | What leaves | What you get |
| --- | --- | --- |
| **This computer (OCR)** | nothing (a language file of 1 MB is downloaded once) | the letters it could read: drawn ones are often missed |
| **OpenAI**, **Claude** | the first page, made small, and the file's name when its box is ticked | the title, and the details printed on the cover |
| **OpenAI: find the book on the web** | the same | which book it is, and its details, each with the page it comes from |
| a [plugin](../dev/plugins.md#looking-at-a-cover) | what it says | words, details or pages it found |

**Find the book on the web** does more than read. The model recognises the cover, searches the web, and gives the series, the volume, the title, the people, the publisher, the ISBN, the date, the
pages and a summary. Each detail shows the site it was read on: open it to check. bdnex drops a detail whose page the search did not return, and a value the form would refuse (an ISBN with a wrong
digit). The same book in Bédéthèque's list is shown under it, to link the file in one click; when there is none, create the album from the details. It takes 10 to 20 seconds, sometimes up to two
minutes, and costs 2 to 5 cents (the usual price is shown before you press the button, what it really cost after). It says which *edition* the cover is: an English cover gives the English one. It uses `ai.find_model` (empty: `gpt-6.1-terra`), not the model of the other
actions: on 13 covers the small model was wrong, and sure of it, on one. `ai.find_cover: false` turns it off.

The AI needs its key ([AI settings](checking-matches.md)); it uses the model chosen there. The price is shown before, and what it cost after. `ai.read_cover: false` turns it off.

Correct the words if needed and press **Search these words**: you choose the album as always, and its cover is compared with the file's once it is linked.

**When no site has the book**, tick the details to keep and press **Create the album from the cover…**: the edit form opens with them, and nothing is saved before you
press Save. For a file that has an album, only its empty fields are filled. The AI is asked to copy what is printed and to leave the rest empty, and must give the words it
read each detail from: bdnex drops a detail that those words do not hold. **✓ read twice** means that this computer read it too; check the others against the cover. It can still misread.
