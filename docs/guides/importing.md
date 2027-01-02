# Importing

`bdnex import <path>...` finds the Bédéthèque album of each comic file (`.cbz`, `.cbr`, `.pdf`),
reads the album page, and records everything in the library database. It does **not** modify
your files: writing tags and moving them is a separate step (see [Writing](writing.md)), unless
you ask for it with `-W`, `--move` or `--copy`.

```bash
bdnex init                       # once: download the album list the names are matched against
bdnex import                     # your collection (`collection_path` in the configuration)
bdnex import ~/comics            # a folder, recursively
bdnex import album.cbz other.cbz
bdnex import -n ~/comics         # --pretend: show what would happen, change nothing
```

## Two steps

Importing is two steps, and you can run either alone:

| Step | Option | What it does | Network |
|---|---|---|---|
| **match** | `-m`, `--match` | finds the album of each file, from the album list | none |
| **fetch** | `-f`, `--fetch` | reads the album pages: authors, publisher, ISBN, summary, genres | yes, slow on purpose |

With neither option, **both** run. An album is *matched* once its file is linked to it (series, volume
and title are known), and *complete* once its page was read.

```bash
bdnex import ~/comics                 # match, then fetch
bdnex import --match --auto ~/comics  # a quick pass: link everything, request no page
bdnex import --fetch                  # later: read the pages of every matched album; Ctrl-C and resume
bdnex import --fetch ~/comics/Series/Nains    # only the files under a path
```

A step that is already done for a file is skipped, and the report says so. `--force` redoes the
steps you selected:

```bash
bdnex import --match --force file.cbz     # wrong album? ask again and relink the file
bdnex import --fetch --force ~/comics     # read the pages again, from the site
bdnex import --force file.cbz             # both
```

Running `bdnex import ~/comics` again is therefore cheap and does the natural thing: files already
done are only counted, new files are matched, and albums whose pages were not fetched yet get
them. A file you **skipped** is remembered and not asked about again, until you pass `--force` or
`bdnex init` has downloaded new albums.

```{important}
**Every file of your collection that an import looks at ends up in the library.** A match that is applied links the file to its album. A file
that is not sure enough (skipped), a second copy of an album that already has a file (a duplicate) and a file that failed are **recorded with
no album**: only what the disk says (name, size, format), nothing is read. They show red in the Library, in
`bdnex ls --unmatched` and in the web page, so what is left for you is where you look; `bdnex import --skipped` asks about them again.
Files that arrived under a source folder (not the collection) are not recorded this way. Imports made before this was so left such files out
of the library: `bdnex check` lists them (skipped, duplicate or never seen) and `bdnex import --as-is` records them.
```

## What happens, per file

1. **Done already?** A file linked to a complete album is reported `already` and left alone
   (`--force` to redo). One linked to a matched-only album gets its page fetched.
2. **Readable?** A corrupted archive is reported as `failed`; the rest of the batch continues.
3. **Identical file?** Same checksum as a file already in the library: handled by the
   duplicate action (below).
4. **Match.** The file name, and the folder name, are fuzzy-matched against the album list
   (no network). `T01`, `Tome 1`, `Vol. 3` and `v03` (with no space after `v`) in the name say which volume it is.
   They take priority over a bare number: `Apocalypse Mania - CYCLE 2 - Tome 01` is volume 1,
   and `CYCLE 2` is part of the title. `T` and `Tome` take priority over `Vol`, then `v`.
   A `v2` in parentheses or brackets is treated as a file version.
   With another number before it, a bare `v2` can mean two things: `Series 05 v2` is volume 2, or another scan of volume 5. bdnex keeps both, and the covers decide, those of every edition
   (or you do, when you are there to answer); the name alone never links such a file. When the number belongs to the series' name (`Cyborg 009 v02`) there is nothing to ask,
   and a folder with `01 v2`, `02 v2`, `03 v2` is volumes 1 to 3.
   A matching volume number
   raises the score and a different one caps it below *strong*. If two albums with the requested volume have the same score,
   the one whose name starts with the exact numbered title before the volume marker comes first. Both scores stay the same.
   A second try uses the series and
   volume alone (`Loup Noir 5`): authors, years or a collection in the file name are not in the
   album's name. Those matches never count as strong.
   **The file's own tags help.** A file that already has a `ComicInfo.xml` (inside a CBZ or CBR, or attached to a PDF, where `write.pdf: tag` puts it) is read first. If its `Web` field is the
   address of a Bédéthèque album page (bdnex writes it, and so do other tools that took it from the site), that album
   is the first choice with a score of 100, whatever the file is called, **provided it is in the album list** (an
   address that is not there, such as a stale or wrong one, or an album newer than your list, is not trusted: the name
   is used instead, and `bdnex init` refreshes the list; `-vv` says when an address was not trusted); a `Series` and a `Number` add a
   `series number` search like those made from the name. `match.use_embedded: false` turns this off. So a collection that is already tagged with bdnex, or by a tool that wrote the
   Bédéthèque address, matches without a guess from the file name. A wrong tag
   is not trusted blindly: the cover check still compares the covers.
   **What the library already knows helps.** Among the candidates whose album page was read, a year in the file name (or
   tags) within a year of the album's earns 2 points and an author in a `(group)` of the name that is among the credits
   earns 3. Nothing is ever taken away (an album whose page was never read has no year to compare, so a penalty would
   push every known album behind the unknown ones; measured on a real library it moved right matches to wrong ones).
   The albums read *during* a run are not in it until the next run.
   **Where a score comes from.** The score (0-100) is the *title score* (how many words of the name the album has, and how
   alike the texts are, with a floor when every word of the album's name is in the file name), then adjusted: the volume
   (+5 when the file's volume is the album's, -15 and at most 85 when it is another), the year (+2), an author (+3), and, for a file that
   says *intégrale* and gives no volume, +8 for an album that is a collected edition (its address says `INT`) and -8 for a single tome of the series.
   `bdnex candidates` prints each candidate's breakdown on `=` lines. The four adjustments are `match.volume_bonus`, `volume_penalty`, `year_bonus` and
   `author_bonus` in the configuration, so you can make the volume count more or less; `tools/eval_matching.py` tells you what a change does to
   the wrong matches before you keep it.
   **A strong score is not always enough.** A first choice is not applied unasked, even above `match.strong_threshold`,
   when **another album is fewer than `match.min_margin` points behind it** (10 by default; a tie between tome 1 and
   tome 2 of a series is the usual case), or when the file's own tags name another series, or the file is a supplement
   or an "intégrale" and the album a numbered tome. It is then asked about (or, with `--auto=all`, left undecided). `bdnex import -v` says which. `match.min_margin: 0` turns the margin off. A file that names its album by its
   address is never doubted.

   **A second opinion, optional: a small language model** (`match.text_model`, see below) reads the whole file name and takes points off the albums it finds
   unlike it. It only takes away, and the margin above is measured before it did, so it can reorder the choices and make a file asked about, never make
   one apply unasked that did not.

   *How reliable is it?* Measured on a library of 16,343 linked files, using the 3,588 whose album was confirmed by something
   other than the name (the year, an author, the file's own tags) as the answer key: a first choice scoring 90 or more
   was wrong 11 times in 2,876 (0.4%); with the margin, 2 times in 2,632 (0.08%), and 244 files that were right 96% of
   the time were asked about instead. Between 85 and 89 it was wrong 4.4% of the time, which is why `--auto` asks
   about those and why a first pass with `--auto=all` is best followed by a checked one (see the cookbook).
   `tools/eval_matching.py` makes the same measurement on your own library.
5. **Decide.** By default **you check every file**: the best match is pre-selected, you
   confirm, pick another candidate or skip. With `--auto` (or `import.auto: true`) a score
   at or above `match.strong_threshold` is applied without asking; between
   `medium_threshold` and `strong_threshold` you choose among the candidates; below, you
   can still pick one or skip. `--auto=all` never asks: only strong matches without a doubt are applied (`match.auto_all: medium` applies the
   medium ones too, as it did before), and the rest is skipped, then given to the cover vote (see below). Without a terminal to ask on, the import stops once and says so.
   Each question starts with a rule, so the files are told apart, and names the file as `folder/name` (the folder
   it sits in, in cyan, then the file in bold; not the whole path). The scores are coloured on a gradient: **80 to 100
   {green}`green`**, 60 {yellow}`yellow`, 40 {orange}`orange`, **20 and below {red}`red`**, so a doubtful match stands out at a glance. Colour is used on a
   terminal only: `NO_COLOR=1` turns it off, `FORCE_COLOR=1` forces it. The report at the end of the run uses the same
   colours for scores and outcomes.
   **Keys, as in beets.** Every line shows its key in brackets, highlighted: `[1]`..`[9]` pick a candidate,
   **E** enters a search, **U** types the address of the album's page, **S** skips the file, **F** skips the whole folder (the files of it still to come are not asked about; they are remembered as skipped, and `--force` looks at them again), **B** goes back to the previous file, **A** aborts the import.
   Upper or lower case, no Enter needed; the arrows and Enter work as usual. The same keys and colours are used by
   every question of every command (see [the keys](../reference/import.md#the-keys-of-every-question)). **O** (or Ctrl-O) opens the page of
   the highlighted album in your browser.
   **Back** undoes what was decided for the previous file (its link in the library, a file moved to the trash or
   to `_versions/`) and asks about it again, so a wrong key press is not final; press it again to go further
   back. It does not cross the question *is this folder one series?*, which is asked once per folder, and which also offers to skip the folder.
   **A thumbnail of the file's first page** is drawn on the far right of the question when the terminal can show
   images (kitty, Ghostty, WezTerm, iTerm2) and is at least 100 columns wide, to help the choice. Inside tmux it is drawn when
   `set -g allow-passthrough on` is set and the terminal around it is Ghostty or kitty (tmux support is best effort).
   Over SSH the terminal cannot be detected: set `import.thumbnails` (`kitty`, `iterm2`, `never`) or the
   `BDNEX_THUMBNAILS` variable, which wins over the setting. Any failure drawing it is silent.
   **The right album is not in the list?** Choose *Enter a search in the album list...* (the album you pick there is
   shown again for you to check, with **O** to open its page, before it is used; **N** returns to the list), or
   *Enter an album Id or address...* (**I**): type the album's number (the one at the end of its page address,
   `...-245127.html` is `245127`) or paste the address of its page. The album is shown for you to check before it is used.
   The search: with [`fzf`](https://github.com/junegunn/fzf) installed, it opens over the whole album list (about 370,000),
   started from the file's name and case-insensitive; otherwise you type a few words and filter their best
   2,000 hits in a Python fuzzy prompt. Esc / Ctrl-C goes back to the list. **Ctrl-O** opens the page of the
   highlighted album in your browser, in the list and in both searches, to check before you choose.
   **Abort the import** (last line of the question) stops the run on the spot. Every decision made so far is
   already saved, the file you were looking at stays undecided (it is asked about again, unlike a skipped one),
   no album page is fetched, and files imported from outside your library folder are left where they are and
   noted as *staged*. The library remembers where you stopped: run the same command again and bdnex says
   `Resuming: the last import was aborted at ...`, does not ask about the decided files again, and goes on.
6. **Same album, other file?** `duplicates.action` decides: `ask`, `skip`,
   `keep_both` or `replace` (the new file becomes the album's file; the old file stays
   on disk, unlinked).
7. **Linked.** The file is linked to the album as the album list tells it, so a decision is saved
   the moment you make it.
8. **Fetch.** The album page of a linked file is requested **at once, in the background**, while the next
   files are still being matched and asked about, and so is its series page (once per series). Every request
   goes to an endpoint that has rested `fetch.delay` since its last request (each endpoint has its own pause), and no
   more than `fetch.parallel` run at a time. As soon as an album's pages are
   here, **the album's record is built in the library** (authors, summary, date, series): `bdnex ls complete:true -c`
   grows while the import runs, and the progress line says how many albums are complete. Nothing waits for the
   network: the building reads the stored pages. The covers are downloaded in the background too, as each album becomes complete. When the last file is
   decided, the pages still on their way are waited for, with a progress bar. If a page cannot be fetched the
   album stays matched, with the URL to save. Ctrl-C stops everything: the albums already complete (and those whose
   pages are stored) are kept, and `bdnex import --fetch` continues with the rest. Nothing is requested with `-n`;
   `-v` says each page queued and each album completed, `-vv` logs each request (`grep -i fetch`). Only the
   library changes: with `--database-only` no comic file is touched either way.

### Folders with several files

A folder with several comics is, most of the time, a series whose files are its volumes, and bdnex matches
the folder as a whole (as beets does with an album folder). It looks at the file names:

| The folder holds | What bdnex does |
|---|---|
| files that each have **their own volume number** and start with the same title (`Aâma - T01 - ...`, `T02`, `T03`) | takes it for a series **without asking** |
| the **same book** in several files (`X.cbr` and `X.pdf`, or the same volume twice with a near-identical name) | not a series: these are versions, handled by the [duplicate question](versions.md) |
| anything else (some files without a volume, unrelated titles...) | **asks**, listing the files: *Is this one series?* |

**Titles made of numbers** (`14-18`, `666`): a name that opens with two or more numbers is read as the title's numbers
followed by the volume (`14-18 - T02` is the series *14-18*, volume 2, not volumes 14, 18 and 2). Such a series has no
word to look it up by, so bdnex looks for albums titled with exactly those numbers, then checks the volume. Four-digit
titles (`1984`, `2021`) are years in a file name and matched by their words as usual.

For a series, the files **vote**: each file votes for the series that has an album with its volume among its own best
matches, and the series with most votes wins when at least half of the files agree. Every file is then given
the album of that series with its volume number, which also pulls in files whose own best match was another
series (`100 Bullets` T01 matching `Stray Bullets`). A series that shares no word with the folder or file names is
never suggested. Files with no volume (specials) are matched one by one as usual, and answering *No* matches every
file by itself.

**You picked an album by hand.** When a folder was not taken for a series (its files did not agree on one), but you pick
an album of a series for one of its files, bdnex offers that series for the **other files of the folder**: it looks for
the album of the same series with each file's volume number, and asks once, with the same answers as *Is this one
series?* (yes, no, choose which files, skip the folder). **Back** takes the offer back together with your choice. It is
not offered after `--no-series`, `--auto=all`, or for a one-shot.

**A folder that holds two series** (say `Achille Talon` volumes plus a sub-series, or a few unrelated books): at
*Is this one series?* choose *Choose which files belong to it*. A list of the folder's files opens; the ones the
series was found in, and that are named like most of them, start ticked, **Space** ticks or unticks, **Enter** confirms. The ticked files become that
series. The others are looked at as the next series (the same question again, for them only), and so on until
nothing is left; at any step you can say *No* (each file by itself) or *Skip this folder*. Ticking nothing matches
each file by itself.

`--series` (or `import.series: always`) assumes a series for every multi-file folder without asking;
`--no-series` (`import.series: never`) matches every file alone. A preview, `--auto=all` and a run without a
terminal never ask: they match file by file.

### Thumbnails when bdnex runs on a server (SSH)

The picture is drawn by **your local terminal**, not by the server. bdnex sends the image through the SSH
connection as an escape sequence (a few tens of KB per file), so it works when bdnex runs on a remote machine, as
long as the terminal you type in can show pictures: Ghostty, kitty, WezTerm or iTerm2.

The only catch is detection. bdnex guesses the terminal from environment variables (`TERM_PROGRAM`,
`KITTY_WINDOW_ID`...) that SSH does not carry to the server, so tell it once, on the server:

```bash
# ~/.config/bdnex/bdnex.yaml on the server
import:
  thumbnails: kitty        # Ghostty, kitty, WezTerm: kitty    iTerm2: iterm2

# or, for one session (it wins over the setting)
export BDNEX_THUMBNAILS=kitty
```

- If you run bdnex inside **tmux on the server**, add `set -g allow-passthrough on` to the server's `tmux.conf`
  (tmux 3.3 or later), as for a local tmux. If your local terminal also runs tmux, it needs the same line.
- **GNU screen** and **mosh** do not pass the picture on: no thumbnail, nothing breaks.
- The terminal must be at least 100 columns wide; a narrower one shows no picture.
- The picture is made on the server from the file's first page, so bdnex needs PyMuPDF there (installed with it) and
  the archive tools for CBR (`unrar`).
- To check that it works, import a small folder and look at the first question (a preview,
  `-n`, never asks, so it shows nothing). When nothing appears, no
  character is printed either: a failing picture never stops an import.

### Your collection, and where new files come from

bdnex keeps one **collection**: the folder `collection_path` in the configuration, which it organises with your
`paths` templates. Comics reach it in two ways.

**1. A collection you already have.** Point `collection_path` at it, then:

```bash
bdnex import --as-is              # record every file where it is (nothing is changed)
bdnex import --select tagged:false   # match and fetch them
bdnex move                        # reorganise the folders from the templates (-n to preview, `bdnex undo` to go back)
```

**2. Folders new files arrive in** (a download folder, a NAS inbox): list them as **sources**.

```yaml
collection_path: ~/Comics
import:
  sources:
    - {path: ~/Downloads/comics, mode: move}              # emptied as the files are placed
    - {path: /mnt/nas/inbox, mode: copy, name: nas}       # read-only: the originals are never touched
```

```bash
bdnex import --sources        # what is new in every source: matched, tagged, then copied or moved into the collection
bdnex import .                # the current folder: a source (or inside one) follows its mode, with no question
bdnex import ~/some/folder    # any other folder: see "other folders" below
```

- **Where files end up:** in the collection, in the folder your templates give, with their tags written. The library then
  tracks the copy (or the moved file), under the collection root, with a relative path.
- **`mode: move`** moves the files and removes the source folders it empties. **`mode: copy`** leaves the originals
  exactly as they were: bdnex never writes, converts, moves or deletes a file under a `copy` source (`write`, `repair`
  and a plain `move` refuse it and say why; `bdnex move --copy` copies it in).
- **Importing a source twice is safe.** Each copy remembers the file it came from (path, size, date). The next
  `import --sources` reports `already copied to …` and does nothing; a file that was **changed at the source** after it
  was copied is reported and left alone (your edited copy is not overwritten), and `--force` imports it again.
- **Where the library keeps a source.** A file recorded in place under a source (`--as-is`, or before it is placed) is
  stored as `@name/path below the source`, and the source's real folder is in the library once. If the folder moves,
  `bdnex relocate OLD NEW` updates that one record (see [Paths](maintaining.md)); give a source a `name` so it keeps its
  identity if you rename the folder.
- **Flags win over the configuration for one run:** `--move` and `--copy` apply to every imported file, `--no-move`
  leaves the files from sources and other folders where they are.

**Other folders** (not in `import.sources`, outside the collection) follow `import.outside`:

| `import.outside` | What happens |
|---|---|
| `ask` (default) | one question per run: move them, copy them, or leave them |
| `move` | tags are written, the file is renamed from your templates and moved into the collection |
| `copy` | the same, and the original stays where it was |
| `leave` | nothing is touched |

Files that were left are **staged**: the library remembers the full path they came from, and `bdnex move staged:true`
places them whenever you like (`bdnex ls --files staged:true` lists them). Without a terminal to ask on, `ask` leaves
them. With `import.mode: copy|move` everything is placed and nothing is asked. Before a file is moved in, it is
compared with the files the album already has: see [Duplicates, versions and the trash](versions.md).

### Covers as files

When an album's page is read, its cover is also downloaded (one more polite request) and kept as a real image file
in `cover.dir` (`~/.local/share/bdnex/covers`), in a folder of its own: `<source>/<album id>/cover.jpg`. The album id is
unique within a source, so the name is too, and the folder has room for more pictures of the album later. Covers saved by
earlier versions as `<source>/<album id>.jpg` are moved into their folders by the next import (or `bdnex check --fix`). The library links it from the album
(`albums.cover_file`, the path below `cover.dir`) next to the address it came from (`cover_url`), so
[`bdnex serve`](api.md) can show it and other tools can use it. `cover.download: false` turns this off.
The cover is requested **while its page downloads**, at the address the site usually uses (`Couv_<id>.jpg`), so the
delay of the picture overlaps the page's instead of following it. When the page names another address, that one is
requested and the first picture is thrown away; only a picture the page agrees with is ever kept.

Covers are downloaded with a plain web request, not with the page fetcher of your configuration (a browser-based one
returns the little HTML page that wraps an image, a few hundred bytes, not the picture). What comes back is checked:
anything that is not an image of at least 100 pixels (an error page, a placeholder) is **not** saved, and the report
says what was received (`cover not downloaded: 446 bytes were received, which is not an image (it starts with ...)`).
A bad file left by an earlier run is deleted and downloaded again the next time. Each cover is downloaded in the background (two
at a time) as soon as its album is complete, and compared with the file's cover when it is here (a cover that differs
is flagged for `bdnex review` rather than asked about while files are still being matched). Albums that were already
complete but lack a cover are done at the end. Ctrl-C stops all of it; `bdnex import --fetch` resumes.

A cover that is not there yet is downloaded the next time the album goes through `bdnex import --fetch`, which
covers albums imported before this existed (`bdnex import --fetch` on your library). A deleted cover file is
downloaded again the same way, and a file kept after `bdnex reset` is taken up again without any request.

### The cover vote: deciding what the title could not

With `--auto=all` nobody can be asked, so a match in the middle (a score between `medium_threshold` and
`strong_threshold`, or a strong one with another album close behind) is **not applied**: a wrong link costs more than
a missing one. When the matching is done (and before the album pages are read, so the files it links join the same fetch) those files get a second chance, as step 2 (Ctrl-C stops it and the run goes on to the pages): the covers of their three best candidates are compared with the file's cover (when none of the three looks like it, the next ones are tried the way you would by hand, three at a time, up to `match.cover_vote_tries` = 10 in all, and no more as soon as one cover looks like the file's; the list the matcher gives is only 5 long, so the vote asks it for a longer one; when no cover the site shows is the file's, the vote also reads the albums' pages that are not stored yet and compares every edition's cover, one at a time, until one reaches `match.cover_vote_import_min` (40); those may score down to 35, whatever `medium_threshold` is, and must win by the same rule). A file whose best guess is *under* `medium_threshold` by no more than 25 points ("no match: under 70") is voted on too with `--auto=all`: the title does not say, the cover may; a cover that does not clearly win leaves it skipped, except that the best guess by title is linked and flagged for `bdnex review` when its own cover is at least weakly alike (above `cover.match_percentage`, and not far behind the best cover): high confidence needs the cover, the rest is for you to look at (a candidate whose cover
was already saved costs no request; any other is one plain request, three at a time). A candidate wins when its cover
looks like the file's by at least `match.cover_vote_import_min` (40%: on files you confirmed, the median right cover scores 52, and only 18% reach 60) **and** leads the next one by 15 points; the file is then
linked as `(cover vote 78%)` and its page is read like any other. Otherwise it stays skipped, and `bdnex import --skipped`
(or `bdnex candidates FILE --cover`) comes back to it. `match.cover_vote: false` turns the vote off; it needs OpenCV.
`match.auto_all: medium` brings back the old behaviour (medium matches applied, nothing voted).

### Checking covers

With OpenCV (installed with bdnex), the front cover of each
file is compared with the album's cover (SIFT features, which cope with different sizes, crops and compression)
after its page is read. That is `cover.check: auto`; `true` insists on it (and says when OpenCV is missing),
`false` turns it off, and `--cover-check` / `--no-cover-check` decide for one run. The comparison uses the saved
cover file, so it costs no request of its own. The similarity (0-100) is kept with the file.

Below `cover.match_percentage` (3 by default) the match is doubtful. (The similarity is the share of distinctive features of one cover found in the other: measured on a real
library a right match scores about 50, not 100, an album of another series about 0, and 3 flags 5 % of the right matches while catching all the wrong-series ones and
about 43 % of the wrong-volume ones. See `tools/eval_covers.py`.)

- on a terminal, with questions allowed, you are asked at once whether to keep the match or unlink it;
- in a run that does not ask (`--auto=all`, no terminal), the match is kept and the file is **flagged for review**.

Go through the flagged files later with [`bdnex review`](#reviewing-doubtful-matches-bdnex-review). A file whose album
is already complete gets its cover compared the first time it goes through `bdnex import --fetch`.
`bdnex ls --files cover:..40` lists the doubtful ones by score, `review:true` the flagged ones.

A file that is a reprint, when it is not clear which one, is flagged too (*which edition?*): see [Editions](checking-matches.md#editions).

A flagged file is **not written or moved** by that import (`--write`, `--move`, `--copy`, `import.mode`, a source's mode): the album it is linked to may be the wrong one, and its tags and its place would follow it. The import says how many were left, and `bdnex write` / `bdnex move` place them once `bdnex review` has decided.

### Reviewing doubtful matches: `bdnex review`

```{how} cli
```

This is the one-file-at-a-time version in the terminal. For a whole collection use the web page's Library ([the workflow](workflow.md#3-review-look-fix-confirm)).

```bash
bdnex import --auto=all ~/comics     # match, read the pages, save and compare the covers: doubtful ones are flagged
bdnex review                         # go through the flagged files, one by one
bdnex review series:nains            # only some of them (same terms as `bdnex ls --files`)
bdnex review --list                  # just list them, and why
bdnex check --matches                # weigh every match against its album page and list the ones that look wrong
bdnex check --matches --fix          # the same, and flag them; then `bdnex review` goes through them
bdnex review --list --json           # the flagged files with the reason, for a script
```

### Saying which album it is: `import --album`

```{how} cli web
```

```bash
bdnex import --album 'https://www.bedetheque.com/BD-Nains-Tome-1-Redwin-de-la-Forge-245127.html' ~/comics/nains1.cbz
bdnex import --album 245127 ~/comics/nains1.cbz       # the number at the end of the address, if the album is in the album list
```

For **one file**, uses that album: nothing is searched or asked, and a file that already has an album is redone (the
page is read again). It is the way to apply what `bdnex candidates` found, from a script or by hand. An address of any
album page works, even a very recent one; a number must be in the album list (`bdnex init` refreshes it).

### The other albums a file could be: `bdnex candidates`

```{how} cli
```

```bash
bdnex candidates --low                       # the files whose match is in doubt, each with its best albums
bdnex candidates series:nains --limit 8      # chosen files, whatever their state
bdnex candidates --low --json                # for a script
bdnex candidates --low --limit 3 --cover     # also compare the covers (saved ones are read from disk)
bdnex candidates --low series:nains          # a query narrows it: the same terms as `bdnex ls --files`
```

`--low` selects the files with **no album**, **flagged** for review, whose match **looks doubtful or contradicted**
(see below) or that were matched with a score under `match.strong_threshold`. For each file it lists the best albums
of the album list (`*` is the one now linked) with their score and the evidence for and against: the file's own tags,
volume, year and authors. Only an album whose page was read has a year and credits to weigh; the others say
`page not read`, so a candidate that looks right is worth a `bdnex import --fetch` before you decide. Nothing is
requested and nothing changes (with `--cover`, one cover per candidate is requested, politely). To redo a file:
`bdnex import --match --force FILE`. See [Checking the matches](checking-matches.md) for the whole procedure.

`--cover` compares the file's cover with each candidate's (needs OpenCV, see [covers](#checking-covers)) and marks the
candidate most like it. An album whose page was not read has no known cover address: the usual one, built from the
album's number, is tried, and a candidate whose cover can not be got is simply not compared.

#### Weighing a match: `check --matches`

The first match only has names. Once the album page is read, `bdnex check --matches` (and every import, as each page
arrives) compares the file with what the page says, offline and without reading any file:

| Signal | Agrees when | Against |
|---|---|---|
| the file's own tags | their series or title is the album's (or inside it) | they name another book: **strong** |
| the volume | the file's volume is the album's | another volume, or a "supplément", "hors-série" or "intégrale" matched to a numbered tome: **strong**, unless the album's title is written in the file name (then it is probably another numbering, and only noted). A bare number that stands beside the same word in the album's title (`7 ans, c'est tentant!`) is part of the title, not a volume; `T07` always is one |
| the year | a year in the file name or tags is within a year of the album's | another year: weak (a reissue has one) |
| the authors | a name in a `(group)` of the file name is among the credits | none of them is: weak (a group is often a publisher or a scanner) |
| the folder | (`check --matches` only) the album is of the series most files of the folder are of | a folder of four files or more, mostly one series, and this album is of another series sharing no word with it: weak |

The verdict is `confirmed` (the year, an author or the file's tags agree), `unverified` (nothing independent to
compare: the volume alone confirms nothing, since the match was ranked on it), `doubtful` (a strong sign against but
something agrees, or two weak ones and nothing for) or `contradicted` (a strong sign against and nothing for). The
last two are flagged, with the reason, and **left linked**: nothing is unlinked without you. Most files are
`unverified`: a file name with no author or year gives nothing to weigh.

Each flagged file is shown with the file's cover on the left and the album's cover on the right (in one picture, when
the terminal can show pictures; see the thumbnails above), and you choose:

| Key | Does |
|---|---|
| **K** | keep the match: it is right, the flag goes |
| **U** | unlink the file from this album (it is remembered as skipped) |
| **R** | match it again: after the list, the usual match question is asked for these files |
| **S** | skip: it stays flagged for another time |
| **A** | abort the review; what was decided is kept |

A flag also goes when the file is linked to another album. `bdnex import` ends with a line telling how many files wait
for a review.

### Keeping the whole catalogue: `bdnex init --mirror`

```{how} cli
```

An import only reads the pages of the albums your files match, so the library holds a part of the site. `bdnex init --mirror` fills the rest: after downloading the album list it
compares it with the library and fetches every album that is missing (or only matched), with its series
page and its cover (saved in `cover.dir`). It uses the same endpoints and the same polite delay as an import, several pages at once
(`fetch.endpoint`, `fetch.parallel`, `--workers`). It is a long run (tens of GB of requests), so it asks before it
fetches: `--yes` answers for a script, and without a terminal it refuses to start without it.

```bash
bdnex init --mirror -n                          # how many are missing, and about how much room they take; fetches nothing
bdnex init --mirror --skip-list --limit 500     # the next 500 albums, then stop (--skip-list: the list already here)
bdnex init --mirror                             # the list, then everything that is left (asks first; Ctrl-C stops; run it again to go on)
bdnex init --mirror --skip-list --covers-only   # only the covers of the albums already here that have none
bdnex init --mirror --skip-list --no-covers     # the pages only
```

The library is the state, so there is nothing to resume: a run that stops (Ctrl-C, or 10 failures in a row, which means the site is
probably blocking) leaves what arrived, and the next run goes on with what is missing. Pages are stored compressed (about a tenth of their
size: a whole catalogue is some GB, not tens). Covers are saved as files next to your own. Albums fetched this way are in the library
like any other: `bdnex ls`, `series` and `candidates` see them, and a file you import later finds its page already stored.

### The album list: `bdnex init`

```{how} cli web
```

Matching works from the Bédéthèque sitemaps: about 55 files, 70 MB, downloaded once and kept in
the library. `bdnex init` downloads them with a progress bar; run it again whenever you want to
pick up new albums (it re-downloads all of them, about a minute, and tells you how many are new).
If you import before running it, bdnex offers to download the list on a terminal, and otherwise
stops and names the command.

`bdnex init` also reads the **series index**: the 27 letter pages of the site (`bandes_dessinees_0.html`, `_a` ... `_z`), one request each,
which list every series by name (about 25,000 lines, with the country flag). Nothing else is read for it: a series page is fetched only when
you ask for it (a series address, `bdnex import` of a file that needs it). The index is what the web page's album search (series are listed
beside the albums) and `bdnex ls --sitemap WORDS` search besides the albums. `bdnex init --skip-series` leaves it out,
`bdnex init --series-only` reads only it (and tries again after a failed page without downloading the album list).

### An album from another site: bdtheque.com

When Bédéthèque has no page for a file, give the address of its **series page on bdtheque.com**
(`https://www.bdtheque.com/series/14922/le-pere-des-etoiles-pere-ou-impairs`): on the web page (**Match with a different album…**),
or with `bdnex import --album ADDRESS FILE`. The page is fetched once with your `fetch.fetcher` (FlareSolverr and all its endpoints; there
is nothing to configure), kept compressed in its own table, and read into an ordinary album with `source: bdtheque`: title, summary,
credits (`Scénario`, `Dessin`, `Couleurs`...), publisher, genre, date, rating and cover address. `bdnex write` then puts it in the file.
The site's album list is loaded by its JavaScript, so a series page gives the **series' own data**: a series of one tome is a one-shot,
and for several tomes the volume is the one in the file's name. Nothing searches bdtheque.com: it is only used for the addresses you give.

### Matching never waits for you

Matching needs no network and no database, so it runs in background processes **ahead**
of the file you are reviewing (`import.lookahead` files), and the page fetching happens
after the review. Thinking about a file therefore never stops the matching, and the
politeness delay never stops you.

```yaml
import:
  auto: false       # true: apply matches >= match.strong_threshold without asking
  workers: 0        # processes that match names and read each file ahead (check + checksum, once); 0 = CPU cores - 1, 1 = none
  lookahead: 100    # files matched ahead of the one you are reviewing
```

On 2,000 real file names against the full Bédéthèque index: 50 s with one process, 8 s
with 13. Workers are forked, so they share the loaded index; on a system without `fork`
(Windows) matching runs in the main process.

## Recording files first, matching later: `--as-is`

```{how} cli web
```

```bash
bdnex import --as-is ~/comics     # record every file, nothing else
bdnex ls --files tagged:false     # they are in the library, not yet linked to an album
bdnex import ~/comics             # later: match and fetch them, as usual
```

`--as-is` reads each file once and stores its path, format, size, page count, checksum, whether it looks damaged,
and what its own `ComicInfo.xml` says (series, number, title... kept as the file's own `embedded` data, apart from
any album). It asks nothing, uses no network, and moves, converts or writes nothing. The files are read in several processes at
once (`import.workers`, or `--workers N`): on a big collection over a slow disk or a network share that is the part that
takes the time. Files already in the library are
left alone (`--force` records them again). `ls --files -l` shows the file's own metadata, and `embedded:` finds files
by it (`bdnex ls --files embedded:nains`). Recorded files are not "skipped": the next `bdnex import` matches them.

### An album that already has a file: `--keep-both`

`bdnex import --album ADDRESS FILE --keep-both` links the file to the album even when another file already holds it; the new one
becomes a spare version (see `bdnex duplicates`). Only the library changes, so it also works with `--database-only`.

`import --auto=all` does the same (`duplicates.unasked: spare`, the default; `skip` leaves such a file unimported, as before): a file matched to an album that already has a file is linked to it as a spare version instead of being left "not imported", with `--database-only` too (only the library changes), and the Duplicates page is where you look at the pair. The folder watch (`import --unattended`) does this by itself: it cannot ask, so another file of an album that already has one (a CBZ and a CBR, two scans) is taken as a spare version, and the Duplicates page decides which to keep. A file with the very same bytes is left in its folder instead (the Imports page lists it under "Already in the library" and can send it to the trash). `duplicates.action` set to anything but `ask` wins.

### Filling the library without touching a file: `--database-only`

`bdnex import --database-only ~/comics` matches, reads the album pages and records everything in the library, and
**changes no comic file**: nothing is moved, copied, tagged, converted or deleted, whatever `import.mode`,
`import.outside`, `import.sources` or `duplicates.action` say. A file that is a duplicate of one already recorded
is skipped (reported as a duplicate, and recorded with no album, never replaced). What bdnex does write is its own: the library, and the cover
folder (`cover.dir`). It can not be combined with `-W`, `--move` or `--copy`. The difference with `--as-is`: that one
records files without matching or network; `--database-only` does the whole match and fetch.

### Watching the sources: `watch.enabled`

```{how} web
```

With `bdnex serve` (or the [Docker](docker.md) image) running, `watch.enabled: true` makes the server look at your `import.sources`
every `watch.interval` minutes and run `bdnex import --sources --unattended` for what is new. **Nothing is asked**, and nothing is put straight into the collection:
what the watch imports waits in the **holding folder** for you to check (`watch.stage`, on by default). A look is skipped while another task runs, each one
is a task in the list of runs ("Watch the import sources"), and the setting can be changed from the Settings page without a restart.
A file is taken only once it has stood still for `watch.settle` seconds (60), so a file still being copied into the folder waits for the next look.

This is the difference between the two kinds of import. **The first import of a collection you already have** (`bdnex import ~/comics`, an empty library) works in
place: your files are where they belong, bdnex only learns them. **The ongoing imports** (new files arriving in a source) are a flow with a stop in the middle: inbox,
then the holding folder where you check what was done, then the collection when you accept it.

What the watch does with each file it takes:

| The file is | What happens |
|---|---|
| a strong match | linked to its album and put in the holding folder, to check |
| not sure by its title | its cover is compared with the covers of the best candidates (`match.cover_vote`, as `--auto=all` does): a clear winner is linked, and one only weakly alike is linked and marked for review |
| still not matched | put in the holding folder with **no album**: edit it, or match it by hand. Or tick it and press **Match the ticked again** (after `bdnex init` fetched a newer album list, say); files you confirmed or matched yourself are left alone |
| another file of an album that already has one (a CBZ and a CBR, two scans) | linked as a **spare version**, put in the holding folder; the Duplicates page decides |
| the very same bytes as a library file | left in the inbox: compare it and trash it on the Imports page |
| damaged, or not a comic archive | **rejected once**: left where it is, never imported, not read again until the file changes |
| an error on the way (the site, the network) | left; tried again at the next look |

#### Setting it up and using it, in steps

1. **Declare the import folder** in `bdnex.yaml` (in Docker, with its volume: [the five steps](docker.md#import-new-downloads-by-themselves)) and turn the watch on:

   ```yaml
   import:
     sources:
       - path: /inbox        # where new files arrive
         mode: move          # move (the file leaves the inbox) or copy (the inbox is never touched)
         name: inbox
   watch:
     enabled: true           # `bdnex serve` looks every `watch.interval` minutes
   ```

2. **Import.** Drop files in the folder and wait for the watch, or press **Import now** on the Imports page. From a terminal it is the same run:
   `bdnex import --sources --unattended`. Valid, matched files go to the holding folder (`_unsorted`); damaged ones and exact copies stay in the inbox.
3. **Check the matches.** Imports page, or `bdnex review staged:true` (or one at a time in the terminal: `bdnex review staged:true`). Fix a wrong album, or unlink it.
4. **Resolve the duplicates.** The Imports page has a link to the Duplicates page showing only the pairs with a file you just imported; in a terminal, `bdnex duplicates`.
5. **Write and move.** In the list (Imports page, or the Library with the filter above), tick the files you trust (the box at the top left of the list ticks the whole selection) and choose **Actions ▾ → Write, convert and move**; on the Imports page the **Write and move the N ticked** button next to it does the same. In a terminal: `bdnex move staged:true`.
   Their tags are written and they go where the `paths` template puts them.

Importing a folder that is **not** an import folder (not in the yaml) is unchanged: `bdnex import ~/comics/new` asks its questions in the terminal and works in place or moves, as `import.outside` says.
The holding folder is only for the unattended run (`--unattended`, which the watch uses): a plain `bdnex import --sources` places the files at once, as before.

#### The Imports page

The **Imports** page is where the flow is read and finished:

- **The status**: the watch on or off, the time of the next automatic import (the page refreshes itself, with a spinner and "12 of 51" while an import runs), and **Import now**.
- **To check**: the [Library](webapp.md#the-library)'s own list (its filters, forms and actions) of what waits in the holding folder: each file with its match, its score and its cover.
  Fix what is wrong, tick the good ones and press **Write and move the N ticked**: their tags are written and they move into the collection (`bdnex undo` takes it back).
  **Sort**, at the end of the line that counts the files, puts the **newest first** instead of going by folder, and says when each one came in.
- **Left in the inbox**: what was not imported, and why: *rejected* files with the reason, files *already in the library* (**compare** shows both side by side, with their covers,
  format, size, pages and sharpness; one click trashes the inbox copy, and the arrows go to the next), and *failed* ones. **Clear the N imported originals…** empties a `copy` source
  of what is already in the library.
- **Activity**: every run as a bar (imported, not matched, already in the library, rejected, failed), with its duration; open one to filter its files by what became of them,
  failures grouped by reason, and **show what this run put in the library** in the list above. A search box finds a file by name in the whole import log.

#### The holding folder: `import.unsorted`

`import.unsorted` (default `_unsorted`) is a folder of the collection. The watch puts what it imported there, under the source's name and its sub-folders: a `move` source moves
the file, a `copy` source copies it (the original stays and the copy remembers it, so the source is not read again). A matched file keeps its album; one nothing could be matched
to is recorded with **no album**. Writing and moving a file places it like `bdnex move` does. `watch.stage: false` brings back the old behaviour (a matched file is placed at once, as the source's mode says; only
the unmatched ones are held). Empty `import.unsorted` to leave everything in the inbox. Files you skip yourself in an interactive import stay where they are. By hand: `bdnex import --park FILE...` (`-n` previews).

#### Clearing a copy source: `import --clear-sources`

A `copy` source is read-only: bdnex never writes, moves or deletes there, with this one exception, which you ask for (`bdnex import --clear-sources`, or **Clear the N imported
originals…** on the Imports page). An original goes **to the trash** (restorable, `bdnex trash restore`; the Trash page puts it back in its source) only when it is
unchanged since its copy was made (the size and date the copy recorded) and its copy is in the library and on disk. New, skipped, changed and still-being-copied files are never
touched, and the folders it leaves empty go. `-n` lists what would go.
It needs a configured source and the album list (`bdnex init`).

### Files still being copied: `--settled`

`bdnex import --settled 60` leaves out the files written to in the last 60 seconds (it looks at the modification time and at the change time, which
a copy cannot set back): a copy that is not over would be read truncated. They are named in the report and taken by the next run, nothing is
logged for them. The default, 0, takes every file. The folder watch uses `watch.settle` (60 seconds), so a file you are copying into a source folder
waits until it stands still.

### Asking again about skipped files: `--skipped`

A file you (or the matching) skipped is remembered, and a normal `bdnex import` leaves it alone ("skipped earlier") until
`bdnex init` brings new albums. To look at just those files again, whatever the albums list says:

```bash
bdnex ls --unmatched          # what was skipped (or failed)
bdnex import --skipped        # ask about those files again; `--skipped-earlier` is the same
```

Only the files skipped at an earlier import (and still on disk) are matched, so a library of thousands is not gone
through again. The report of a normal import ends with the number of skipped files and this command.

### Importing files that are already in the library: `--select`

`bdnex import <folder>` works on the files of a folder. To work on files the library already knows, select them with
the [query language](queries.md) of `bdnex ls --files`:

```bash
bdnex import --select tagged:false                    # match + fetch everything recorded with --as-is
bdnex import --select tagged:false --select 'embedded:nains'   # terms are ANDed
bdnex import --fetch --force --select author:uderzo   # read the pages of an author's albums again
bdnex import --match --force --select 'series:/^(antares|centaure)$/'   # ask again about these albums
bdnex import -n --select format:pdf                   # a preview of what would be done
```

`--select` can be repeated and combined with paths; the steps and options (`--match`, `--fetch`, `--force`,
`--auto`, `--move`...) are the same as for a folder. A bare `bdnex import` looks at your library folder only, so files
recorded from elsewhere need `--select` (or their folder).

## The report

A long import is shown in steps, each under its own heading: *Step 1/2  Matching N file(s) to albums*, then *Step 2/2  Reading N
album page(s)* (with a progress bar), then *Result* and, when files are placed, *Files*. Progress lines are coloured on a
terminal (counter in cyan, file names in bold, matches in green, problems in red); `NO_COLOR=1` turns it off.

bdnex prints what it is doing on stderr (the match and its score, then a progress bar for the
pages). Each file ends with a line describing what was recorded:

```text
complete  100.0  /comics/La Bibliomule De Cordoue (Wilfrid Lupano) [2021].cbz
             -> La bibliomule de Cordoue (oneshot) · Lupano, Wilfrid; Chemineau, Léonard · Dargaud 2021 · 251 pages · Satire · complete
```

| Outcome | Meaning |
|---|---|
| `complete` | matched, and the album page was read |
| `matched` | matched, but the page was not read (not asked for, or not available) |
| `already` | done before; only listed with `-v`, always counted in the summary |
| `skipped` | no match, or skipped by you (now or earlier) |
| `duplicate` | an identical file, or another file of the same album, was handled by `duplicates.action`. An *identical* one stays that only while the file it was the same as is still there, has the same size and neither file was written to since: otherwise it is looked at again at the next import (and the Imports page lists it as new, not as a duplicate) |
| `failed` | the archive could not be read |

Each run ends with a summary such as `96 file(s): 83 matched, 4 skipped, 9 duplicate`. `bdnex ls --long`
shows everything that was recorded. An argument that is not an existing file or folder is
reported as you typed it.

## Every option, every key

The table of options, the keys of every question and what `-v`, `-vv` and `-vvv` tell you are in the [import reference](../reference/import.md).

## Re-reading what was stored: `bdnex import --reparse`

```{how} cli web
```


Every album page bdnex fetches is stored in the library exactly as received, so the library is the
permanent copy of what the source said. If bdnex later learns to read more of a page (or you want to
re-check a record), no page needs to be fetched again:

```bash
bdnex import --reparse -n            # preview: what would change, album by album
bdnex import --reparse               # update every album from its stored page
bdnex import --reparse --select series:nains  # only some albums (same terms as `bdnex ls`)
```

- It works **offline by construction**: the source is built with a fetcher that cannot reach the network
  (whatever `fetch.fetcher` says), and without the politeness delays.
- It never erases. Values the page gives override the library's; values it does not give stay, and so
  does a credit you typed at a prompt for a role the page does not list.
- Albums that are only matched (their page was never fetched) have no stored page: they are reported, and
  `bdnex import --fetch` is how to complete them.
- It changes the library, not your files: run `bdnex write` afterwards to put new details into them.
- `bdnex import --reparse --summaries` only fills in the series summaries and statuses (finished, ongoing...) that an older bdnex did not find in the site's pages.
  `bdnex serve` does it by itself, once, when it starts with changes allowed: a task in the menu and on the Tasks page, which the other tasks wait for.
- A series name you gave by hand lies over the site's: reading the pages again updates the series' address and summary, and your name stays. When the albums you put under one
  name come from several series of the site, it takes those of the one that has this name; when none has, it has no summary (no one text is right for all of them).
- The name of a series the library already has from the site puts the album in that series. It stays apart when it is another series of the same name: its page names another one and they have no author in common.
- Parsing the pages is the slow part, so it is done in several processes (`--workers N`, default one fewer than the cores), one series to a task,
  and the library is written afterwards. A whole library of 16,000 albums takes a few minutes.

## A language model as a second opinion (optional)

The word match cannot tell `Bob Morane - T71 - L'oeil de l'Iguanodon` from `coria 1tt bob morane` when the words of the series are what it counts. A small language
model (a multilingual MiniLM, 118 million parameters, int8: a 112 MB `model.onnx` on the CPU, under 40 ms for a file, measured while the machine was busy) reads the whole name and says how much it
looks like each candidate. bdnex uses it only to **take points off** the candidates it finds less like the name than the closest one (`match.text_model_penalty`,
100 points per whole point of similarity), and measures the doubt of a close second *before* that.

Measured on 1,416 files whose album you confirmed by hand, **from series the model had never seen**: the first choice was right 79.4% of the time, with the model 82.6%
(77 files gained, 33 lost); applied unasked at 90 or more: 785 files with 23 wrong, with the model 777 with 21 wrong. Adding its similarity to the score instead looked
better (81%) but applied 1,164 files with 216 wrong, which is why it is not done.

It needs the `text-model` extra (onnxruntime and tokenizers), which `bdnex[all]` and `install.sh` include. To use a model of your own: `match.text_model: /path/to/folder`. The folder is made from your own
checked files with `tools/text_model.py` (pairs, train, export: three commands, 15 minutes of CPU). Without the option, the folder or the packages, nothing changes.

**Automatically (the default).** `match.text_model: auto` uses the folder `text-model` beside the library (in the image: the `/data` volume, so it is kept), and downloads it there once
from `match.text_model_url` (https, a `.tar.gz` holding `model.onnx` and `tokenizer.json`) when it is missing, if the file has the checksum in `match.text_model_sha256`
(a file with another checksum is thrown away). A failed download is not tried again for an hour, and never stops a command. The Docker image has the packages (`text-model` extra), and the three options are set by default (while the model is tested): a file of yours that does not mention them gets them. `match.text_model: ""` turns the model off. It is only downloaded when `onnxruntime` and `tokenizers` are installed. The model is not part of the image, so a new image version does not download it again.

**Memory.** The model costs about 500 MB in every worker process (the tokenizer about 350 MB, the session 140 MB), and each worker loads its own. With `import.workers: 0` the number of workers therefore also fits the memory limit of the container (about 770 MB each, 1.5 GB kept for the rest): 2 on a 3 GB container, 1 on 2 GB. A number you set is used as it is. In `bdnex serve` the model is let go as soon as no task is running or waiting, and read again (under a second) by the next one that needs it, so it does not stay in the server's memory between imports. To save memory during imports too, set `match.text_model: ""`.


## A learned ranker (on, needs the language model)

The word score and the language model rank the candidates by rules. The **ranker** (`match.ranker`, `bdnex/importer/ranker.py`) looks at the same candidates once more
and asks, for each, how likely it is the album: a small weighted sum of 32 numbers (the word score, whether the volume agrees, how much of the file name the address
covers, how much longer it is, the model's similarity, whether it is an *intégrale*...), fitted on 4,400 files whose album you had confirmed. It can **put another
candidate first**; it never raises a score and never clears a doubt, and it does nothing without the language model.

Measured on 2,188 confirmed files **of series its weights had never seen**: the first choice was right 93.0% of the time (92.7% without the ranker); the same 1,407 files
were applied unasked, with the same 8 wrong. It was not a big gain: the word score and the model already find most albums.

`match.ranker_confidence` makes it ask as well: a first choice it gives less than that chance (0 to 1), or with a second choice close behind, is asked about instead of applied
unasked. It is off (0) because it costs more than it saves: at 0.9, 136 more of those 1,407 files were asked about to avoid 2 wrong ones.

The weights are `bdnex/conf/ranker.json`. To fit them on your own confirmed files, see `tools/rank_weights.py`.
