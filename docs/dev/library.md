# Library database

The library is a single SQLite file (`library:` in the configuration). It is an
**index**: it can be rebuilt by rescanning the files, which carry their own
`ComicInfo.xml`.


## Tables

| Table | Purpose |
|---|---|
| `files` | one row per comic file (`original_name`, schema v28: the file name as bdnex first saw it, kept through every move and rename; for files registered before v28 it is worked out once from the import log, the move journal and the copy and holding-folder records, NULL where they do not say; `changed_at`, `written_at`, `komga_at`: schema v23, below): path (relative to `collection_path` when under it, `@alias/…` under an import source, absolute otherwise; the `Library` API always takes and returns absolute paths), md5, size, format, page count, `corrupted`, `has_metadata`, `review` (why the match waits for `bdnex review`; empty: nothing to review), `embedded` (the simple fields of the file's own ComicInfo.xml, JSON), link to an album, `spare` (an extra version of its album), `cover_hash` (64-bit hash of the first page), `cover_score` (similarity with the album cover); `dpi` (schema v18: how sharp the file is, `bdnex/quality.py`: a PDF's real dpi, a CBZ / CBR's estimate from `quality.page_height_in`; NULL = not measured, `bdnex check --quality` fills it); `edition` (schema v21: which edition of its album the file is, the site's number of the edition; NULL = not chosen, the album's own facts, which are the original's; cleared when the file is linked to another album; `bdnex/library/editions.py`) |
| `albums` | `changed_at` (schema v23, below); `kind` is `series` or `oneshot`; a series album has a `series_id`, a one-shot has none (enforced by a `CHECK`); `cover_file` (the saved cover, a path below `cover.dir`; `cover_url` is where it came from); `subseries` (schema v14: a hand-set subfolder inside the series, `bdnex edit`, for an album the site does not list; `$subseries` in path templates); `collection`, `cycle` (schema v15: a hand-set override, `bdnex edit`, of the site's own "Collection"/"Cycle" in `extra.edition_fields`; wins over a `paths.collections` rule and the site's value in path templates); `category` (schema v16: a hand-set kind of publication, BD / Manga / Comics, `$category` in path templates); `parent_id` + `relation` (schema v16: this album is a `version` of, or a `child` of, album `parent_id`; a `version` is placed in the spare versions folder; `ON DELETE SET NULL`, so a child never takes its parent down) |
| `series` | name, summary, address, source id, and `extra` (JSON): the albums the series page lists (`albums`), everything else it carries (`meta`, `microdata`, `jsonld`, `fields`) and a few normalised values (`genres`, `status`, `origin`, `language`, `rating`, `image`). A series you named by hand for some albums (`assign_series`) is a row with `source = manual`; each of its albums keeps the address of the site's series in `extra.site_series`, and the row takes its address and summary from there when they all agree, or from the one that has the same name (`_site_of_own_series`). An album whose series of your own is one the library already has is put in that one instead (`join_same_series`; `edits.assigned_source` keeps it there) |
| `people`, `album_credits` | authors with a role (`Writer`, `Penciller`, `Colorist`, `Inker`, `Letterer`, `CoverArtist`). `people.bedetheque_id` (schema v29): the author's id on the site (the number in `auteur-416-BD-…html`), read from the credits of an album page (`parser.author_ids`, kept in the album's `extra.auteur_ids`; `Library.note_author_ids` writes it). NULL for a person no page named (a name from a file's tags or a hand edit). Only a person with no id takes one; it is not unique (the site renamed some authors, and two spellings of one person can both be here). The v29 upgrade fills it from the album pages already stored, with no request |
| *change tracking* (schema v23) | `albums.changed_at`: when what the tags and Komga say about the album last changed, kept by triggers (the ComicInfo fields, credits, genres, a person's or publisher's name, its series' name and summary; **not** moved by a fetch that brings the same values: `add_album` replaces credits and genres only when they differ); `files.changed_at`: the same for the file's own album link and edition; `files.written_at` (`write` / `move` / an import: `Organizer._note_written`) and `files.komga_at` (a full `komga push`, `komga_cmd._remember`): when the tags / the book were last made what the library says. A file *needs writing* (or *Komga to update*) when `max(album, file changed_at) > written_at` (`komga_at`) or it was never done since a change; NULL = nothing changed since v23, nothing owed. UTC to the millisecond. These columns are not part of the undo journal (`journal.DERIVED`): an undo is itself a change |
| `series.complete` | schema v26: you said the series is complete (`bdnex series NAME --complete`, the Series page). `series_overview` then returns `missing = []` whatever the site's list holds, so the Series page, `bdnex series --missing` and `bdnex missing` all agree; `add_series` never names the column, so a series page read again keeps it. Part of the undo journal |
| `source_cache` kind `bdgest_top` | the Top 5 pages of bdgest.com (`bdnex/importer/bdgest.py`), by address, compressed like the album pages (`COMPRESSED_KINDS`): read again offline by `parse_month` / `parse_year` whenever the reader improves. No schema change |
| *wishlist* (schema v25) | an album you want and have no file for is an album record carrying the mark `wanted` in `album_attrs` (its value is the day it was added; `bdnex/wishlist.py`, `attr:wanted` finds them; a marked album is never swept as unused). Two triggers, `wanted_got_a_file` (insert into `files`) and `wanted_got_an_album` (a file's `album_id` set), delete the mark when a file is linked to the album, whatever code did it. No new table. Part of the undo journal |
| `person_splits` | schema v24: a name that stands for several people (`alias`, compared without regard to case, and one row per `person_id`). Splitting one person who was really two (`Moebius, Giraud`) into `Moebius` and `Giraud, Jean` leaves the old name here, with each of them; `Library._people_ids(name)` looks it up (after the people and `person_aliases`), so an import, a reparse or an edit that brings the old name credits all of them. `Library.looks_joined(name)` is the form's check that a typed `A, B` that is nobody's, with `A` and `B` both people, is probably two. Part of the undo journal |
| `person_aliases` | schema v22: a name that now stands for another person (`alias`, compared without regard to case, and `person_id`). Merging two spellings, or renaming one, leaves the old name here; `_get_or_create("people", name)` looks it up before making a person, so an import or a reparse that finds the old spelling credits the person you chose. Part of the undo journal |
| `genres`, `album_genres` | many-to-many |
| `publishers` | |
| `source_cache` | every page and sitemap fetched, **stored as received**, by source: a re-import never hits the website, and `bdnex import --reparse` can rebuild the albums from it offline. One more row, of kind `index`, is not a page but the parsed album list (every album's address, name and volume), kept so that starting a command does not parse 55 sitemaps again; it carries a signature of the stored sitemaps and is rebuilt when they change |
| `import_log` | outcome and score of each import, used for resume and for remembered skips; `note` says why (the reason a file was skipped or rejected as damaged, which kind of duplicate): a `corrupted` file is not read again until it changes. `path` stays the one the file had when it was imported (what an import remembers of its folders); `file_id` (schema v30, NULL once the file is gone) says which file the line is about wherever it has moved since: `browse.SCORE_SQL` reads the file's score by it, and a line about another album than the one the file has does not count (you chose that one). The v30 upgrade links the lines already there: by the path the file still has, else by the records of where it was (moves, copies, holding folder), else by its first name when a single file has it |
| `trash` | files that were replaced: where they were, the album, checksum, size, why, and where they are now; `import_id` (schema v30): the file's newest line in `import_log`, given back to it when it is restored |
| `undo_log` | schema v20: the library's own edits (a form for many files, a link, a decision...) as the rows each one changed, for undo and redo (`bdnex/library/journal.py`): `label`, `at`, `ops` (zlib-compressed JSON: for each changed row, the columns before and after, or the row when it was inserted or deleted), `state` (`done` can be undone, `undone` can be redone). The last 50 are kept; a new edit ends the redo line. Never a comic file |
| `operations` | what a `write` / `move` run did, per run (`batch`): old and new path (stored like `files.path`), when, and whether `bdnex undo` took it back; schema v19: `kind` (`move`, `write`, `convert`), `before` / `after` (the ComicInfo.xml a `write` replaced and wrote), `trash_id` (the trash entry of a converted file's original) |
| `roots` | the import sources the library knows: `alias` and the folder's `path`. A file under one is stored in `files.path` as `@alias/path below it`, so moving the folder is one UPDATE (`bdnex relocate`) |
| `origins` | for a file that was copied into the collection: the source path it came from (stored like `files.path`), its size and date then. A later import of the source skips it |
| `file_attrs`, `album_attrs` | your own marks (`bdnex mark`): a name and a text value per file or album, deleted with their owner. No migration is needed to add a kind of mark |
| `staged_files` | files imported without being moved into the library folder, with the path they came from |
| `series_index` | the letter index of a source (`bdnex init`, schema v12): every series by its site number (`series_id`, the number of its page and of `series.source_id`), its name as listed (the article put in front: `Les Nains`), the same folded for searching (without the disambiguation `(Marvel - 2008)`), its address, the country flag and the letter page. It lists names only; a series page is read on demand |
| `bdtheque_pages` | the series pages of bdtheque.com (a second site, read for the albums you give by address), by canonical address, zlib-compressed (schema v13), apart from `source_cache` |
| `meta` | small values: that paths are stored relative, when the album list last grew, `wishlist_origins_settled` (the day the origin of the wishes made before it was noted was written, once, as the `origin` mark), `series_summaries_filled` (the day the series summaries an older bdnex could not read were filled in from the stored pages, once: `Library.repair_series_summaries`) |

### Indexes

SQLite indexes are B-trees, like PostgreSQL's default, and can be partial (`WHERE ...`). Schema v17 adds the ones the Library's filters
and folder views need, so that a facet or a folder is a lookup and not a scan of every file: `albums(category)`, `albums(collection)` (only the
rows that have one), `albums(kind)`, `albums(publisher_id)`, `albums(relation)`, `album_genres(genre_id, album_id)`, and one-value partial
indexes on `files` for spare versions, flagged files and damaged files. The files of a folder are found by a range on the unique index of
`files.path` (`folder/` up to `folder0`). Where a move would put each file is not stored: it is worked out in memory (about 0.1 ms a file)
and kept up to date from the albums that change.

The schema version is stored in `PRAGMA user_version`; migrations live in
`bdnex/library/schema.py` and are append-only. Schema v11 changes data, not tables: the `album` and `series` pages of `source_cache` are
stored zlib-compressed (about a tenth of their size; `Library.cache_get` reads compressed and plain pages alike), and the upgrade from v10 compresses
the pages stored before, once, after keeping a copy as `<library>.bak-v10`.

## What is kept

- The **raw pages** (`source_cache`): the complete record of what a source said, whether or not bdnex
  understands all of it yet.
- The **parsed albums**: columns for what is queried (`ls`), `album_credits` for every role the page
  names (including `Translator` and `Other`, which ComicInfo has no element for, and Bédéthèque's own `Préface`,
  `Storyboard`, `Décors`, `Design` and `Adapté de`; its `Encrage` is read as `Inker`, and a library that stored it
  as `Encrage` reads it back as `Inker` on `bdnex import --reparse`), and `extra`
  (JSON) for everything else: the whole edition table (`format`, `Poids`, `Achevé impr.`,
  `Estimation`...), the edition note, the vote count, the image links.
- Albums do not depend on files: removing or replacing a file never removes an album.

## Python API

Each method that writes saves at once. Calls that belong together go in `with library.change():`, which saves them all at the end, or none of them when something fails. Keep it short: no reading of a comic, no file moved, no network inside it. Only `bdnex/library/` writes to the database.

```python
from bdnex.library import Library, AlbumInfo, SeriesInfo

with Library("~/.local/share/bdnex/bdnex.sqlite") as lib:
    album_id = lib.add_album(AlbumInfo(source="bedetheque", source_id="245127",
                                       title="Redwin de la Forge",
                                       series=SeriesInfo("bedetheque", "47467", "Nains"),
                                       volume=1, credits={"Writer": ["Jarry, Nicolas"]}))
    lib.add_file("/comics/nains-1.cbz", album_id)
    lib.refresh_file("/comics/nains-1.cbz")   # after tags were written: new md5
```

```{eval-rst}
.. autoclass:: bdnex.library.Library
   :members:
```
