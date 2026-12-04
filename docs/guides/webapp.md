# The web page

`bdnex serve` (or the [Docker image](docker.md), which runs it) opens your library in a browser: a wall of covers, the series you
miss volumes of, the matches to check, and the same operations as the command line, with their output as they run. This page is
for the person using it. The JSON API behind it, for scripts, is in [the API guide](api.md).

```{important}
The page is **read-only** until you allow changes: `api.allow_changes: true` in the configuration, or `bdnex serve --allow-changes`
(in Docker, set it in `/config/bdnex.yaml`). A badge at the bottom of the left menu says which mode you are in. Under it, the version (`v0.21.0`) and, when the code is not exactly a release, the commit (`v0.21.0 · 496697c`; a `+` means changes not committed): useful in a bug report. When changes are
allowed, **log in**: the page can then change your files, so never open it to a network without a password
([Docker](docker.md#behind-traefik-or-any-proxy)).
```

## On a phone or a tablet

The page is made to be used from a phone when you are away from the computer (open it through your [reverse proxy](docker.md), with the login). On a small screen:

- the **☰** button in the top bar drops the menu down; **← →** stay in the bar;
- **windows** (an album, the album search, the edit form, a task's questions) fill the screen, with a **×** that stays in view when you scroll;
- in **Library**, **Folders and filters** opens the folder tree and the filters as a drawer over the files. Pick folders, then **Show the files** (or **×**);
- a file you tap opens as a **sheet**: both covers, what the file says next to the album, and the buttons. **‹ ›** at the top go to the previous and the next file of the list without closing it, **×** goes back to the list;
- the file table keeps the file name and a tick box; the details are in the sheet, and the icon views work the same way.

```{figure} ../_static/screens/web-phone-library.png
:width: 240px
:alt: The Library on a phone, as small icons

The Library as small icons.
```

```{figure} ../_static/screens/web-phone-folders.png
:width: 240px
:alt: The folders and filters drawer on a phone

The folders and filters, as a drawer over the files.
```

```{figure} ../_static/screens/web-phone-file.png
:width: 240px
:alt: A file next to its album on a phone

A file: both covers, what the file says and what the album says, and the buttons. The arrows at the top go to the next file.
```

```{figure} ../_static/screens/web-tablet-library.png
:width: 420px
:alt: The Library on a tablet

On a tablet the menu stays on the left and the files show as icons (the screenshots use the demo library, not a real collection).
```

## The views

The left menu lists them. A link can carry a search (`#/albums?q=series:nains`, `#/series?name=nains`, `#/files?q=format:pdf`), so you
can bookmark one. The **← →** buttons under the logo are the browser's back and forward (Alt+Left and Alt+Right work too), which helps
when the page is opened as an app or on a phone. In Library every step is remembered: Back closes a file's sheet, then shows the folders again, then goes to the page before. The round arrow on the edge of the menu slides it away to give the page
the whole width (the Library and Review tables gain the most), and brings it back; the page remembers your choice.

| View | What you do there |
|---|---|
| **Overview** | the numbers (albums, series, files, to review, damaged files, albums to fetch: click a tile to see them), files by format, albums by decade, your import sources |
| **Library** | your whole collection as the review screen shows it (hover a dot, a number or a mark for what it means, or open the **What do these mean?** legend above the tree; a folder marked **≠** holds files of more than one series, or that would not land in one folder when you move them: *Only the folders to check* shows just those, opening one says why and offers *Edit the files of this folder…* or *It is fine as it is*): the **folders** coloured by what they need ({green}`green` confirmed, {cyan}`cyan` auto matched, {orange}`orange` medium match, {red}`red` doubtful or no album, with `confirmed/total` and `!n` doubtful) and the **filters** (colour, link, review, quality, kind, category, collection, genre, author, series, publisher, format, language). Tick folders or filters to list their files; click a file for its cover beside the album's, why it is flagged and where a move would put it, then **Confirm the match** or **Unlink**, choose another album with **Another album…** (see below), or open the same file in [Komga](komga.md) with the **Komga** button (it needs `komga.url` and `komga.api_key`; without them it says so and links to the settings). **Tick** files (a box on each row, shift-click for a run, **Tick all** for everything the selection holds) then **Confirm the N ticked** (they turn green) or **Unlink the N ticked**, or press **Edit the N ticked…**: one form for all of them, as the review screen's `E`. What they share is shown grey, where they differ orange; type a value to set it on all (`-` or **Clear** empties it, **Restore** puts it back to what the site says), choose the kind (series or one-shot: a one-shot greys the series name out), and give each file its volume (or `HS 1`, `INT` for a book with no number). Everything is checked first: one refused value writes nothing. Saving changes **only the fields you typed** (a category does not touch the series, the volumes or the authors), a file that has no album is left alone and named (unless none of the files has one: then each gets an album written by hand, titled after its file name or the title you type), and the files' matches are confirmed only when the form says which album they are (a series, a title, a volume, the kind) or when you tick the box. The box above the list searches the albums with the terms of [`bdnex ls`](queries.md) (`series:nains year:2010..2015 ^genre:humour`): the files of the albums found are listed, and the search can be combined with folders and filters. The address keeps the selection (`#/library?folder=Series/Nains&facet=Colour:red&q=series:nains`), so you can bookmark it |
| **Albums** | (not a page of its own any more) `#/albums?q=…` opens the **Library** with that search, so a name in an album's credits still links to "all the albums of this person" and the list has everything the Library has: the views, the sheet of a file, ticks, **Actions**, **Edit all N of this search…**. An album's popup (`#/albums/12`) still opens over it |
| **Series** | each series with a progress bar. Open one: every volume, filled when you have it, dashed when you miss it (it opens the album's page on the site) |
| **People** | every credited name, each a link to their albums. Tick two or more spellings of one author and press *Merge*: choose the name that stays (and how it is written) and their credits, in every album and role, become his; the other names are listed under him (`also: …`) and remembered, so a later import or reparse that finds the old spelling credits him instead of making it again. ✎ changes one name (a name that is someone else's makes the two one person). **⑂** splits a person who is really several (`Moebius, Giraud`): type who they are, separated by `;`, and each gets every credit; the old name is remembered, so a later import or edit that brings it credits all of them. A form that is about to save a name like `Moebius, Giraud` (nobody's, but both parts are people) asks whether it is two people first. Each change is one step Undo takes back, waits behind a running task, and needs `api.allow_changes`. The comic files keep their old tags until you write them (Tasks page) |
| **Review** | the matches that wait for a look: the file's cover beside the album's (click either to compare them large and read the file's pages), a table of what the file says next to what the album says (a different value in red), the album's details and page, then **Keep the match** or **Unlink**. A file you already confirmed is not listed |
| **Duplicates** | the files that look like one book (and the spare versions of the `_versions` folder, next to their main file), a group at a time: covers (click to read), name, where each is and where `move` would put it, size, pages and sharpness, a Komga button, **Match with an album…** and **Edit…** (the Library's dialogs, opened on top of the page: close one and only that card is read again, and it goes away if its files are no longer a duplicate). The header gives the album's series, title, volume, who made it, publisher and year; each file says whether its own embedded tags agree with that album (a `⚠` names the fields that differ: a quick way to spot a bad match). **Compare** (📖, above the files) opens them all side by side with one control that turns every page together. Choose what each file is (**Keep**, **Spare version**, **Another version…** with a note, **Trash**), then **Resolve** (it waits until every file has an answer and at least one stays). *Use the suggestion* fills the best file; *Not a duplicate* drops the group; *Show the resolved ones* lists the decided groups to change them; *Settle identical copies…* trashes the extra copies of identical files (a preview first); *Scan covers* reads every file's first page once so covers that look alike are found. While a task runs, your decisions wait in the queue behind it (the group leaves the list and the page says when it is done) |
| **Health** | the report of [`bdnex check`](maintaining.md#is-the-library-healthy-bdnex-check) and the duplicates |
| **Tasks** | the operations of the command line, previews and real runs, and the list of earlier runs |
| **Files** | every file (search `format:cbz corrupted:true tagged:false`), with an **Actions** menu per file |
| **Trash** | the files that were replaced; **Restore**, or **Restore and place** (back where its album belongs) |
| **Paths** | where `bdnex move` puts your files: the series and one-shot templates and the rules, checked as you type, with **where every file of your library would go** (how many would move, by top folder, with examples) before you save. A button writes the "folder by category" template (Manga, Comics… from the `category` you set). Nothing is moved here |
| **Settings** | your configuration, checked as a whole before it is saved |

## Undo and redo

The round **↶ ↷** buttons at the top right (always in view, also on a phone) take back and do again the edits you make to the library itself: a form for one or many files, linking files to an album, confirming or unlinking, a kind or a version. The tooltip says what the next press would do (*Undo: Edit 600 file(s): category*), and **Ctrl-Z** / **Ctrl-Y** do the same outside a text field. The last 50 steps are kept, and a new edit ends the redo line.

Two things to know. **A comic file is never touched**: moving, writing and converting files are taken back with [`bdnex undo`](writing.md#taking-a-run-back-bdnex-undo) (Tasks), and the trash is restored from the Trash page. And **an undo is refused when something else changed the same rows since** (an import, a task, the terminal, a page-reading task that ran after a link): the message says so and nothing is changed, so a newer change is never overwritten. It also waits while a task runs.

## When a task is already running

Tasks run one at a time. What you ask meanwhile **waits its turn**: a task you start on the Tasks page shows *queued* and starts by itself, and in the Library, linking files to an album or confirming or unlinking the ticked files is done when the running task ends (the Library says so, with a link to the queue, and draws itself again when it is done). **Cancel** takes a queued task out of the queue. Editing the fields of the ticked files is not queued: it checks your values first, so it still asks you to wait for the task.

## Telling you something is happening

A button that starts something shows a **spinner** while it works, and sometimes says what it is doing (*Fetching metadata…*). When it worked and the window stays open, the button gets a **green tick** for a few seconds. If it failed, you get the error and no tick. After you link files to an album, the Library waits for the task that reads the album's pages and refreshes the file's card when it ends, so the new metadata shows without a click back on the file.

## Fixing things

- **What a file is linked to**: a file's card in the Library has a **Same album** section when the album has other files or version links: every file of the album (this one marked, **main** or **spare**, with format, pages and size), what the album is a version of and its own versions, each with an **Open** button that goes to that file wherever it is. Before you link a file to an album that already has a main file, the link dialog warns that the file would become its spare version (and go to `_versions`).
- **One album's metadata**: Albums, click the cover, **Edit**. Only what you change is saved, and a later import keeps it ([Editing](maintaining.md#editing-an-album-or-a-series)). In the **Library**, a file's card has **Edit…** (the form for the ticked files, for one file) and **Another version…** (N&B, Scénario, a dossier: the file gets an album of its own, linked to the first as its version). When other files share the album (three files linked to one site page), the form has a box **Only this file**: ticked, the file gets an album of its own and nothing changes for the others; a new volume does it anyway.
- **Many albums**: in Library, tick the files and press **Edit the N ticked…**; or type a search in the box of the Library (`series:nains year:2010..2015 ^genre:humour`, the terms of [`bdnex ls`](queries.md)) and press **Edit all N of this search…**.
- **Names in the forms**: in a field of names (the credits of an album, the writer, artist… of the Library's form) start typing: the people already in the library are suggested (several words in any order, with their number of albums); ↑ ↓ and Enter, or a click, choose one and add the `; ` for the next. A name that is not in the list is typed as it is and becomes a new person.
- **A folder, a filter or the files you ticked**: in Library, **Actions ▾**: write, move, repair, convert, send to Komga ([below](#doing-something-to-a-view-or-to-the-files-you-ticked)).
- **One file**: Files, **Actions**: write its tags, move it into place, repair it, choose its album again (it asks the same question as an import), unlink it, mark it as a spare version, or move it to the trash.
- **Doubtful matches**: **Review** shows the ones whose cover looked different, one card at a time. **Library** goes through the whole collection, folder by folder or by filter, and confirms or unlinks a file. The duplicate comparison and the rest are still in the [review screen](checking-matches.md#the-review-screen-bdnex) (`bdnex` in a terminal).

Ticks belong to the view you see: choosing another folder or filter clears them, so a bulk edit or an action never reaches a file that is not on screen.

## Reading a file

A file's card in Library has a **Read** button (and each cover shows one when the mouse is over it, or as a small ▶ badge on a touch screen): the pages one at a time, with ← → or Space, a tap on the left or right side, a swipe on a phone, or a page number. **Pages** shows the first pages as a grid, which is the quick way to check the credits; **Zoom** enlarges the picture for small print. It only reads: for the whole comic, the **Komga** button opens it there ([Komga](komga.md)).

In every reader (this one, the Review page's *Compare closely…* and the Duplicates page's *Compare*) a page that is still loading shows a **spinning wheel** over the page that was there, dimmed: a PDF or a CBR can take a while to open on the server, and the page number has already moved. A **cursor** under the page goes quickly to a page: the number follows it as you drag, and the page opens when you let go (in *Compare* it turns every file's page at once).

## Three ways to look at the files

The three buttons at the right of the Library toolbar choose how the files of a selection are shown, and the page remembers the choice: **details** (the table), **small icons** and **large icons** (the first page of each file, with its colour and a tick box; a click opens its card) and **compare covers** (see below). A file's kind is a small coloured badge with a picture: 📦 CBZ (blue), 🗜 CBR (orange), 📕 PDF (red), 📖 EPUB (green). The card shows the file's tags next to the album's values (a different value in red), the album's summary, and the buttons to confirm, unlink or choose another album.

**Pictures of your files are kept.** Opening a CBR or a PDF to read its first page is slow, so the page keeps a small picture (a JPEG 400 pixels wide, about 30 KB) of each file in the `files` folder of the covers folder (`cover.dir`, next to the folders of the sites' covers; in Docker that is the `/covers` volume, so a new container keeps them). The first time a file is shown the archive is opened and the picture kept; after that the list is quick, even when the drive of the comics is not mounted. A picture that is missing (you emptied the folder) is made again by itself, and a file that changed gets a new one. The folder only holds copies: it is safe to delete, and nothing else reads it.

**Compare covers** is for confirming many matches at once. Choose a folder (for a big collection, a letter group such as D) and press the fourth view button: every file is a pair, its own first page on the left, the cover Bédéthèque shows for its album on the right (the cover of the edition you chose, once downloaded; "Bédéthèque: no cover saved" when the album has none), with a "covers 87%" mark where bdnex measured how much they look alike. Click a pair to tick it (shift-click ticks from the last tick to this one), or press "Tick the N shown", untick the pairs that differ, then "Confirm the N ticked". Tick "only not confirmed" to leave out what you already confirmed: the ones you confirm leave the list and the next ones come in, so you can go through a letter in pages of a hundred. "details" on a pair opens the file's card.

## Finding a file by a few letters

The box above the folders in Library works like `fzf`: type a few letters of a file's name, its series, its title or its folder, in order but not side by side, and the best matches show at once (`gun t3` finds `Gunnm - T03 - L'ange de la mort`). Each word must match; accents and case do not matter. **Enter** opens the first one, the arrow keys move through the others: the page goes to its folder and shows its card.

## Doing something to a view or to the files you ticked

In Library, the **Actions ▾** menu on the toolbar runs a task for the files you ticked, or for **everything in the view** (the folders and filters you picked) when none is ticked, as the review screen's Actions panel does:

| Action | What it runs |
|---|---|
| Write the tags into the files | `bdnex write` |
| Write the tags and move the files into place | `bdnex move` |
| Repair the damaged files | `bdnex repair` |
| Convert PDFs or CBRs to CBZ | `bdnex convert` |
| Send the metadata to Komga / Compare with Komga | `bdnex komga push` / `komga show` |
| Update the albums from their stored pages | `bdnex reparse` |
| Read the changed files again | `bdnex update` |

A window says how many files it is for. **Preview** first (nothing is written; the report is in the window), then **Run for real**, which asks once more. A question the task asks, such as a file that is already in place, is answered in the same window. The Tasks page runs the same tasks on a search or on the whole collection; it is a separate page, so a view you have open here is not carried over to it, which is why the menu is here.

```{important}
A view of more than 2000 files is cut to its first 2000 (the window says so): narrow it by folder or filter and do the rest in another run.
```

## Choosing the album of a file

In Library, **Match with a different album…** (or **Search for its album…** for a file with none) on a file's card, or **Match the N ticked with an album…** on the toolbar for several files, opens one window like the review screen's `o`, `i`, `a` and `t`:

- **Likely albums** (one file): what the matcher thinks, best first, with its score and verdict (confirmed, contradicted...).
- **Search the album list**: offline, over every album of Bédéthèque, words in any order. For a hit, **Use for this file**, or **Its series, by volume**: the ticked files get the albums of that series by the volume number in their names.
- **An address or a number**: an album's page or number; a **series page** (`…/serie-N-BD-….html`: each file gets the album with its volume); a bdtheque.com series page; a Comic Vine issue (one file) or **volume** (each file gets its issue by number).
- **Search Comic Vine**: by name, then the volume. Comic Vine needs `comicvine.api_key` (without it the window says so), and each issue read is one of its 200 requests an hour.

Nothing is linked yet: a table shows the album each file would get. Untick a file to leave it as it is (for a Comic Vine volume, pick another issue from its list), then **Link N files**. The links are written at once; for Bédéthèque the pages of the new albums are read by a task you can follow from the link that appears.

## Tasks

The **Tasks** view starts the operations of the command line: download the album list (`init`), record files, import, update the albums
from the stored pages (`reparse`), write, move, convert, repair, undo, relocate, find files you moved by hand, read changed files
again (`update`), compare with and send to [Komga](komga.md), empty the trash and `reset`. The page has three steps:

- **Which files?** (optional): choose where to search (anything, the series, an author, the title, the publisher, the genre, the year, the file name, the folder, the format), type what to look for, and switch on filters if you want (no album, damaged, waiting for a review, album not fetched, spare versions, PDF, CBZ or CBR). You do not need to know the field names: the page shows the search it made, in the terms of `bdnex ls` (`series:"les nains" format:pdf`), which you can also type yourself. The files that match are listed with a tick box each (all ticked); untick the ones you do not want. With no search, a task on files takes the whole collection.
- **Which task?** The tasks that work on files show the scope they will use ("On the 12 ticked files"); the others (import, checks, the trash, `relocate`, `reset`) ask for what they need, such as a folder. Each has a **Preview** and a **Run for real**.
- **Output**: the report, and the questions the task asks. Below it, the earlier runs.

The same tasks are in the **Actions ▾** menu of the Library, for the files you tick there. Then:

1. **Preview** first: it changes nothing and shows what would happen.
2. **Run for real** when the preview is right. Only one task runs at a time; you can watch it and cancel it.
3. **Questions** (which album is right, which side wins a conflict, what to do with a duplicate) appear at the top of the task, with the
   same keys and colours as the terminal. A banner on every view, the tab title
   ("❓ bdnex: waiting for you") and, if you press **Notify me**, a notification tell you when one waits, even from a phone.

Anything else (`missing`, `stats --by`, `review --auto`, `candidates`, `mark`, `init --mirror`, `aliases`) is the command line;
[Features by tool](features.md) lists it all. Details of the tasks and of the safety rules (login, token, which folders a task may
touch) are in [the API guide](api.md#tasks-and-what-allow-changes-means).

## What is not on the page

The review screen's choice of columns, the *Organised* tree (where a move would put everything), and the duplicate comparison (the page lists duplicates, the screen keeps one, both, or a version). They are in `bdnex`.
