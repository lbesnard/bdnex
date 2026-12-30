# Duplicates, versions and the trash

An album can have several files: the same book as CBZ and CBR, a scan and a digital release, a copy
you downloaded twice. bdnex never decides this silently. It shows the files side by side, suggests one,
and lets you keep one, the other, or both.

## What counts as a duplicate

| Situation | How bdnex notices |
|---|---|
| exact copy | same checksum, whatever the name |
| same book, other container | same album, same page count and the same cover (CBZ, CBR and PDF of one book give nearly the same cover hash) |
| another version or edition | same album (or the same series and volume, `duplicates.keys`) with a different page count or cover |

## The question

```{how} cli web
```

When a second file turns up for an album that already has one, during `bdnex import` or when `bdnex move`
finds the destination name taken, you see both files:

```text
Nains - T01 - Redwin de la Forge.cbr
This album already has a file in the library.
  existing  Series/Nains/Nains - T01 - Redwin de la Forge.cbz
            cbz · 48 pages · 298.0 MB · ~190 dpi (good) · ok
  new       /home/me/Downloads/Nains - T01 - Redwin de la Forge.cbr
            cbr · 48 pages · 312.4 MB · ~185 dpi (good) · ok

  same book: same page count and the same cover
  suggested: keep the existing file (99 points against 98: cbz is preferred to cbr (duplicates.prefer))

? Which one do you keep?
❯ Keep the existing file (the new one is not imported)  <- suggested
  Keep the new file (the existing one goes to the trash)
  Keep both (the new one becomes a spare version)
```

### Which file is suggested

First, some files are **out**, whatever else they have: one that is not on the disk any more, and a damaged one. A PDF is out too, unless it is **at least 20% bigger** than the biggest CBZ or CBR
of the group (the formats before it in `duplicates.prefer`); from there it counts as they do. The others get a **score out of 100**, each thing measured against the best
file of the group:

| What | Points | How |
|---|---|---|
| sharpness | 50 | its dpi against the sharpest one (300 dpi and more all count as 300) |
| size | 25 | its size against the biggest one |
| format | 20 | the order of `duplicates.prefer`. CBZ and CBR hold the same pictures, so they are 1 point apart |
| pages | 5 | all of them for the fullest file, down to none at 10% fewer: a few pages are a cover, blank pages or a scanner's own page |

**When the best file has over 10% fewer pages than another one, the group is left for you**: it may be a book with a hole in it, or the other one may have its double pages cut in two. The card
says so, *Use the suggestion* does not answer for that file, and the AI is not asked. The other way round there is nothing to look at: the file with the best score has more pages too.
It is also left for you when the number of pages of a file is not known (it was recorded and not read yet).

**An enlarged scan** (its name says, or said when it was imported, `UpScale`) has more pixels and shows no more: it never counts as sharper than the other files of its group, and when a scan that
is not enlarged is within 5 points, that one is kept.

So a clearly sharper file wins, and at about the same sharpness the bigger one does, CBZ or CBR. On a tie it keeps what you already have (the main file rather than a spare version). The Duplicates page shows
each file's score with its points, and says when it is a **close call** (under 5 points between the best two). Something that is not known for every file is not counted.

**Use the suggestion** on a card keeps the suggested file and marks the other copies of the same edition for the trash; nothing is done before you press
**Resolve**, and the Trash page restores them. A file you chose another edition for is marked a spare version instead, and so is one under a source that is only copied
from, or every other file when the suggested one is itself damaged. A file linked to another album is left for you to answer, unless it is the very same bytes.

**How sharp** is the resolution in dots per inch (dpi), worked out from a few pages of the file: a PDF says how big its pictures are on the
page, so its number is real; a CBZ or CBR has only pixels, so its number is an estimate (`~`) made as if a page were `quality.page_height_in`
inches high (11.7, an A4 page). The files are put in four tiers: *low* (under 120), *fair* (120 to 180), *good* (180 to 260), *high* (260 and
more), a rough guide to read the number by. Sharpness counts only when **every** file of the group was measured: a file in an old
library that nobody measured yet never loses to one that was, and the reason then says "sharpness not compared". `bdnex check --quality` measures the files already in the library.

- **Keep the existing file**: the new one is not imported and stays where it is.
- **Keep the new file**: the existing one goes to the [trash](#the-trash), never deleted.
- **Keep both**: the new one becomes a *spare version*.

You can decide in advance with `duplicates.action: skip | keep_both | replace` (`ask` is the default).
`--auto=all` and `--pretend` never ask: a duplicate is skipped.

### Let an AI go through them

```{how} cli web
```

**✨ Resolve with AI…**, at the top of the Duplicates page, goes through all the groups of the library at once (**Show prompt**, beside it, shows what bdnex does by itself and what the
AI is told). It uses the AI you set on the [AI page](checking-matches.md): nothing works without a provider and a key, and it stops at `ai.max_cost`.

1. bdnex applies its rules: the files are on one album, their covers are alike (it compares the first pages itself), no other file has over 10% more pages than the best one, and the best score is kept, so a good copy replaces a
   damaged one. **Different covers may be a wrong match: such a group is left for you**, and so is one with a file that is not on the disk, or that must not go to the trash.
2. For the others, the AI looks for what contradicts that in the names and the tags: another volume, title, edition or language, or half of a book. A group where it finds something is
   left for you. Missing tags or a short name contradict nothing. Copies with the very same bytes are not asked about. No picture is sent.
3. You get the list: what is kept, what goes to the trash and why. Untick what you do not want, and confirm. **Nothing moves before that.**

The covers are compared as pictures for every group, which takes a second or two for each: two volumes drawn on one layout can have nearly the same fingerprint. Two editions of a
book, or a much darker scan, may then look different, and come to you.

The answers are kept in `<library>.ai-duplicates.jsonl`: you can close the list and come back, and no group is paid for twice. An answer is dropped when one of its files
changed, and a group the AI left for you is asked about again when an update of bdnex changes what it is told. The page says how many groups are left for you, and why. In a terminal:

```bash
bdnex duplicates --ai -n          # how many groups, and about what it costs; nothing is sent
bdnex duplicates --ai             # ask; no file is changed
bdnex duplicates --ai --apply -n  # the list
bdnex duplicates --ai --apply     # do it
```

## Spare versions

```{how} cli web
```

Each album has one **main** file, in your library tree where the path templates put it. Every other
file for the same album is a **spare version**, kept in a folder called `_versions`
(`duplicates.versions_dir`) inside the album's own folder. A second spare version gets a
number, then a third:

```text
Series/Nains/Nains - T01 - Redwin de la Forge.cbz
Series/Nains/_versions/Nains - T01 - Redwin de la Forge.cbr
Series/Nains/_versions/Nains - T01 - Redwin de la Forge (2).cbz
```

Komga lists every folder as a series: add `_versions` to the directories your Komga library excludes.

With `duplicates.versions_place: top` there is one `_versions` folder for the whole collection instead, with the same sub-folders
inside (`_versions/Series/Nains/Nains - T01 - Redwin de la Forge.cbr`). That was the default before; after changing this, the next
`bdnex move` takes the spare versions to their new place.

A file that is another *edition* of the album (a dossier, a cahier, a black and white scan, sketches) is made a version on
the web page: **Library**, tick the files, **Edit the N ticked…**, and choose the name in **Version of the album**
(it asks before it does it). The names are `duplicates.version_labels`, and the names you chose to remember; "another name" lets you type one: bdnex then offers to keep it for next time, and shows what the title will read. Each file gets an album of its own, titled `Title (Dossier)`,
linked to the first as its *version*, and its file goes to the spare versions folder.

So a reader such as Komga, pointed at your library folder minus `_versions`, sees one book. Spare
versions stay in the library: `bdnex ls --files spare:true` lists them, and `bdnex move` puts a spare
version back into `_versions` and a main file back in the tree. Tags are written to all of them.

## Fixing a bad import

- **A file was linked to the wrong album:** `bdnex import --match --force --move path/to/file` asks again, relinks
  the file and moves it where the new album belongs (the old folder is removed if it is left empty).
- **The duplicate question sent the wrong file to the trash:** `bdnex trash` lists it; `bdnex trash --restore ID` puts
  it back where it was and registers it. Add `--place` to move it to where its album belongs, or `--reimport` to also
  choose its album again (the same as the line above, on the restored file).
- **A whole folder was skipped by mistake:** `bdnex import --force folder` looks at the skipped files again.
- **Metadata is wrong, the match is right:** [`bdnex edit`](maintaining.md), then `bdnex move`.

## The trash

```{how} cli web
```

Whatever is replaced goes to `trash.dir` (`.bdnex-trash` in your library folder), in a dated sub-folder,
and the library keeps a record: where the file was, which album it belonged to, its checksum, size,
format and why it was trashed. Scans of your library folder never look inside hidden folders.

For a file that was converted or repaired, the Trash page (column *Size now*) and `bdnex trash` also show the size of the file made from it, with an
arrow and a percentage: ▲ in red when the conversion took a quarter more room or more (a PDF whose pages had to be drawn can), ▲ in orange for a few percent,
▼ in green when it is smaller, ≈ when it is about the same. It is the quick way to see that a conversion blew up before you empty the trash.

**Search the trash** with the box above the list. It takes the same words as the Library: a word of the file's name, the title, the series or an author, or `series:nains year:2010..2015`,
`path:inbox`, `format:pdf`. The album is the one the file had; a file that never had one is found by its name (`tagged:false` lists those). What the library forgets of a trashed file, as its
colour or its edition, cannot be searched, and the page says so. The box of the header then ticks only what the search found.
As you type, it suggests the series, albums, people and file names that are in the trash.

On the page, click a column header to sort by it (again to turn it round, a third time for the order of trashing); *Size now* sorts by the percentage, so the
conversions that grew the most come last (or first, turned round). Ctrl/Cmd-click a row to tick it and Shift-click to tick everything from the last tick to it.

```{important}
The record keeps the path **inside the collection folder** that was set when the file was trashed, and the Trash page and `bdnex trash`
show it under the collection folder you have **now**. A record made while another collection folder was set (a test copy, say), or
whose trashed file was deleted by hand, therefore shows a path that never existed here. The page and `bdnex trash` check the trash
folder and mark such a record **not in the trash folder** (on the page, only on that row; Restore is off for it); `bdnex check --fix` removes these records. No comic file is touched
by that, and a file you still see in your collection is the one that was never trashed.
```

```bash
bdnex trash                        # list: id, date, size, original path, reason
bdnex trash --restore 3            # put it back (beside the original name if that is taken) and register it
bdnex trash --restore 3 --place    # restore it, then move it where its album belongs (as `bdnex move`)
bdnex trash --restore 3 --reimport # restore it, match it again (you pick the album) and move it into the tree
bdnex trash --empty -n             # preview: how many files, how much space
bdnex trash --empty                # delete them for good, with their records (asks first)
bdnex trash --empty --older-than 30 -y
```

`bdnex reset` empties the library but leaves the trash and its records alone; `bdnex trash --empty`
deletes them. Without a library folder in the configuration, the trash sits next to the database.

## Settings

```yaml
duplicates:
  keys: [series, volume]       # what makes two albums the same edition: series | volume | title
  action: ask                  # ask | skip | keep_both | replace
  prefer: [cbz, cbr, pdf]      # the format suggested first when the files are the same book
  versions_dir: _versions      # spare versions, inside `collection_path`
  versions_place: beside       # beside: `_versions` inside the album's own folder; top: `_versions/<the album's path>`
  version_labels: [Noir et blanc, Autres couleurs, Nouvelle édition, Édition originale, Édition spéciale, Tirage de tête, Version numérique, Dossier, Cahier, Croquis]  # the names offered for "another version of this album"

trash:
  dir: .bdnex-trash            # replaced files, inside `collection_path`
```
