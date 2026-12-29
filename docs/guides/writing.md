# Writing tags and organising files

The library database holds the metadata. Two commands push it into your files:

| Command | Effect |
|---|---|
| `bdnex write [query]` | write `ComicInfo.xml` where the files are; CBR and PDF files become a CBZ next to the original |
| `bdnex move [query]` | the same, then rename into the library tree (`collection_path` + `paths` in the config) |
| `bdnex move --as-is [query]` | only rename into the library tree: the files are moved byte for byte, no tags written, no CBR or PDF converted, nothing rebuilt |
| `bdnex convert [query]` | convert the PDFs (`--from cbr` also CBRs) of the library to CBZ, next to the original, whatever `write.pdf` says |
| `bdnex repair [query]` | rebuild damaged archives as clean CBZ files, nothing else |
| `bdnex move --copy [query]` | as `move`, but the source stays untouched; the **copy** is what the database tracks |

`query` selects files with the same terms as [`bdnex ls --files`](queries.md); only files already
matched to an album are processed (`bdnex import` first). Options: `-n/--pretend` shows what would
happen and changes nothing, `--force` never asks (the original of a converted file stays), `--delete-originals` with it sends that original to the trash. The web page's Write and Move use both unless you tick "Ask me about each file".

## Disk space: the originals are kept until you empty the trash

Converting a CBR or a PDF writes a new CBZ and keeps the original (in the trash by default), so until the trash is emptied the disk holds **both**: a
big conversion needs about as much free room as the files it converts. The preview says so before anything is done. After the list of files, `-n` prints
a **Disk space** block: how much room the run needs on each disk it writes to (the new files, the originals that stay behind, the room one file needs
while it is rebuilt, and `write.min_free_space` that must stay free), next to what is free. When it does not fit it says how short it is, how much the
trash already holds on that disk (`bdnex trash --empty` gives it back), and what `--erase-originals` would change. The web page lists a disk that is short
as a problem above the preview's output. The numbers are an estimate from the sizes (a new CBZ is taken to be as big as the file it comes from; a PDF
whose pages must be drawn can come out bigger); a run that starts anyway fails file by file where the room is missing, and never leaves a half file.

`--erase-originals` (the tick *Delete each original as soon as its new file has been checked* on the web page) deletes the original of a converted file, and
the copy kept of a damaged file repaired in place, **one file at a time, as soon as the new file has been written and checked again from the disk**, instead
of sending it to the trash. The disk then never holds both for more than one file. It asks nothing (whatever `write.delete_original` says) and there is no
taking it back: `bdnex undo` cannot restore a file that was deleted. A file whose new archive fails its check is left as it was. A `--copy` never deletes its source.

## What `move` does to a file

`move` is not only a rename. For each file it does the parts that file needs, and no more:

| The file is | `write` | `move` | `move --as-is` |
|---|---|---|---|
| a CBZ whose tags are already right | nothing (it is up to date) | **moved as it is**: the archive is not read or rebuilt | moved as it is |
| a CBZ whose tags differ from the library | rewritten with the new `ComicInfo.xml` | rewritten, then moved | moved as it is (tags stay as they are) |
| a CBR or PDF | converted to a CBZ next to the original (the original goes to the trash) | converted, then moved | moved as it is: a CBR stays a CBR |

A rebuilt archive is read whole, written again, checked against the original and only then put in place, which is what takes the time (a
CBR is also unpacked first). A preview (`-n`, or **Preview** on the page) says per file which it would do: `keep ComicInfo.xml; move to … (as it
is: the archive is not rebuilt)` or `convert cbr -> cbz; write ComicInfo.xml; move to …`. To change the folders of many files without touching
their content, use `move --as-is` (on the page: **Only move the files**); the tags can be written later.

## What you see while it runs

Each file goes through the same steps, and a long run shows them:

1. its archive is **read** (a PDF page by page);
2. a **new CBZ is written** next to it: the pages byte for byte, plus `ComicInfo.xml`;
3. the new file is **checked** against the original pages, and made sure to be on the disk;
4. it is **put in place** (renamed into the collection, for `move`);
5. the original is **removed** (when it moved or was converted, and `write.delete_original` allows it), and the
   **library is updated**.

Nothing replaces the original until step 3 has passed. On a terminal a bar shows the file and the step it is at
(`Nains - T02.cbz · checking the new archive against the original pages`); as soon as a file is done its result appears
above the bar: what happened, where it went, the steps, how long it took. Without a terminal each result is just printed.
`-v` also logs every step of every file (and `bdnex undo` takes a `move` back).

### Several files at once

`write`, `move` and `repair` work on several files at the same time (`write.workers`, or `--workers N` for one run; `0` is the
cores less one, at most 4, and `1` is one by one). A file is held whole in memory while it is rebuilt (a RAR is unpacked beside it), so with `0` the number is lowered when the free memory would not hold that many files of the size of the biggest one; a number you set is used as it is. The workers run at a lower priority than your other programs, so a long conversion slows them down rather than freezing the machine. The bar then lists the files being worked on
(`file a.cbz · file b.cbz · file c.cbz  (3 at once)`) and the results still come in order. Files that need no answer from you
are written in worker processes; a file that needs a decision (a ComicInfo.xml that disagrees with the library, a name
that is taken, a missing value, a size that changed) is handed back and done in the main process, in its turn, with the
usual question, so a question never comes from a file that is half written. Files that would land on the same name are
never written at the same time. A preview is not parallel (it is instant). Every file is held in memory while it is worked
on, so with big PDFs use fewer workers.

## Previewing: `-n`

```{how} cli web
```

`bdnex write -n`, `move -n` and `repair -n` change nothing: no file is written, converted, moved or deleted, the
library is opened read-only, no question is asked, and the report ends with `Preview only`. Each file gets its
line:

```text
● would do  some file.cbz
    from  inbox/some file.cbz
    to    Series/Nains/Nains - T01 - Redwin.cbz
    • write ComicInfo.xml
```

A preview is quick because it does not read the pictures: it only looks at the CBZ's `ComicInfo.xml` and the
library. For a PDF it cannot say how many pages would be drawn; the real run reports that.

Paths are shown below the library folder; `from` ({red}`red`) and `to` ({green}`green`) only highlight the part that differs.
A file that already sits where it belongs says `stays where it is`, and `bdnex write -n` always does, because
`write` never renames (a CBR or PDF would become a `.cbz` beside it). Files that need nothing come out as
`unchanged`. Colour is off in a pipe or with `NO_COLOR`.

`bdnex import` can do it in one go: `-W/--write`, `--move` or `--copy`, or set `import.mode`
(`in_place`, `copy`, `move`) in the configuration.

## Taking a run back: `bdnex undo`

```{how} cli web
```

Every `bdnex write` / `move` / `convert` run (and `import --move`) remembers what it changed, under a name made of its date and
time: the files it renamed or moved, the tags it wrote into a CBZ (with the ones the file had before), and the CBR or PDF it
converted (the original waits in the [trash](versions.md#the-trash)).

```bash
bdnex undo            # the runs, newest first: "12 moved, 12 tagged"
bdnex undo last -n    # preview: what would be put back
bdnex undo last       # take it back, in the library too (or `bdnex undo 20261114-093012`)
```

Files go back to the exact path they came from, and the folders the move had made are removed again. A tagged CBZ gets the
ComicInfo.xml it had before (none, if it had none). A converted original comes out of the trash and the CBZ made from it is removed.
A change is left alone, and reported, when the file was changed since: its old place taken by another file, the file gone or moved
again, tags edited again, the original no longer in the trash.

What `undo` cannot take back: tags written into a PDF, a converted original that was deleted for good (`write.delete_original: yes`
with `write.use_trash: false`) or emptied from the trash, and copies (`--copy` leaves the originals where they are). Runs made before this was added (schema v19) can only be taken back for the files they moved.

## Folders left behind

After `move` (or `import --move`) the folder a file left is removed when only system leftovers (`.DS_Store`,
`Thumbs.db`, `desktop.ini`, `._*` files) remain in it, and so are the parents that this empties. Inside the
library folder that goes up to, never including, the library root. For a file taken from outside the library
(an inbox) only its own folder is removed, so a download folder is never climbed out of. A folder that still holds
anything else is left alone.

## What is written

`ComicInfo.xml` at the root of the CBZ, validated against the ComicInfo schema: title, series,
volume (as both `Number`, which readers sort on, and `Volume`), writer, penciller, colorist, inker,
letterer, cover artist, publisher, genre, year/month/day, summary, language, web page, community
rating, the **format**, the real page count, and in `Notes` the ISBN and the edition note of the source
(e.g. *Noté "Première édition". Format 210 x 283 mm. Avec une carte…*). A one-shot uses its title as `Series`.

After every write the file's checksum is recomputed and stored in the database.

## Safety

- The new archive is built in a temporary file next to its destination and **verified** (same pages,
  byte for byte, ComicInfo present) before it replaces or sits next to anything.
- If verification fails, the original is left untouched and no temporary file remains.
- The checks are: the zip's own checksums, every page present with the same bytes as in the original (a
  hash of each), `ComicInfo.xml` as intended. The new file is flushed to disk before it takes its place.
- **Before an original CBR or PDF is deleted**, the new CBZ is read again from disk and checked a second time;
  if that fails the new file is removed, the original is kept and the file is reported as `failed`.
- **Size check.** The new archive must also have about the size of the original: more than
  `write.size_tolerance` percent apart (default 20, and never for a difference under 1 MiB) means something
  unexpected happened, for instance a PDF whose pages had to be rendered to PNG. `write.size_change` then
  decides: `ask` (default; shows both sizes and lets you refuse or accept), `accept` or `refuse`. Refusing
  leaves the original untouched. Without a terminal to ask on, `ask` refuses; `--force` accepts.
  `write.size_tolerance: 0` turns the check off. A converted file's report line gives both sizes.
- One failing file never stops the batch.

## Damaged archives

```{how} cli web
```

`bdnex import` opens every archive. A file that cannot be opened at all is reported as `failed`. A
file that opens but has a page failing its checksum is still **matched and recorded**, marked
*corrupted*: `bdnex ls --files corrupted:true` lists them.

`bdnex write` and `bdnex move` try to repair such a file first, and `bdnex repair [query]` does only
that. The repair recovers a page whose stored checksum is wrong while its data is complete (the right
size, and a picture that decodes), then rebuilds the archive with correct checksums. It changes no
page and keeps the file's `ComicInfo.xml`, and the new archive is verified before it replaces the
old one: every page of the damaged archive must be in it, with the same bytes, or nothing is replaced. A CBZ
repaired in place **keeps the damaged original in the trash** first (`write.use_trash`, the default;
`bdnex trash` lists it and `--restore ID` puts it back beside the repaired file); a CBR becomes a CBZ and its
original follows `write.delete_original`. With `use_trash: false` the damaged original is not kept.

If a page cannot be recovered (its data is truncated or is not an image), nothing is changed and
bdnex asks what to do: **leave** the file as it is, or **move it anyway**, as it is and without
tags (`move` and `--copy` only). `write.corrupted: ask | leave | move` decides in advance; `--force`
and `--pretend` never ask (`--force` leaves it, `--pretend` says you would be asked).

On the web page, the card of a damaged file in the Library has a **Try to repair…** button: its window is the repair task for that one file, **Preview** first (it reads the pages and says whether every one can be recovered, and names the pages whose checksum was wrong; nothing is changed), then **Run for real**. A file with a page that can not be read is left as it is and marked to be downloaded again.

**What the repair says about a page it keeps.** A page whose checksum was wrong but whose data is complete is kept as it came, and the preview and the result say what is known about it. *Only its stored checksum is damaged* (it differs from the page's by a bit or two: the checksum field is damaged, the page is intact) and *N extra bytes after the end of the picture; without them the checksum matches* (the picture is intact) are shown facts. *The picture decoder reports…* and *nothing explains it, look at this page* mean you should look at it: a decoder does not notice most flipped bits (9 out of 10 in a test), so a page is never called fine unless it was shown to be.

**A repair never drops a page.** It works only when every page the archive lists can be recovered. The pages are
read from the archive's own list (a ZIP keeps each page's size and CRC-32 in a directory at its end, a RAR in the
header of each page; neither keeps an MD5), so a page is *good* when its data matches that CRC, *repairable* when
only the CRC is off but the data is complete and decodes, and *lost* otherwise. A page missing from the list itself
(a zip cut short loses its directory) cannot be seen at all, so such a file is never called complete. Whatever
repair cannot make whole is marked **download again**: the filter of that name in the Library (group *Other*),
`bdnex ls --files attr:download_again` (the mark's value says why). The mark goes when a repair rebuilds the file.
A page someone took out of an archive on purpose (an advert) is not a damage: nothing is looked for in the names.

## Stopping a run

Every question of `bdnex write`, `move` and `repair` ends with **[A]bort the run** (press `A`). What was
already done stays done, the file being asked about and the ones after it are not touched, and the report
ends with `Aborted at <file>`. Run the same command again to continue: finished files come out as `unchanged`.
Ctrl-C works too.

## Conflicts

If the file already has a `ComicInfo.xml` that differs from the database, bdnex shows the
differences and asks which wins (`write.conflict: ask`). The differences are shown like a `git diff`:

```text
  ~ Writer
      - W. Lupano               (red: in the file)
      + Wilfrid Lupano          (green: in the database)
  + CommunityRating  4.20       (only in the database)
```

**People are written first name first.** The library keeps the site's `Last, First` (`Rochette, Jean-Marc`), but in a `ComicInfo.xml` a comma
separates people (the ComicInfo documentation says "values are comma separated", and Komga splits `Writer`, `Penciller`, `Inker`, `Colorist`,
`Letterer`, `CoverArtist`, `Editor` and `Translator` on `,`), so `Rochette, Jean-Marc` was read as two people. bdnex now writes
`Jean-Marc Rochette`, and several people as `Pierre Christin, Enki Bilal`. A name with no comma (`Hergé`) is written as it is. A file written
the old way is not a conflict: it is rewritten with the new spelling, without a question, the next time `write` or `move` handles it.

The database wins where it has a value. A field it has no value for is **never erased**: if the
file says `Format: One Shot` and the library has no format, the file keeps it, and it is not listed
as a difference. When nothing is left to decide, nothing is asked and the file is not rewritten.

Only the words that changed are bold, newlines are folded, and a long value such as a summary is cut
around its first difference with its length before and after. Colours appear on a terminal only;
`NO_COLOR=1` turns them off and `FORCE_COLOR=1` forces them. Set it to `database` or `file` to decide
once, or use `--force` (the database wins where it has a value).

The question offers five answers: **Database**, **Database wins for the rest of the queue** (`W`: this file and every
later conflict of the run, with no more questions; the next run asks again), **File**, **Field by field** and
**Skip this file**. To never be asked, set `write.conflict: database`.
*Field by field* goes through the differences one at a time: take the database's value, the file's, or type
your own (a summary, a list of writers separated by commas, a year...).

**What you choose is kept in the library.** Whatever won over the database's value is stored as a hand edit
of the album (the same as `bdnex edit`), so the library says what the file now says, and a later
`bdnex import --fetch --force` or `bdnex import --reparse` keeps it. The page fetched from the source is not touched: it
stays stored as it was, and the edits are laid over it. `Series` is never changed this way (it would rename
the series of every album; use `bdnex edit` for that), nor are the page count, rating, notes and web address,
which the library does not take from a file. Nothing is stored in a preview (`--pretend`).

## Formats

- `.cbz` is the only format bdnex writes. `write.format_preferred` says what to do with the others:
  - `cbz` (default): CBR and PDF files are converted to CBZ, each one only if its own switch allows it
    (`write.cbr`: `convert` or `skip`; `write.pdf`: `convert`, `tag` or `skip`), so you can convert CBRs and keep PDFs, or the reverse.
  - `none`: nothing is ever converted. A CBR or a PDF cannot be tagged as it is, so `write`, `move` and `repair`
    leave it alone and say so; CBZ files are tagged and moved as usual.
  A CBR target (`cbr`) is not offered: writing RAR needs the proprietary `rar` program.
- `.cbr` cannot be written (RAR is proprietary): it is converted to CBZ (`write.cbr: convert`), or
  left alone (`skip`).
- `.pdf`: pages are taken **one by one**. A page that is a single picture (or one picture plus tiny ones such as a
  logo, under 2% of the page) is extracted untouched: no re-encoding, no quality loss, about the PDF's own size.
  If that picture is in a format comic readers do not open (JPEG 2000, JBIG2...), it is decoded and saved as PNG
  with the same pixels: still lossless, but bigger than the compressed original.
  Only the pages that are something else (text, several large pictures, transparency, a picture format viewers
  do not open) are **drawn**: bdnex makes a new picture of the page, at `write.pdf_dpi` at most and never sharper than the
  page's colour picture (a scan's 1-bit line art or thin strips can be much sharper, and only make the file bigger). This is **not lossless**: a drawn page is a new picture, not a copy of the PDF's. A scanner's
  layered PDF (a JPEG background with a 1-bit text layer) is made only of such pages. Photographic pages are saved as
  JPEG (`write.pdf_jpeg_quality`, 90 by default; raise it for a closer copy at a bigger size) and the others as PNG.
  To keep the PDF itself, see `write.pdf: tag` and `skip` below.
  `write.pdf_mode: extract` refuses a PDF with such pages and names them, `render` draws every page.
  `bdnex write --pretend` tells you beforehand: `all 120 pages extracted untouched`, or
  `3 of 120 page(s) had to be drawn (page 4, 57, 58)`. A PDF that comes out many times bigger than it went in
  was drawn in PNG: check that line, and the size check below catches it.
- **Keeping a PDF a PDF: `write.pdf`.** `convert` (the default) makes a CBZ. `tag` keeps the PDF and writes the tags
  **into it**: the title, writer, summary and keywords in its Info dictionary (what viewers show), an XMP packet
  (Dublin Core, plus the series and its number as Calibre keeps them), and the same `ComicInfo.xml` as a CBZ,
  attached to the PDF so that bdnex can read it back (a second `write` says `unchanged`; a conflict is asked
  like for a CBZ). The pages are not touched: the file is saved incrementally, the tagged copy must begin with the
  original's exact bytes and is checked before it replaces the original, and `move` puts it in the tree as a `.pdf`
  with your path templates. The XMP packet it replaces, if any, is lost. An encrypted PDF, or one whose structure is
  damaged, can not be tagged: `move` still moves it, as it is. `skip` leaves the PDF alone entirely: no tags,
  and `move` only renames it. Other readers use what they can: Info and XMP are read by most PDF viewers and by
  Calibre; few comic servers read PDF tags. Komga does not read the `ComicInfo.xml` inside a PDF (only its pages): use
  [`bdnex komga push`](komga.md) to send the metadata to it through its API.
- Conversion is automatic with `bdnex write` and `bdnex move`: set `write.cbr` to `convert` (the default) or `skip`,
  and `write.pdf` to `convert` (the default), `tag` or `skip`. The other direction, CBZ to CBR, is not offered: RAR can not be written.
- **Converting later: `bdnex convert [query]`.** Keep your PDFs as they are at first (`write.pdf: tag` or `skip`),
  and convert them whenever you decide: `bdnex convert -n` previews, `bdnex convert` converts every PDF matched to
  an album, `bdnex convert series:nains` only some of them, `--from cbr` (repeatable: `--from pdf --from cbr`)
  picks the format. The CBZ is written next to the original with the same checks as `write`, and the original
  follows `write.delete_original` (asked, kept or sent to the trash). It does not move files: run `bdnex move`
  afterwards to put them in the tree. Nothing is converted when `write.format_preferred` is `none`. Find what is left
  with `bdnex ls --files format:pdf`.
- `write.delete_original: ask | yes | no` decides what happens to the CBR/PDF after conversion. `yes` deletes it
  without asking, once the new CBZ has passed both checks. With `write.use_trash: true` (the default) "deleted"
  means moved to the trash folder (`trash.dir`, inside your library folder) and recorded in the library with its
  album, checksum and the reason: `bdnex trash` lists it, `--restore ID` puts it back, `--empty` deletes it for
  good. `use_trash: false` deletes the original for good, straight away. A damaged original that `bdnex repair`
  replaced follows the same rule.
- **Free space.** Before a file is written, the disk that holds it must keep `write.min_free_space` MiB free
  after the new archive (estimated at 125% of the original), and so must the disk of the library database, so a
  full disk can neither leave a half-written archive nor starve the database. If not, the file is reported as
  `failed` and nothing is written. If the disk fills up anyway, the partial file is removed and the original is
  untouched (SQLite itself rolls back an interrupted change). `write.min_free_space: 0` turns the check off.

## Path templates

```yaml
paths:
  oneshot: 'OneShot/$language/$title - $authors/$title - $authors%ifdef{edition, [$edition]}'
  series:  'Series/$series/$series - T$volume:02 - $title%ifdef{edition, [$edition]}'
```

- `$field` or `${field}`; `$volume:02` zero-pads a number. A special such as *Hors-série* is used
  as `$volume` when there is no number.
- Fields: the table in [Configuration](configuration.md#the-fields) (`kind series title volume special language year publisher isbn genre authors writer penciller colorist collection cycle subseries category`).
- **Functions**, written `%name{argument,argument}`; arguments can hold `$fields` and other functions:
  `%upper{}` `%lower{}` `%title{}` `%capitalize{}`, `%left{text,n}` and `%right{text,n}` (the first or last `n`
  characters), `%asciify{text}` (no accents), `%first{text,count,skip,sep,join}` (some of the items of a list such as
  `$authors`: `%first{$authors}` is the first author, `%first{$authors,2}` the first two),
  `%if{test,then,else}` (the test is true when it is not empty, `0` or `false`) and `%ifdef{field,then,else}`
  (the field has a value; give its name without `$`). `if` and `ifdef` only work out the branch they take, and testing a
  field never asks for it when it is empty (`paths.missing_field`). Example: `Series/$series/%if{$year,($year) }$title`.
  `$special` is what the site calls the tome when it is no number: `INT` (an intégrale), `HS`, `16B6`; empty otherwise (`bdnex edit` changes it:
  `alternate_number`). To put it in the name: `Series/$series/$series - %if{$special,$special,T$volume:02} - $title`.
  **Hors-série**: on the web page, type `HS 1`, `HS 2`... as each file's volume in **Edit the N ticked…**: no volume, a special that counts up. With the template above they are named `Series - HS 1 - Title`, next to the numbered tomes.
  A function can not contain a `/` (a folder separator), and a typo in a function name is refused when the configuration is read.
- The site names some series with the year of their first album, to tell them from another series of the same name (`Batman: Dark Victory (1999)`): `$series` has it too. `paths.series_year: strip` leaves a trailing `(year)` out of `$series` in paths (two series told apart only by their year then share a folder).
- **`$collection` and `$cycle`**: some editions carry the site's own "Collection" and "Cycle" (its edition table, e.g. *Les mondes d'Aldébaran*,
  cycle `3`); bdnex fills them in from there when present — but not every edition of a series carries both (an intégrale, say, may have a
  `Cycle` and no `Collection` at all: that is the site's own data, not a bug). For a family of albums the site does *not* group this way
  (Tintin, Astérix and their special issues, spread over several series, or none), the first rule of `paths.collections` that matches wins
  instead and names `$collection` itself. A rule is `"FIELD REGEX": NAME` (beets' syntax; the regex is found anywhere in the value, case
  ignored); FIELD is a template field or `path` / `filename`, the file's own location (your folders already group them):

  ```yaml
  paths:
    series: 'Series/%ifdef{collection,$collection}/%ifdef{cycle,Cycle $cycle:02}/$series/$series - T$volume:02 - $title'
    collections:
      'path .*/Astérix/.*': Astérix et Obélix
  ```

  Each `%ifdef{...}` is its own path component (a function can not contain a `/`, so the slash that separates folders always stays
  outside the braces): when `$collection` or `$cycle` is empty (neither a hand-set value, a rule, nor a site value), that whole component
  renders to nothing and its folder level drops out on its own, independently of the other. A bare `$collection` or `$cycle` would be asked
  about instead, like any empty field.

  Either can also be set **by hand** (`e` in `bdnex`, or `bdnex edit --set collection=... --set cycle=...`), for the odd
  edition the site gives neither, or gives the wrong one. A hand-set value always wins: over a `paths.collections` rule for `$collection`
  (which `$cycle` has none of — it is only ever the site's value or a hand-set one), and over the site's own value for both.
- **One folder per series, and per family**: the site's "Collection" is often the publisher's label, printed on some tomes of a series and not on others, so a template with
  `$collection` splits that series over several folders. Two options of `paths` settle it:

  ```yaml
  paths:
    site_collection: ignore   # never the site's own value in the paths (the album keeps it, and so do the tags)
    families: true            # the series of one family share a folder: Aldébaran, Bételgeuse, Antarès... in "Les mondes d'Aldébaran"
  ```

  The families are a list that comes with bdnex, [`bdnex/conf/families.yaml`](https://github.com/lbesnard/bdnex/blob/main/bdnex/conf/families.yaml), and grows with it: propose the ones it lacks. For `$collection`, the first of these
  that has a value is used: yours, set by hand; a `paths.collections` rule; the family; the site's value (unless it is ignored). Both options change where files go: look at `bdnex move -n` first.
- **`$subseries`**: a hand-set subfolder inside the series, for an album the site does not list at all (a documentary, an extra) that
  should still sit next to the series it belongs to, instead of in the main series folder (or being treated as a spare version of
  another album it has nothing to do with). It has no rule: set it on the album by hand, with `e` in `bdnex` or
  `bdnex edit --set subseries=... id:ID`. Typically paired with `%ifdef`: `Series/$series/%ifdef{subseries,$subseries}/$title`.
- **`$edition`**: which edition of its album a file is, when you chose one (`EO`, `a2005`, `b2016`, the letters of the album page); empty when you did not. It belongs to the **file**, not to the album: two files of one album can be two editions. Put it in the name so that they do not meet: `Series/$series/$series - T$volume:02 - $title%ifdef{edition, [$edition]}` gives `Gunnm - T01 - L'ange rouillé.cbz` and `Gunnm - T01 - L'ange rouillé [a2005].cbz`. If two editions of an album would be moved to the same name, `move` stops for those files with an error that says so (it never writes one over the other, nor sends one to the spare versions folder): add `$edition` to the template. See [Editions](checking-matches.md#editions).
- **`$category`**: a hand-set kind of publication (BD, Manga, Comics...), apart from `kind` (series or one-shot): it lets Manga and Comics have
  their own top folders, `$category/$series/$series - T$volume:02 - $title`. Set it by hand (the bulk form of `bdnex`, or
  `bdnex edit --set category=Manga series:naruto`); it is empty until you do, so pair it with `%ifdef` while you are still sorting.
- **An album that is a `version` of another** (a black and white scan, an older edition the site does not list: `bdnex`, key `D`)
  is always placed in the spare versions folder (`duplicates.versions_dir`), with the path of its own album.
- **`paths.rewrite`** (beets' `rewrite`) changes the value of a field *in the paths only* (the library keeps what it has): `'series .*Hors Série.*': Hors Série`.
  The first rule of a field whose regex is found in its value wins; the collection is worked out before the rewrites.
- **`paths.replace`** (beets' `replace`) applies `REGEX: replacement` in order to every folder and file name, before bdnex's own safety rules (which stay):
  `'[\u2010]': '-'`, `'’': "'"`.
- Every value is made safe for file names (`/ \ : * ? " < > |` become `_`, except a colon that opens a subtitle, `Batman: Dark Victory`, which becomes ` - `: `Batman - Dark Victory`), so a value can never
  create a folder. The extension `.cbz` is added for you.
- If a name already exists, bdnex shows both files and asks which to keep: the existing one, the new one (the existing goes to the [trash](versions.md#the-trash)), or both (the new one becomes a spare version in `_versions/`, numbered if there are several). `--force` keeps both.

### Missing values

When a field used by the template is empty, `paths.missing_field` decides:

| Value | Behaviour |
|---|---|
| `ask` | ask for it, and **save the answer to the library** (and into the file) |
| `placeholder` | use `paths.placeholder` (default `Unknown`) |
| `skip` | leave that file alone |

Without a terminal (or with `--force`, or `--pretend`) `ask` falls back to the placeholder.

## Stopping a run from the web page

Every task has a **Cancel** button. For `write`, `move`, `convert` and `repair` it never leaves a file half done: a file bdnex is in the middle of is finished first
(with several workers, the files they have already started), its result is recorded and shown, and the files after it are not begun. So each file is either as it
was or completely done, in the folder and in the library. On a big archive the task can take a few minutes to say *cancelled*. Run it again to do the rest.
