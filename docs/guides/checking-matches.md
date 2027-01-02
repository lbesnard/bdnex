# Checking the matches

A big import by `--auto=all` is mostly right and sometimes wrong. These commands find the wrong ones, show what
else a file could be, and let you fix them. **Nothing here
changes a comic file, and nothing is unlinked or rematched without a decision.**

| Step | Command | What it does |
|---|---|---|
| 1. Find | `bdnex check --matches` | weighs every match against its album's page; lists the ones that look wrong, changes nothing |
| 2. Flag | `bdnex check --matches --fix` | the same, and flags them (`review:true`) |
| 3. List | `bdnex review --list` (`--json`) | the flagged files and why |
| 4. Alternatives | `bdnex candidates --low` (`--json`, `--cover`) | for each file in doubt, the other albums it could be, with the evidence |
| 5. Decide | `bdnex review`, `bdnex import --album ADDRESS FILE`, `bdnex edit` | keep, unlink, choose again, or fix a field |

What the checks compare (the file's own tags, the volume, the year, the authors, the other files of the folder) is
described in [Importing](importing.md). The page of an album has to be read for the year and
the credits to be known: run `bdnex import --fetch` (and `bdnex import --reparse` for pages already stored) first, otherwise most
files are `unverified`.

## Settling the doubtful ones at once: `bdnex review --auto`

```{how} cli
```

`bdnex review` asks about each flagged file, one at a time, in the terminal. When there are thousands (an import flags every file whose cover does not
look like its album's, and a different edition or a PDF's first page often does not), `bdnex review --auto` weighs
**every flagged file and every match applied under `match.strong_threshold`** (an older `import --auto=all` applied the
ones in the middle unasked) and settles them by rule, asking nothing but one question before it changes anything.
It weighs each with what the library knows: the album's page, the file's own tags (year, author, address) and, with
OpenCV, the file's cover against the album's saved cover.

| Verdict | Means | What `review --auto` does |
|---|---|---|
| `kept` | something other than the name confirms it (the year, an author, the file's tags, a cover that looks alike by `match.cover_vote_min`) | the flag goes |
| `wrong` | something contradicts it (another volume, another series in its tags, a cover that looks little like the album's) | switches the file to a better album if the covers of its other candidates find one, else unlinks it |
| `unconfirmed` | nothing confirms it, nothing contradicts it | nothing: no evidence is no reason to ask you (a flag a medium match got is taken back) |

**The covers of the other candidates.** For each `wrong` file it compares the covers of its best other candidates
(`--candidates N`, 5 by default; `0` turns it off; `--no-cover` skips every cover) and says, for each file, the covers it
compared. A cover already saved is read from disk, any other is one request (a picture only; no page is read). When one
looks like the file's (`match.cover_vote_min`) and is clearly ahead of the album now linked and of the others (the rule
of the cover vote at the end of an import), the file is linked to it (the library only, as `import --album
--database-only` does). Otherwise it is unlinked and remembered as skipped, so `bdnex import --skipped` decides it again:
it comes back when it is strong, or when a cover clearly votes for one candidate.

A switch is counted only when the library shows it: if the better album already has another file (a duplicate), the import
refuses it, the file stays on its contradicted album, flagged with the reason, and the summary says so. The summary also says
why the unconfirmed ones could not be judged (most often: the album page was never read, so `bdnex import --fetch --select
partial:true` is the next step).

Files you chose (`import --album`, `review`) and the ones read from their own tags are never looked at. The usual order:

```bash
bdnex review --auto -n                # the numbers and what would change (the covers of the candidates are requested)
bdnex review --auto                   # settle them (asks once; -y to not ask)
bdnex import --skipped --auto=all     # then decide the unlinked ones again: strict, and the covers of the best candidates vote
bdnex review                          # what is still flagged, one by one
```

`-n` shows only the counts. `--json` prints the verdicts, with the evidence and the better album found, and changes
nothing. A digital edition whose cover differs from the print album's is contradicted by its cover alone: with no better
album it is unlinked, and `bdnex import --album` links it back. A shorter way to type it: an [alias](configuration.md#aliases-commands-with-a-name-that-says-what-they-do).

## In the web page

```{how} web
```

`bdnex serve --allow-changes` opens your library in a browser ([the web page](webapp.md)). Two views are for matches:

- **Review**: the doubtful matches, one card at a time: the file's cover beside the album's, then **Keep the match** or **Unlink**.
- **Library**: everything, with the **folders** on the left coloured by what they need and the **filters** below them.

Every file has one of four colours, and a folder takes the colour of its worst file that you have not confirmed. The shape says it too, so colour
is never the only sign:

| | colour | meaning |
|---|---|---|
| `●` | {green}`green` | **confirmed**: you decided (kept the match, linked it, or said there is no album online) |
| `○` | {cyan}`cyan` | **auto matched** (a strong match: the import's score is at least `match.strong_threshold`, nothing against it), **manual** (you chose the album) or **AI matched** ([the AI](#let-an-ai-do-the-first-look) chose or kept it), not confirmed yet |
| `◐` | {orange}`orange` | **medium match**: applied with a lower score, not confirmed yet |
| `✖` | {red}`red` | **doubtful** (flagged: something is against the match) or **no album**, not confirmed: look here first |

On a file's card: **Confirm the match**, **Unlink** (remembered as skipped, so `bdnex import --skipped --auto=all` decides it again; an unlink is
not a confirmation), **Match with a different album…** (likely albums, a search of the whole album list, an address or number, a whole series by
volume, Comic Vine) and **Edit…**. With files ticked the same are in the toolbar, and **Confirm the N ticked** clears a whole selection. The
fourth view button shows each file as a pair of covers, its own and the album's, so a page of matches can be checked at a glance.

When you link a file to an album that **already has another file**, it is linked as a spare version (**Duplicates** decides later which one stays).
On the command line that is `bdnex import --album ADDRESS FILE --keep-both`.

A folder marked **≠** holds several series, or files that would not land in one folder when you `move` them: open it to read why, edit its files,
or say **It is fine as it is**.

Each decision is written at once to the library, and **↶ ↷** take it back. Files you confirmed are not asked about again.

### Quality: how sharp a file is

```{how} cli web
```

The **DPI** column and the **Quality** filter say how sharp a file is: its resolution in dots per inch. A PDF knows how big its pictures are
on the page (a real number); a CBZ or CBR only has pixels, so its number (shown with a `~`) is an estimate made as if a page were
`quality.page_height_in` inches high (11.7). The tiers are *low* (under 120 dpi, red in the column), *fair* (120 to 180, orange), *good*
(180 to 260) and *high* (260 and more). To find the albums worth getting again, open **Filters, Quality, low** (or `bdnex ls --files dpi:..120`).

Files imported now are measured as they are read. The ones that were in the library before are **not measured yet** (their own filter value):
`bdnex check --quality` measures them, several at a time (`--workers`, or `write.workers`), and only the ones that have no number, so it can
be run again and stopped with Ctrl-C. `--again` measures all of them again, after changing `quality.page_height_in`. A PDF drawn with vectors has no
picture to measure and stays *not measured*. The same number is in the question bdnex asks when a file arrives for an album that already
has one (see [Duplicates, versions and the trash](versions.md)): a sharper file is suggested.

## Editions

An album page on Bédéthèque lists every **edition** of an album: the original (`EO`) and its reprints (`a2005`, `b2016`...). They often differ in the cover, the publisher, the ISBN, the page count and the weight. A file is one of them; before, bdnex described every file with the original's facts.

bdnex keeps the list with the album (it is read from the album page, or from the page already stored for an album read before) and remembers, **for each file**, which edition it is (two files of one album can be two editions). Nothing is chosen on its own unless the cover is sure: a file with no choice is described by the album, which is the original's facts. A file that is an edition gets that edition's publisher, ISBN, date, page count and format in its `ComicInfo.xml` (and an `Édition: a2005 · Glénat · 08/2005 · 216 p.` line in the notes); the album itself is never changed. `bdnex ls --files edition:41070` finds them.

- **At import**: unless the album's cover is almost surely the file's (70% alike or more), the covers of **all** the other editions are weighed too, because a reprint often keeps the drawing and changes only the title. When one clearly is the file's cover (8 points ahead of the next), the file is that edition and no "cover differs" question comes. When several look alike, the page count decides if the file has the pages of exactly one of them. When it is still not clear, but the file is surely not the original (reprints often share a drawing), the closest reprint is used, so that the cover shown is the right drawing, and the file is flagged for `bdnex review` (*which edition?*): its year and ISBN may be another reprint's. When a cover that could be the right one did not download, it is flagged and no edition is recorded. Choosing the edition takes the flag off; the AI, which only says which album it is, does not. If the original is one of those that look alike, the file stays the original, without a flag. An edition you picked by hand is never changed, not even by `import --force`. This needs `cover.download`: the covers of the editions are downloaded once, for that file's album only.
- **On the web page**: an album with several editions shows, under each of its files in its popup, and on the file's card in the Library, which edition it is and **Choose the edition…**: the same view with the covers side by side, **Match by cover** and **This is it** on each. They only *select*: nothing is written until you press **Save** (Cancel or the cross leaves the file as it was). The card of the file then shows that edition's cover beside the file's. Downloading the missing covers reaches the site, so it needs `api.allow_changes`; they come in the background and the dialog fills in as they arrive.
- **For many files**: `bdnex check --editions` lists the clear ones (offline: the covers on disk), `--fetch` downloads the missing covers first (it reaches the site), `--fix` records the clear ones. The files that are surely not the original, with no reprint that stands out, are listed: choose their edition on their card. A query limits the files (`bdnex check --editions --fetch series:gunnm`).

**Albums read before this feature:** nothing has to be done, the editions are read from the page already stored. `bdnex import --reparse --select series:gunnm` (offline, no download; `-n` previews it, your edits are kept) stores them with the album, which saves reading the page each time; `bdnex import --reparse` alone does the whole library.

**Two editions are two books.** An edition you choose is not a spare copy of the original:
- A spare version you say is *another edition* than the album's main file stops being a spare (it is a book of its own; a spare of the *same* edition stays one). One step for undo. A choice made before that rule (or any spare whose edition differs from every main file's) is found by the plain `bdnex check` and freed by `bdnex check --fix` (`check --editions --fix` does it too, with the rest of the editions).
- **Names**: the default templates already end with `%ifdef{edition, [$edition]}`; if you wrote your own `paths`, add it (the end of every template, rules included) (see [Writing](writing.md#path-templates)), for example `Series/$series/$series - T$volume:02 - $title%ifdef{edition, [$edition]}`: files nobody chose an edition for keep their names, an edition gets ` [a2005]`. If two editions of one album would still be moved to the same name, `move` (and `move -n`) report an **error** for those files, naming the other file and the `$edition` fix: nothing is written over, asked about, or numbered.
- **One badge, several editions**: the site gives the badge `EO` to the original *and* to special printings (labelled `Tome 4 TL1`, `Tome 4 TL2`). When two main files of an album are editions that share a name, the later printing's own label is added (`[EO TL1]`, `[EO TL2]`), so they get two names; the plain original stays `[EO]`, and an album whose editions already have different names is not touched. A file the path template still refuses (no `$edition` in a custom template) says why in the Library's *Would go to* column, and on its card.
- **Duplicates**: files of one album that are different editions are not listed as duplicates of each other. The Duplicates page has a tick box, **Include different editions** (`bdnex duplicates --editions` on the command line), to review them anyway, for example to trash one edition. Identical bytes are always listed.

"Clear" means the best cover scores at least 12 (a right cover scores about 50, another picture about 0 to 5) and leads the next edition by 8. It is a first rule, measured on made-up pictures, not on real scans: look at what `check --editions` proposes before `--fix` on many files. Two editions that share a cover (a reprint with the same picture) are never told apart by the cover: you choose, with the page count and the weight as hints.

## By hand

```{how} cli
```

```bash
bdnex check --matches               # how many look wrong, and why (changes nothing)
bdnex check --matches series:nains  # only some files (the terms of `bdnex ls --files`)
bdnex check --matches --fix         # flag them for `bdnex review`
bdnex candidates --low --limit 5    # the other albums they could be
bdnex review                        # one by one, with the two covers side by side
```

`bdnex candidates` always needs to be told which files: a query (`bdnex candidates series:nains`), `--low` (the files in
doubt), or `--all` for every file of the library. With `--cover` each file can cost up to `--limit` cover requests, so the first
line says how many it could be. Each file is printed as `[n/total]` as soon as it is done, so Ctrl-C loses nothing.

## Comparing covers: `--cover`

`--cover` compares the file's cover with each candidate's: it reads the cover the import already saved (`cover.download`) and makes one request for any other candidate (so keep `--limit` small),
needs OpenCV, and, for an album whose page was not read, looks at the address the site uses for covers, which can be
wrong (that candidate is then not compared). A cover that is *very* like the file's settles most questions of a reissue
against an original; a low similarity alone proves nothing (scans are cropped and compressed).

## Let an AI do the first look

`bdnex review --ai` lets a language model (Claude or OpenAI) do the search you do by hand when a match fails. It finds the album of the files that have
none and corrects the doubtful ones. It reads names; bdnex compares the covers itself, on your computer.

1. The model reads the name of the file and of the 10 likeliest albums, and gives each a score from 0 to 100.
2. bdnex compares the covers of the likeliest ones with the first page of the file, one by one. The file is linked when a cover agrees and is clearly ahead of the
   others (the rule of the import: `match.cover_vote_import_min`, 15 points ahead). An album the AI is at least 90% sure of needs a cover only 30% alike, with the same lead. When none of them agrees, the covers of **all the editions** of these albums are compared
   too, the likeliest album first, until one is the file's: a reprint often has another cover. The editions are on the album's page: when it was never read, that needs `ai.open_pages`.
   Before it gives up on the names, bdnex also compares the covers of the next best albums, up to 5, that the AI found unlikely without ruling them out.
3. Else the list is searched again, up to 30 albums in all: a simpler title, the name of the series alone (then the volume in it), or the one-shots alone.
4. When the names find nothing, bdnex tries to read the title on the first page (OCR), on your computer: good with plain letters, weak with drawn or slanted ones. A language
   file of 1 MB is downloaded once for it, beside the library.
5. Last, and only with `ai.read_picture: true`, the model is sent that page as a small picture, to read the series, the volume and the title. The covers still decide.

Only Bédéthèque is used: the model chooses among the albums of your album list and has no access to the web. A reprint with another cover stays for you.

**A suggestion**: when an album is at least 90% likely by its names but its cover does not agree (a reprint, a scan with its spine), or the cover agrees and the names are not sure, nothing is linked. The file
stays red and the album is suggested on its card, in the Library and on the Review page, with its cover: **Link it** links and confirms the file, **Not this one** forgets the suggestion. The Library's filter
**AI suggestion** (*Other*) lists them. About half of them are right, so they are never linked by themselves: a red file with a link could be tagged or moved with the wrong album.

**A file ends cyan or red, as after an automatic import**: cyan ("AI matched") when it found
or confirmed the album, red when it could not (an orange match it cannot confirm turns red). Only you make a file green.

```yaml
ai:
  provider: claude        # or openai
  max_cost: 2             # dollars one run may spend
```

On the web page, the **AI** page has all of it:

- **New files, automatically**: a switch. After each automatic import, the new files that need it (no album, red or orange, as the settings allow) are checked, each once.
- **Files already in your library, now**: goes once through the whole library or a search, then stops. It says how many files there are and about what they cost; **Try it first** is the dry
  run, **Check and link** links what it finds. Which kinds you tick there is for that run only.
- **Settings** hold for both: which AI, the key, the spending limit of one run and, folded, which files it is allowed to check and how it may search.

The key is typed there (it is kept in your configuration file, and the page never shows it back), or set in the variable
`BDNEX_AI_API_KEY`, which wins (`ANTHROPIC_API_KEY` / `OPENAI_API_KEY` are used when there is no other). Type it on the page only at home or over HTTPS: over plain HTTP it can
be read on the way, like your login.

**It runs when you start it**, and, with `ai.after_import: true`, after each automatic import of `bdnex serve` (the folder watch, or **Import now**): then only on the files that
import brought, each asked about once. That spends money by itself, up to `ai.max_cost` each time. A file still in an import folder is left to the import.

A run you start takes your whole collection, or what you searched or ticked, and of those only the files you
have not confirmed that have no album, or are red or orange.

Then try it on a small part of the library first:

```bash
bdnex review --ai -n path:Nains          # sends nothing: how many files, and about what it costs
bdnex review --ai --dry-run path:Nains   # asks the AI, and says what it would do with each file; no match is changed
bdnex review --ai --apply path:Nains     # does what the dry run said; the AI is not asked, nothing is paid
bdnex review --ai path:Nains             # asks and links at once (what a dry run already asked is not paid for again)
bdnex review --ai --export ai.json       # what it decided on each file and what you made of it since
bdnex ls -s colour:cyan             # what is left for you to confirm
```

`--only none`, `red`, `orange` or `cyan` keeps to one kind of files (several times for several). The answers of a dry run are kept in `<library>.ai-answers.jsonl`; they hold as long
as the file, its album, the model and your hints stay the same.

For ticked files it is also in the Library's **Actions** (**Let the AI review the matches**).

**To improve its search**, bdnex notes each decision of the AI and why (the albums it looked at with their scores, its searches, what was read on the page) in
`<library>.ai-history.sqlite`, a small file beside the library that you can delete at any time. `bdnex review --ai --export FILE`, or **Export for improvement** on the AI page, puts
beside each decision what **you** made of the file since. Your review is the answer: there is nothing else to fill in.

| In the export | It means |
|---|---|
| `wrong` | you gave the file another album than the AI's, took it away, or confirmed a cyan match it doubted |
| `missed` | the AI found nothing, and you found the album (`it_was_shown`: it was among the albums the AI looked at) |
| `right` | you confirmed the album the AI found |
| `no album` | the AI found nothing, and you left the file without an album |
| `not reviewed` | you did not look at the file yet |

The file holds the names of files (with their folder's name) and of albums; no path, no picture and no key. Those names say what is in your collection: do not put it in a public place.

### What it may do

Each action has its own switch, in the `ai` section of the configuration and on the **AI** and **Settings** pages:

| Switch | Default | The AI may |
|---|---|---|
| `ai.find_missing` | on | find the album of a file that has none |
| `ai.change_doubtful` | on | link a doubtful (red) file to another album, or say the album it has is right |
| `ai.check_medium` | on | the same with a medium (orange) match; the ones it cannot confirm turn red |
| `ai.doubt_strong` | **off** | look at the auto matched (cyan) files too, and turn red the ones whose name says another album; their album stays |
| `ai.search_again` | on | search the album list again with a simpler title |
| `ai.search_series` | on | search by the name of the series alone, then find the file among its albums (the series' page is read when the list does not say) |
| `ai.search_oneshot` | on | search the one-shots alone, by title (a name that says OS, or has no volume) |
| `ai.open_pages` | on | have bdnex open an album's page when the cover of a likely album is missing, or its editions are not known |
| `ai.read_ocr` | on | (nothing is sent) read the title on the first page on your computer, when the names find nothing |
| `ai.read_picture` | **off** | as a last resort, look at a small picture of the first page to read its title |
| `ai.read_cover` | on | read the cover of one file, when **you** press the button ([Search by the cover](webapp.md#search-by-the-cover)): never in a run |
| `ai.find_cover` | on | find the book of a cover on the web, with OpenAI (`ai.find_model`), when **you** press the button: never in a run |

What it never does, whatever the switches: confirm a file, look at one you confirmed, unlink one, change, move or delete a comic file, or decide a
duplicate (an album that already has a file is left to you). An album of another volume than the file's name says is never taken.

- **The words it is given**: each switch has a **Show prompt** button on the page. They are fixed; your own advice goes in `ai.hints` ("an Intégrale is never a single volume") and is added at the end.
  Hints cannot make it do more than the switches allow, but bad ones can make it choose worse: measure them as below.
- **Privacy**: the names of the files (with their folder) and of albums are sent to the provider. No picture, unless you turn `ai.read_picture` on: then the first page of the files that nothing else finds, made small. **Search by the cover** sends the one you ask about, when you press its button.
- **Cost**: a run stops at `ai.max_cost`, counted from the tokens the provider reports. A model bdnex does not know the price of counts as a dear one. A file is asked about once;
  `--again` asks about it again.
- The page of each album it links is read from the site, with the usual pauses.

### Measure it before you trust it

On a library in use, follow [Testing the AI on a real library](../dev/ai-tests.md): a copy of the library, and everything else read-only.

`tools/eval_reviewer.py` (in the repository, not a `bdnex` command) asks the same questions on files **you confirmed**, which are the answer key. It changes
nothing in the library or the files.

```bash
uv run python tools/eval_reviewer.py prepare ~/reviewer-test                   # free: covers, searches and OCR are measured here
uv run python tools/eval_reviewer.py ask ~/reviewer-test                       # paid: says about how much, and asks first
uv run python tools/eval_reviewer.py report ~/reviewer-test                    # what each step does, and each model asked
```

- `all` in place of a step does the three (without a key, the free ones only).
- `prepare` takes 300 confirmed files and requests the covers it needs that are not saved yet, with the usual pauses.
- `ask` uses `claude-haiku-5-5`; the tool's help names the other models (`--model gpt-6-luna` for OpenAI). It stops at 5 dollars, and `--no-pictures` sends no first page.
- With `ai.hints` set, `ask` uses them and keeps those answers apart, so the report shows the model with and without your hints.
- The number to look at is *wrongly confirmed*: a file left to you costs a click, a wrong album costs more.
- `report` also writes `send-me.json`, to share the result: names of files and albums, no path, no picture, no key.
- Duplicates are not measured: the files you confirmed do not say which copy you would keep.
