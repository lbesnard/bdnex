# Command reference

Every command with its options, as `bdnex <command> --help` prints them (this page is generated from the program:
see the guides for how to use them). `bdnex --help` lists the commands by task.

## Import and match

### `bdnex init`

Download or refresh the album list that file names are matched against (--mirror: the whole catalogue).

```text
usage: bdnex init [-h] [--from FILE.tar.gz] [--skip-list] [--skip-series]
                  [--series-only] [--mirror] [--limit N] [--no-covers] [--covers-only]
                  [--workers N] [-n] [--yes] [-v] [--log-file PATH]

``bdnex init``: download (or refresh) the album list and the series index the matching
and the searches work from.

options:
  -h, --help          show this help message and exit
  --from FILE.tar.gz  instead of downloading: take the album list, pages and covers
                      from a file made by `bdnex export`. In a library you already use
                      they are merged in; your files, matches and edits are not
                      touched
  --skip-list         do not download the album list again: use the one already here
                      (with --mirror)
  --skip-series       do not read the series index (the 27 letter pages, every series
                      by name)
  --series-only       only read the series index, not the album list
  --mirror            after the list, download every album page, series page and cover
                      the library lacks (long: asks first)
  --limit N           with --mirror: fetch at most N albums this time (0: all that are
                      left)
  --no-covers         with --mirror: the pages only, do not download the covers
  --covers-only       with --mirror: only the covers of the albums the library already
                      holds without one (no page is fetched)
  --workers N         album pages fetched with --mirror at once (0: the cores less
                      one; 1: one by one); default: `fetch.parallel`
  -n, --pretend       show what would be fetched by --mirror: how many albums and
                      covers are missing, and about how much room they take; change
                      nothing
  --yes               with --mirror: do not ask before fetching (for a script)
  -v, --verbose       more detail: -v what is decided and why (every file), -vv how
                      (reads, cache, requests, threads), -vvv everything, libraries
                      and SQL included
  --log-file PATH     also write everything, at the debug level and with the time, to
                      this file (for a long run)

The matching of file names works offline from this list (about 55 files, 70 MB). Run
it once before your first import, and again whenever you want to pick up new albums.
`--mirror` goes further: it also downloads every album page, series page and cover the
list has and the library lacks (a long run: tens of GB; Ctrl-C stops it, the next run
goes on).

Examples:
  bdnex init                                               download the album list that file names are matched against (once; run it again to refresh)
  bdnex init --from bootstrap.tar.gz                       start from a file someone made with `bdnex export`, or merge a newer one into your library
  bdnex init --mirror -n                                   how many albums and covers are missing from the library, and about how much room they take; fetches nothing
  bdnex init --mirror --skip-list --limit 500              fetch the next 500 albums (page, series page and cover), then stop; run it again to go on
  bdnex init --mirror                                      the list, then everything it has and the library lacks (asks first; Ctrl-C stops, the next run goes on)
  bdnex init --mirror --skip-list --covers-only            only the covers of the albums already in the library that have none saved
  bdnex init --mirror --skip-list --no-covers --workers 8  the pages only, 8 at once (more endpoints are faster, not more polite)
```

### `bdnex import`

Match comic files to Bédéthèque albums and record them in the library.

```text
usage: bdnex import [-h] [-m] [-f] [--skipped] [--sources] [-s TERM] [--as-is]
                    [--unattended] [--force] [--auto [=all]] [--no-auto] [--reparse]
                    [--summaries] [-n] [-W] [--move | --copy | --no-move]
                    [--album ADDRESS|NUMBER] [--keep-both] [--database-only] [--park]
                    [--clear-sources] [--settled SECONDS]
                    [--cover-check | --no-cover-check] [--series | --no-series]
                    [--workers N] [-v] [--log-file PATH]
                    [paths ...]

``bdnex import``: match files to Bédéthèque albums and record them in the library.

positional arguments:
  paths                 comic files or folders (default: your library folder,
                        `collection_path` in the configuration; with --fetch alone:
                        everything in the library)

options:
  -h, --help            show this help message and exit
  --skipped, --skipped-earlier
                        only the files you (or the matching) skipped at an earlier
                        import, asked about again; `bdnex ls --unmatched` lists them
  --sources             the folders of `import.sources` in the configuration: what is
                        new in them is copied or moved into the collection, each
                        source in its own mode. Added to the paths, if any
  -s, --select TERM     work on the files already in the library that match this
                        `bdnex ls --files` term (repeatable, all must match):
                        `--select tagged:false`, `--select 'author:uderzo'`. Added to
                        the paths, if any
  --as-is               only record the files: name, path, format, size, pages,
                        checksum and what their own ComicInfo.xml says. No matching,
                        no network, nothing moved or written. `bdnex import`
                        (matching) can be run on them later
  --unattended          ask nothing: apply the confident matches (`--auto`), let the
                        cover decide the unsure ones (match.cover_vote), leave the
                        others skipped for you (`--skipped` asks about them later), no
                        question about duplicates, name clashes or conflicts (the
                        database wins, a clash gets a number, originals are kept).
                        What `bdnex serve` uses to watch folders
  --force               redo the selected steps for files that are already done
                        (rematch, read the pages again)
  --auto [=all]         do not ask about confident matches (score >=
                        match.strong_threshold); --auto=all never asks: only strong
                        matches are applied (match.auto_all: medium applies the medium
                        ones too), the rest is skipped, and the covers of its best
                        candidates decide some of it at the end (match.cover_vote)
  --no-auto             check every file, whatever import.auto says
  --reparse             rebuild albums from the pages already stored in the library,
                        offline (no request, no file read): after bdnex learned to
                        read more of a page. `--select TERM` limits it to some albums
                        (same terms as `bdnex ls`); values already in the library are
                        never erased
  --summaries           with --reparse: only fill in the series summaries and statuses
                        an older bdnex could not read (`bdnex serve` does it by
                        itself, once)
  -n, --pretend         show what would be done; change nothing
  -W, --write           afterwards, write ComicInfo.xml into the imported files (in
                        place)
  --move                afterwards, write tags and move the files into the library
                        tree
  --copy                afterwards, copy the files into the library tree (originals
                        untouched)
  --no-move             leave files from outside your library folder where they are
                        (`import.outside`); `bdnex move staged:true` places them later
  --album ADDRESS|NUMBER
                        use this Bédéthèque album for the one file given (its page
                        address, or its number), or the album of a bdtheque.com series
                        page or a Comic Vine issue (its address), instead of
                        searching: nothing is asked, and a file already imported is
                        redone. `bdnex candidates` finds the numbers
  --keep-both           with --album: link the file even when the album already has
                        another file; this one becomes a spare version (`bdnex
                        duplicates`). Only the library changes, no file is touched
  --database-only       only fill the library: no comic file is moved, copied,
                        written, converted, replaced or deleted, whatever the
                        configuration says (a duplicate is skipped, not replaced)
  --park                put the given files (of an import source) in the holding
                        folder `import.unsorted` and record them with no album:
                        nothing is matched or fetched. A `move` source moves them, a
                        `copy` source copies them
  --clear-sources       move to the trash the originals, in the `copy` sources, that
                        are unchanged since they were copied and whose copy is in the
                        library (`bdnex trash` restores them); -n only lists them.
                        New, skipped and changed files are never touched
  --settled SECONDS     leave the files written to in the last SECONDS for the next
                        run (a copy that is not over would be read truncated); 0, the
                        default, takes every file. The folder watch uses
                        `watch.settle`
  --cover-check, --no-cover-check
                        compare each file's cover with its album's (one request per
                        album; needs `pip install opencv-python-headless`); default:
                        `cover.check`
  --series              assume the files of a folder are the volumes of one series,
                        without asking (default: asked when the names do not make it
                        obvious; `import.series`)
  --no-series           match every file by itself, never as a folder
  --workers N           processes matching file names in the background, and reading
                        the files for --as-is at once (0: the cores less one; 1: one
                        by one); default: `import.workers`
  -v, --verbose         more detail: -v what is decided and why (every file), -vv how
                        (reads, cache, requests, threads), -vvv everything, libraries
                        and SQL included
  --log-file PATH       also write everything, at the debug level and with the time,
                        to this file (for a long run)

steps (default: both):
  -m, --match           find the album of each file, from the album list (offline; run
                        `bdnex init` first)
  -f, --fetch           read the album pages: authors, publisher, summary, genres...
                        (slow, politely)

With neither --match nor --fetch, both steps run. A step that is already done for a
file is skipped (the report says so); --force redoes it.

Examples:
  bdnex import --database-only --auto=all ~/comics                bring a folder in, touching no file and asking nothing
  bdnex import -n ~/comics                                        preview: what would be matched, nothing is recorded
  bdnex import --skipped --auto=all                               ask again about the files skipped earlier (run `bdnex init` first)
  bdnex import --fetch --select partial:true                      read the pages of the albums that are only matched so far
  bdnex import --album 123456 ~/comics/Nains-T01.cbz              use this album (the number at the end of its page address) for one file
  bdnex import --album 123456 --keep-both ~/comics/Nains-T01-bis.cbz
                                                                  the album already has a file: link this one too, as a spare version
  bdnex import --match --force ~/comics/Nains-T01.cbz             choose the album of one file again
  bdnex import --reparse --select series:nains                    rebuild some albums from the pages already stored (offline)
  bdnex import --reparse --summaries                              only fill in the series summaries and statuses an older bdnex could not read
```

### `bdnex candidates`

For files whose match is in doubt: the other albums they could be, with the evidence.

```text
usage: bdnex candidates [-h] [--low] [--all] [--limit N] [--cover] [--json] [-v]
                        [--log-file PATH]
                        [query ...]

``bdnex candidates``: for files whose match is in doubt, the other albums they could
be, with the evidence.

positional arguments:
  query            files to look at, same terms as `bdnex ls --files`

options:
  -h, --help       show this help message and exit
  --low            only the files whose match is in doubt: no album, flagged, looking
                   wrong (see `bdnex check --matches`), or matched with a score under
                   `match.strong_threshold`
  --all            look at every file of the library: needed when you give neither a
                   query nor --low (with --cover that can be tens of thousands of
                   cover requests)
  --limit N        candidates per file (default 5)
  --cover          also compare the file's cover with the cover of each candidate (a
                   cover the import already saved is read from disk; any other is one
                   request, so keep `--limit` small; needs OpenCV). The candidate
                   whose cover is most like the file's is marked
  --json           JSON, for a script or an assistant
  -v, --verbose    more detail: -v what is decided and why (every file), -vv how
                   (reads, cache, requests, threads), -vvv everything, libraries and
                   SQL included
  --log-file PATH  also write everything, at the debug level and with the time, to
                   this file (for a long run)

Nothing is changed. The candidates come from the album list stored in the library, so
without --cover nothing is requested. To redo a file: `bdnex import --match --force
FILE`, or `bdnex review --auto` to settle the doubtful ones by rule.

Examples:
  bdnex candidates --low                                the files whose match is in doubt, with the other albums each could be
  bdnex candidates --all --limit 3                      every file of the library (a query or --low is needed otherwise)
  bdnex candidates series:nains --limit 3               the 3 best albums for each file of one series (any file, in doubt or not)
  bdnex candidates --low --cover --limit 3 series:saga  also compare covers (one request per cover not saved yet)
  bdnex candidates --low --json                         the same as JSON, for a script or an assistant
```

### `bdnex review`

Go through the doubtful matches: one by one with both covers, or settled by rule with --auto.

```text
usage: bdnex review [-h] [--list] [--json] [--auto] [--ai] [--dry-run] [--apply]
                    [--only COLOUR] [--export FILE] [--again] [--candidates N]
                    [--no-cover] [-y] [-n] [-v] [--log-file PATH]
                    [query ...]

``bdnex review``: the flagged matches, one file at a time in the terminal, both covers
side by side.

positional arguments:
  query            only these files, same terms as `bdnex ls --files` (e.g.
                   series:nains)

options:
  -h, --help       show this help message and exit
  --list           only list the flagged files and why; ask nothing
  --json           with --list: the flagged files as JSON, with the evidence; with
                   --auto: the verdicts as JSON (nothing is changed), for a script or
                   an agent
  --auto           settle by rule, asking nothing, every flagged file and every match
                   applied under `match.strong_threshold`: the ones confirmed by
                   something other than the name lose their flag; the ones something
                   contradicts are switched to another album whose cover is clearly
                   the file's (see --candidates), else unlinked (`bdnex import
                   --skipped --auto=all` decides them again); the ones nothing
                   confirms or contradicts are left as they are
  --ai             ask the language model of the `ai` section of the configuration
                   (Claude or OpenAI) about the files you have not confirmed: it finds
                   or corrects their album by looking at the covers, within what that
                   section allows. What it links is cyan, for you to confirm; only
                   names of files and albums are sent to the provider, no picture
                   unless ai.read_picture is on; -n says how many files and about what
                   it costs
  --dry-run        with --ai: ask the AI for real (it costs as much) and say what it
                   would do with each file, but change no match; its answers are kept,
                   so the real run after it does what was shown and pays for nothing
                   twice
  --apply          with --ai: do what the last dry runs said, and nothing else: the AI
                   is not asked, nothing is paid
  --only COLOUR    with --ai: only the files with no album (none), the doubtful (red),
                   the medium (orange) or the auto matched ones (cyan); give it
                   several times for several
  --export FILE    with --ai: write in FILE (a new one) what the AI decided on each
                   file and what you made of it since (confirmed, another album,
                   unlinked), to improve its search; it holds names of files and of
                   albums, no path, no picture and no key; nothing is asked or paid
  --again          with --ai: also the files it was already asked about
  --candidates N   for each contradicted file, compare the covers of its N best other
                   candidates (the saved cover when there is one, else one request
                   each; needs OpenCV) and propose the album whose cover is clearly
                   the file's; 0: do not (default 5)
  --no-cover       do not compare covers at all (neither the album's, not yet
                   compared, nor the candidates')
  -y, --yes        with --auto: do not ask for confirmation before unlinking or
                   switching
  -n, --pretend    show what would be settled (with --auto) or asked about (with
                   --ai); change nothing
  -v, --verbose    more detail: -v what is decided and why (every file), -vv how
                   (reads, cache, requests, threads), -vvv everything, libraries and
                   SQL included
  --log-file PATH  also write everything, at the debug level and with the time, to
                   this file (for a long run)

A match is flagged when its cover is not like its album's cover (similarity below
`cover.match_percentage`) or the album's page contradicts the file (year, volume, the
file's own tags, its folder: see `bdnex check --matches`), and nobody was there to
look at it. Each flagged file is shown with both covers side by side (the file's on
the left, the album's on the right) and you keep the match, unlink the file, ask for
another album, or leave it for later. `bdnex candidates` lists the other albums a file
could be.

Examples:
  bdnex review                              the flagged matches one file at a time, both covers side by side
  bdnex review series:nains                 one at a time, only the files of one series
  bdnex review --list series:nains          only list the flagged files of one series
  bdnex review --list                       only list the flagged files and why; ask nothing
  bdnex review --auto -n                    preview the rule: how many are confirmed, switched, unlinked; changes nothing
  bdnex review --ai -n                      how many files the AI of the `ai` section would look at, and about what it costs; nothing is sent
  bdnex review --ai --dry-run series:nains  ask it about one series and see what it would link, file by file; no match is changed
  bdnex review --ai --apply                 do what the dry run said; the AI is not asked again, nothing is paid
  bdnex review --ai --only none             only the files that have no album
  bdnex review --ai                         let it look at them: what it links is cyan, for you to confirm
  bdnex review --ai --export ai.json        what it decided on each file and what you made of it since, in one file, to improve its search
  bdnex review --auto                       settle the doubtful matches by rule (asks once before changing anything)
```

## Look at the library

### `bdnex ls`

List and search the library.

```text
usage: bdnex ls [-h] [--fields] [--files] [--format FORMAT] [--limit N] [-c] [-l]
                [--json] [--sitemap] [--for PATH] [--unmatched] [--missing]
                [query ...]

List albums (or files) of the library. Terms are ANDed; a lone `,` means or; `year-`
or `title+` sorts.

positional arguments:
  query            terms such as series:nains author:uderzo year:2010..2015
                   ^genre:humour

options:
  -h, --help       show this help message and exit
  --fields         list the fields a query can use, with their kind and what they mean
                   (nothing else)
  --files          list files instead of albums
  --format FORMAT  output template, e.g. '$series T$vol $title' ($summary and, with
                   --files, $filename work too)
  --limit N        at most N results (after sorting: `year-` puts the newest first)
  -c, --count      print only the number of results
  -l, --long       show everything known about each result (with --json: the complete
                   records)
  --json           print results as JSON
  --sitemap        search the whole album list (the sitemap: every album of the site,
                   not only yours) instead of the library; the words are the album's
                   name (case and accents do not matter, a typo is forgiven); --limit
                   defaults to 20
  --for PATH       with --sitemap: the albums this file could be, searched by its
                   name, its folder names and its volume, the right volume first
                   (repeat for several files)
  --unmatched      list files that have no album (skipped, failed or not linked);
                   terms filter the path
  --missing        list registered files that are no longer on disk (moved or deleted
                   outside bdnex)

fields: any, attr, author, category, collection, color, colorist, colour, complete,
corrupted, cover, coverartist, cycle, dpi, edition, embedded, fileid, filename,
filepages, files, format, genre, id, inker, isbn, kind, language, letterer, md5,
metadata, pages, partial, path, penciller, publisher, rating, relation, review,
series, size, source, spare, staged, subseries, summary, tagged, title, url, volume,
weighted, writer, year

Examples:
  bdnex ls series:nains                                           the albums of a series
  bdnex ls --sitemap batman dark victory                          search the whole album list, not only your library (typos forgiven; 20 results)
  bdnex ls --sitemap --for '/comics/Yoko Tsuno/Yoko Tsuno - Integrale T02.cbr' --json
                                                                  the albums a file could be: its name, its folders and its volume, the right volume first
  bdnex ls author:uderzo year:2010..2015 ^genre:humour            terms are ANDed; `^` negates; `a..b` is a range
  bdnex ls complete:true -c                                       only count them
  bdnex ls --unmatched                                            files that have no album
  bdnex ls --missing                                              files the library knows that are no longer on disk
  bdnex ls series:nains --format '$series T$vol $title'           choose what is printed
```

### `bdnex series`

What you have of each series, and what is missing.

```text
usage: bdnex series [-h] [--missing] [-l] [--json] [--complete] [--not-complete]
                    [name ...]

``bdnex series``: what you have of each series, and what is missing.

positional arguments:
  name            words of the series name (case and accents ignored)

options:
  -h, --help      show this help message and exit
  --missing       only the series that lack albums
  -l, --long      list the missing albums, with their address
  --json          print the result as JSON
  --complete      say that the ONE series the words name is complete: nothing is
                  missing from it, whatever the site lists
  --not-complete  take that back

The albums a series has come from its page, read when one of its albums is fetched
(`bdnex import --fetch`). Until then only what you own is known.

Examples:
  bdnex series                     what you have of each series
  bdnex series --missing           only the series that lack albums
  bdnex series nains --missing -l  the missing albums of one series, with their address
  bdnex series nains --complete    say a series is complete (no integrale wanted...): nothing is missing from it any more
```

### `bdnex missing`

The albums of your series you do not have yet, as a shopping list (--new: what appeared lately).

```text
usage: bdnex missing [-h] [--as {text,list,markdown,csv,json}] [--new [DAYS]]
                     [--specials]
                     [name ...]

``bdnex missing``: the albums of your series that you do not have yet, as a list to
take to the shop.

positional arguments:
  name                  words of the series name (case and accents ignored); none:
                        every series

options:
  -h, --help            show this help message and exit
  --as {text,list,markdown,csv,json}
                        the shape of the list: `text` (grouped, with the addresses),
                        `list` (one line each, to paste or print), `markdown` (a
                        checklist), `csv`, `json`
  --new [DAYS]          only the albums that appeared in the last DAYS days (default
                        60): what a series got since you last looked
  --specials            also the albums that have no volume number (hors-séries,
                        specials)

The albums of a series come from its page, read when one of its albums is fetched
(`bdnex import --fetch`); a series whose page was never read is only counted at the
end. `--new` needs that page to be read again later: a new album is noticed when its
series page is fetched again (`bdnex import --fetch --force`).

Examples:
  bdnex missing                         the missing volumes of every series, with their address
  bdnex missing --as list > wanted.txt  one line each, to print or paste
  bdnex missing nains --as markdown     a checklist of one series
  bdnex missing --new                   what appeared in your series in the last 60 days
```

### `bdnex stats`

How much the library holds: albums read or only matched, files, formats, sizes.

```text
usage: bdnex stats [-h] [--json]
                   [--by {publisher,decade,year,author,genre,series,language,rating}]
                   [--top N] [--all]
                   [query ...]

How much the library holds: albums (read or only matched), files, formats, sizes.

positional arguments:
  query                 only these albums and files, same terms as `bdnex ls`

options:
  -h, --help            show this help message and exit
  --json                the numbers as JSON
  --by {publisher,decade,year,author,genre,series,language,rating}
                        count the albums you own by publisher, decade, year, author,
                        genre, series, language or rating, with a bar for each: the
                        biggest groups first (a timeline in its own order)
  --top N               with --by: how many groups to show (default 15)
  --all                 with --by: count the albums the library lists too, not only
                        the ones with a file

Without a query the whole library; with one (the terms of `bdnex ls`) only the albums
and files it matches. Read-only, no file is touched.

Examples:
  bdnex stats                 how much the library holds
  bdnex stats series:nains    the same for a query
  bdnex stats --by publisher  the albums you own by publisher, a bar each
  bdnex stats --by decade     a timeline of your albums
```

### `bdnex duplicates`

The same book in several files.

```text
usage: bdnex duplicates [-h] [--covers] [--workers N] [--editions] [--ai] [--apply]
                        [--again] [-n]

``bdnex duplicates``: the same book in several files.

options:
  -h, --help     show this help message and exit
  --covers       also compare the first pages of every file (reads each file once;
                 slow on a big library)
  --workers N    files read with --covers at once (0: the cores less one; 1: one by
                 one); default: `import.workers`
  --editions     also list files you chose different editions for (the original and a
                 reprint of one album): they are two books, so they are left out by
                 default
  --ai           ask the language model of the `ai` section of the configuration
                 (Claude or OpenAI) which groups are copies of one book, so that the
                 best file can be kept and the others trashed. Only for files of one
                 album with the same cover, which bdnex compares itself; when the
                 names or the tags disagree, the group is left for you. It changes no
                 file: the answers are kept, for you to look at. Only names, tags and
                 sizes are sent to the provider
  --apply        with --ai: do what the kept answers say (the best file stays, its
                 copies go to the trash); the AI is not asked, nothing is paid
  --again        with --ai: also the groups it was already asked about
  -n, --pretend  show what would be asked about and what it costs (with --ai), or go
                 to the trash (with --ai --apply); change nothing

Groups files with the same content, several files for one album (not marked as spare
versions), and files whose first page looks alike. It only reports: `bdnex import`
asks what to do about a duplicate when it meets one, and `bdnex trash` holds what was
replaced. The web page (`bdnex serve`, Duplicates) is where you decide them.

Examples:
  bdnex duplicates                  the same book in several files, found by name and size
  bdnex duplicates --covers         also compare the first pages (reads every file: slow on a big library)
  bdnex duplicates --editions       also the files you chose different editions for (the original and a reprint: two books, left out by default)
  bdnex duplicates --ai -n          how many groups the AI of the `ai` section would be asked about, and about what it costs; nothing is sent
  bdnex duplicates --ai             ask it which groups are copies of one book; it changes no file
  bdnex duplicates --ai --apply -n  what it said: the file to keep of each group, and those for the trash
  bdnex duplicates --ai --apply     do it: the best file stays, its copies go to the trash
```

### `bdnex author`

What you have and what you lack of one author: the series of their bibliography, read from their page on the site.

```text
usage: bdnex author [-h] [--id N] [--read] [--refresh] [--series N] [--all] [--json]
                    [name ...]

``bdnex author``: what you have and what you lack of one author (their page on the
site lists their series).

positional arguments:
  name        words of the name (case and accents do not matter), as `Lepage` or
              `emmanuel lepage`

options:
  -h, --help  show this help message and exit
  --id N      the person's number in this library (the People page and `--json` show
              it), when a name fits several
  --read      fetch the author's page if it was not read yet
  --refresh   fetch the author's page again, even if it was read (implies --read)
  --series N  with --read: read the page of this series of the author's bibliography
              (its number on the site) instead, to see its volumes
  --all       also list the series you have nothing of, the other languages and the
              documents (by default: the main French series)
  --json      print everything as JSON

The author's page on the site lists their series; for each one you have something of,
what is missing comes from the series' own page (the same numbers as `bdnex series`).
`--read` fetches the author's page once and keeps it in the library (slow: it reaches
the site through your page fetcher); without it only a page already read is used. The
library must know the author's id on the site: it comes from the credits of an album
page, so a name that only came from a file's tags has none.

Examples:
  bdnex author lepage                     what you have of Emmanuel Lepage, and (once his page was read) every series of his bibliography: complete, missing volumes, or not yours
  bdnex author 'Lepage, Emmanuel' --read  read his page on the site first (slow: it reaches the site; kept in the library, so it is read once)
  bdnex author --id 1234 --refresh        a person by his number in this library (the People page shows it), and ask the site again
  bdnex author lepage --all --json        everything, other languages and documents included, as JSON
```

### `bdnex wish`

The albums you want and do not have yet: add them, and their details are read; a file linked to one clears it.

```text
usage: bdnex wish [-h] [--no-covers] [--origin {all,franco-belge,manga,comics}]
                  [--only {readers,editorial}] [--add] [--refresh] [--limit N]
                  [{ls,add,rm,fetch,covers,top}] [ALBUM ...]

``bdnex wish``: the albums you want and do not have yet.

positional arguments:
  {ls,add,rm,fetch,covers,top}
                        ls: the wanted albums (the default); add ALBUM...: wish for
                        albums; rm ALBUM...: take a wish back; fetch: read their pages
                        and download their covers; covers: only the covers; top
                        PERIOD: the albums of a bdgest.com Top 5 (--add wishes for
                        them)
  ALBUM                 for add: an album's page address or its number on the site;
                        for rm: its number in this library (`ls` shows it); for top: a
                        month (09/2026), a year (2026) or the address of a bdgest.com
                        Top 5 page

options:
  -h, --help            show this help message and exit
  --no-covers           fetch: read the pages only (the covers are the `covers`
                        action)
  --origin {all,franco-belge,manga,comics}
                        top: the readers' list of this origin (the year page is asked
                        for it too)
  --only {readers,editorial}
                        top: only the readers' favourites, or only the albums the
                        editors reviewed (a month)
  --add                 top: wish for the albums that are neither in the library nor
                        wished yet (without it, only list them)
  --refresh             top: ask the site again, even if the library keeps the page
  --limit N             top: the first N albums of each list

A wanted album is a record with no file, marked `wanted` (`bdnex ls attr:wanted` lists
them too). When a file is linked to it, by an import or by hand, the wish is granted
and the mark goes by itself. `add` makes the record from the album list, offline;
`fetch` then reads each album's page and downloads its cover (slow: the pages come
through your page fetcher); `covers` only downloads the covers of the pages already
read (a plain request: on the web page it is a task of its own, beside the one that
reads the pages).

Examples:
  bdnex wish add 245127                                want an album: its page address or its number on the site (the record comes from the album list, offline)
  bdnex wish                                           the wanted albums, with their number
  bdnex wish fetch                                     read their pages and download their covers (slow: it reaches the site)
  bdnex wish top 09/2026                               the readers' favourites of a month on bdgest.com, and the albums the editors reviewed (the page is kept in the library)
  bdnex wish top 2026 --origin manga --limit 20 --add  the 20 best Manga of the year, wished for
  bdnex wish rm 1234                                   not wanted any more
```

## Change the library

### `bdnex edit`

Change the metadata of albums or series by hand (kept across re-imports).

```text
usage: bdnex edit [-h] [--set KEY=VALUE] [-y] [-n] query [query ...]

``bdnex edit``: change the metadata of albums or series by hand.

positional arguments:
  query            which albums, as in `bdnex ls` (e.g. series:nains)

options:
  -h, --help       show this help message and exit
  --set KEY=VALUE  change a field of every matching album without opening the editor;
                   repeatable. Lists are separated by ';': --set genres='Humour;
                   Fantasy' --set credits.Writer='A; B'
  -y, --yes        do not ask for confirmation
  -n, --pretend    show what would change; change nothing

Afterwards, `bdnex write <same query>` puts the new values into the files.

Examples:
  bdnex edit series:nains                            change the albums in your editor
  bdnex edit series:nains --set publisher=Soleil -n  preview a change to a field, without the editor
```

### `bdnex mark`

Put your own marks on files or albums (checked=keep), to find them again with attr:.

```text
usage: bdnex mark [-h] [--set NAME[=VALUE]] [--remove NAME] [--albums] [-y] [-n]
                  query [query ...]

``bdnex mark``: put your own marks on files or albums (``checked=keep``,
``read=yes``), and take them off.

positional arguments:
  query               which files, as in `bdnex ls --files` (e.g. series:nains)

options:
  -h, --help          show this help message and exit
  --set NAME[=VALUE]  put this mark (lower case letters, digits and _); repeatable
  --remove NAME       take this mark off; repeatable
  --albums            mark the albums the query matches, not the files
  -y, --yes           do not ask for confirmation
  -n, --pretend       show what would change; change nothing

A mark is a name and a text value that bdnex keeps with a file (or an album, with
--albums) and never changes by itself. Find them again with `attr:NAME` or
`attr:NAME=VALUE` in any query, e.g. `bdnex ls --files attr:checked=keep`, or `bdnex
candidates --low ^attr:checked` for the files nobody looked at. They are not written
into the files.

Examples:
  bdnex mark series:nains --set checked=keep  put your own mark on the files of a query
  bdnex mark series:nains --remove checked    take it off
  bdnex ls --files attr:checked               find them again
```

### `bdnex reset`

Empty the library (albums, files, edits), keep the downloaded sitemaps and pages.

```text
usage: bdnex reset [-h] [-n] [-y] [--no-backup]

``bdnex reset``: empty the library, keep what was downloaded.

options:
  -h, --help     show this help message and exit
  -n, --pretend  show what would be deleted; change nothing
  -y, --yes      do not ask for confirmation
  --no-backup    do not copy the database to <library>.before-reset-<date> first

Deletes the files, albums, series, credits, genres and publishers recorded in the
library, with your `bdnex edit` changes, the import history, the trash records, the
undo journal and the import source folders. Kept: the sitemaps and every album /
series page and cover already fetched, so the next import needs no network for them.
Your comic files are not touched, and neither is the trash folder (only its records
are forgotten).

Examples:
  bdnex reset -n  preview: what would be deleted (the albums, files and edits; sitemaps and pages are kept)
  bdnex reset     empty the library, after copying it to `<library>.before-reset-<date>`
```

### `bdnex backup`

Make a copy of the library file now (`bdnex serve` makes them by itself), or list them (--list).

```text
usage: bdnex backup [-h] [--list] [--restore NAME] [--force]

``bdnex backup``: a copy of the library file, kept in ``backups/`` beside it (gzipped,
checked before it is kept), and the way back to one.

options:
  -h, --help      show this help message and exit
  --list          list the copies and say when the next one is due; make none
  --restore NAME  put the library back as this copy has it (a name from --list). The
                  library as it is now is copied first, so it can be taken back
  --force         with --restore: do not ask first

`bdnex serve` makes a copy by itself every `backup.every_hours` when the library
changed, and a command makes the first one when there is none; this makes one now
(also when nothing changed). `--restore` goes back to one (stop imports and other
commands first). The settings are `backup.*`.

Examples:
  bdnex backup                                            make a copy of the library file now (gzipped, in backups/ beside it)
  bdnex backup --list                                     the copies kept, and when the next one is due
  bdnex backup --restore bdnex-20261207-013005.sqlite.gz  put the library back as that copy has it (it asks first)
```

### `bdnex export`

A .tar.gz to give to someone else: the downloaded album pages and covers, nothing about your collection.

```text
usage: bdnex export [-h] [--no-covers] [-n] FILE.tar.gz

``bdnex export``: a .tar.gz to give to someone else, with the albums' information
bdnex downloaded and nothing about your collection.

positional arguments:
  FILE.tar.gz    the file to make (a file that exists is not written over)

options:
  -h, --help     show this help message and exit
  --no-covers    leave the covers out: a smaller file, but whoever uses it downloads
                 them as they import
  -n, --pretend  show what would be in it; change nothing

In the file: the album list, the album and series pages and the covers that were
downloaded from Bédéthèque, so that someone else can import their comics without
fetching them. Not in it: your files and their paths, your albums, edits, marks,
wishlist, history, settings, keys, or the pictures of your files' pages. Your library
is only read. The pages you downloaded are mostly those of albums you own, so the file
does hint at what you have.

Examples:
  bdnex export bootstrap.tar.gz              the album list, the downloaded pages and covers, in one file to give to someone
  bdnex export bootstrap.tar.gz --no-covers  the same without the covers: much smaller
  bdnex export bootstrap.tar.gz -n           say how many pages and covers would be in it, and write nothing
```

### `bdnex update`

Read the files again after another tool changed them (the opposite of write).

```text
usage: bdnex update [-h] [--all] [--not-read-for AGE] [-n] [--workers N] [query ...]

``bdnex update``: read the files again, for what was changed outside bdnex.

positional arguments:
  query               only these files, same terms as `bdnex ls --files`

options:
  -h, --help          show this help message and exit
  --all               read every file of the query, not only the ones that changed
  --not-read-for AGE  skip the files read in the last AGE (`30m`, `10h`, `2d`): to go
                      on with a long `--all` that was stopped (every file read is
                      recorded as it is read, so a Ctrl-C loses nothing)
  -n, --pretend       show what would be read again; change nothing
  --workers N         files read at once (0: the cores less one; 1: one by one);
                      default: `import.workers`

The opposite of `bdnex write`: where `write` puts the library's metadata into the
files, `update` records what the files are now (size, checksum, pages, damage, their
own ComicInfo.xml) after you changed them with another tool. By default only the files
whose size or date differs from what was recorded are read; --all reads every file of
the query. The albums are not touched, and no file is changed. A file that is gone is
listed (`bdnex relocate --find` finds moved files).

Examples:
  bdnex update -n                  which files changed since they were read (after another tool changed them)
  bdnex update --all series:nains  read every file of a series again, changed or not
```

### `bdnex check`

Is the library consistent with itself and the disk? (--matches: do the matches look right?).

```text
usage: bdnex check [-h] [--matches] [--fix] [--only GROUP] [--quality] [--inherit]
                   [--editions] [--fetch] [--recheck] [--again] [--workers N]
                   [query ...]

``bdnex check``: is the library consistent with itself and with the disk?

positional arguments:
  query         with --quality, --editions or --matches: only these files, same terms
                as `bdnex ls --files` (e.g. series:nains)

options:
  -h, --help    show this help message and exit
  --matches     also weigh every match against its album's page (the file's own tags,
                volume, year, authors, its folder) and list the ones that look wrong;
                with --fix they are flagged for `bdnex review`
  --fix         apply the fixes listed as [fixable]: remove empty series and dead
                trash records, forget cover records whose file is gone, move covers
                into the per-album layout; with --matches, also flag doubtful matches
                for `bdnex review`
  --only GROUP  look at one group of checks only (repeat it for more): database: the
                database; files: the files on disk; matches: matches; albums: albums
                and series; covers: covers; trash: trash and undo. The web page's
                Health page runs them one at a time too; without it everything is
                checked
  --quality     measure how sharp the files are (dpi: a PDF's own, a CBZ / CBR's
                estimated from its page height, `quality.page_height_in`) and store
                it; new files are measured when they are imported, this fills in the
                ones that are already in the library (only the ones with no number yet
                unless --again); a query limits the files
  --inherit     list the albums that lack a collection, cycle or category the other
                albums of their series have (you set it by hand on those: a new volume
                does not get it by itself), and the series whose albums hold several
                values (nothing is chosen for those: check them by hand); with --fix,
                ask for each series whether to use it
  --editions    for the files whose album has several editions (the original and its
                reprints, each with its own cover, ISBN and page count), the edition
                the file's cover looks like, from the covers on disk; with --fix,
                record the clear ones (a file is never changed otherwise: the cover
                has to stand out from the other editions'); a query limits the files
  --fetch       with --editions: first download the covers of those editions that are
                not on disk (a plain request each; this reaches the site)
  --recheck     with --editions: also look again at the files that already have an
                edition, and change it when another edition's cover is clearly closer;
                an edition you picked yourself is left alone
  --again       with --quality: measure the files that already have a number too
                (after changing `quality.page_height_in`)
  --workers N   files measured at once (0: the cores less one, at most 4; 1: one by
                one); default: `write.workers`

Looks at the database (integrity, links between tables), at the files it points to
(missing, changed), at covers, the trash and leftovers of interrupted writes. Nothing
is changed unless you add --fix, which only settles what is safe: empty series, dead
trash records, covers that are gone, temporary files (and, with --matches, flags the
doubtful matches for `bdnex review`).

Examples:
  bdnex check                                     is the library consistent with itself and the disk?
  bdnex check --only files                        only the files on disk: gone, changed, damaged (the groups: database, files, matches, albums, covers, trash)
  bdnex check --matches                           also weigh every match against its album's page
  bdnex check --matches series:nains              the same, for one series only
  bdnex check --fix                               remove empty series, dead trash records, gone covers
  bdnex check --quality                           measure how sharp (dpi) the files already in the library are; new ones are measured on import
  bdnex check --quality --workers 4 series:nains  the same, four files at a time, for one series
  bdnex check --inherit                           new volumes that lack the collection you set by hand on the rest of their series
  bdnex check --inherit --fix                     ask, series by series, whether to use it
  bdnex check --editions                          files whose album has several editions (the original and reprints): the one each file's cover looks like
  bdnex check --editions --fetch series:gunnm     download the covers of those editions first (it reaches the site), for one series
  bdnex check --editions --fix                    record the editions the cover is sure of
```

## Change the files

### `bdnex write`

Write ComicInfo.xml into files (converts CBR/PDF to CBZ).

```text
usage: bdnex write [-h] [-n] [--workers N] [--force] [--delete-originals]
                   [--erase-originals] [-v] [--log-file PATH]
                   [query ...]

Write ComicInfo.xml into the files where they are. CBR and PDF files are converted to
CBZ next to the original (see write.cbr / write.pdf).

positional arguments:
  query               files to process, same terms as `bdnex ls --files`

options:
  -h, --help          show this help message and exit
  -n, --pretend       show what would be done; change nothing
  --workers N         files written at once (0: the cores less one, at most 4; 1: one
                      by one); default: `write.workers`
  --force             never ask: the database wins, name clashes get a number,
                      originals are kept
  --delete-originals  with --force: the original of a converted file goes to the trash
                      (write.delete_original: yes) instead of staying; for a run
                      nobody watches
  --erase-originals   delete the original of a converted file (and the copy kept of a
                      damaged file repaired in place) as soon as the new file has been
                      written and checked, one file at a time, instead of sending it
                      to the trash: the disk never holds both for more than one file.
                      Nothing is asked, and there is no taking it back (`bdnex undo`
                      cannot restore it)
  -v, --verbose       more detail: -v what is decided and why (every file), -vv how
                      (reads, cache, requests, threads), -vvv everything, libraries
                      and SQL included
  --log-file PATH     also write everything, at the debug level and with the time, to
                      this file (for a long run)

Examples:
  bdnex write -n                 preview: which files would get a ComicInfo.xml
  bdnex write series:nains       write the tags into the files of one series
  bdnex write --erase-originals  delete each converted original as soon as its new file is checked, instead of keeping it in the trash (the disk is never doubled)
```

### `bdnex move`

Write tags and rename files into the library tree (--copy keeps the originals).

```text
usage: bdnex move [-h] [-n] [--workers N] [--force] [--delete-originals]
                  [--erase-originals] [--copy] [--as-is] [-v] [--log-file PATH]
                  [query ...]

Write ComicInfo.xml and rename the files into the library tree (`collection_path`,
`paths` in the config). A CBR or PDF is converted to CBZ on the way; a CBZ whose tags
are already right is only moved, not rebuilt; `--as-is` moves every file without
touching its content.

positional arguments:
  query               files to process, same terms as `bdnex ls --files`

options:
  -h, --help          show this help message and exit
  -n, --pretend       show what would be done; change nothing
  --workers N         files written at once (0: the cores less one, at most 4; 1: one
                      by one); default: `write.workers`
  --force             never ask: the database wins, name clashes get a number,
                      originals are kept
  --delete-originals  with --force: the original of a converted file goes to the trash
                      (write.delete_original: yes) instead of staying; for a run
                      nobody watches
  --erase-originals   delete the original of a converted file (and the copy kept of a
                      damaged file repaired in place) as soon as the new file has been
                      written and checked, one file at a time, instead of sending it
                      to the trash: the disk never holds both for more than one file.
                      Nothing is asked, and there is no taking it back (`bdnex undo`
                      cannot restore it)
  --copy              leave the source files untouched; the copy is what the database
                      tracks
  --as-is             only put the files where the template says, byte for byte: no
                      tags written, no CBR or PDF converted, nothing rebuilt (fast;
                      for a change of folders)
  -v, --verbose       more detail: -v what is decided and why (every file), -vv how
                      (reads, cache, requests, threads), -vvv everything, libraries
                      and SQL included
  --log-file PATH     also write everything, at the debug level and with the time, to
                      this file (for a long run)

Examples:
  bdnex move -n                    preview: where each file would go in the collection
  bdnex move series:nains          write tags and rename the files into the tree
  bdnex move --copy series:nains   copy them in and leave the originals untouched
  bdnex move --as-is series:nains  only put the files where the template says: no tags, no conversion, nothing rebuilt
```

### `bdnex repair`

Rebuild damaged archives (wrong page checksums) as clean CBZ files.

```text
usage: bdnex repair [-h] [-n] [--workers N] [--force] [--delete-originals]
                    [--erase-originals] [-v] [--log-file PATH]
                    [query ...]

Rebuild damaged archives (a page whose checksum is wrong but whose data is intact) as
a clean CBZ. Only files marked corrupted are touched; ComicInfo.xml and pages are kept
as they are.

positional arguments:
  query               files to process, same terms as `bdnex ls --files`

options:
  -h, --help          show this help message and exit
  -n, --pretend       show what would be done; change nothing
  --workers N         files written at once (0: the cores less one, at most 4; 1: one
                      by one); default: `write.workers`
  --force             never ask: the database wins, name clashes get a number,
                      originals are kept
  --delete-originals  with --force: the original of a converted file goes to the trash
                      (write.delete_original: yes) instead of staying; for a run
                      nobody watches
  --erase-originals   delete the original of a converted file (and the copy kept of a
                      damaged file repaired in place) as soon as the new file has been
                      written and checked, one file at a time, instead of sending it
                      to the trash: the disk never holds both for more than one file.
                      Nothing is asked, and there is no taking it back (`bdnex undo`
                      cannot restore it)
  -v, --verbose       more detail: -v what is decided and why (every file), -vv how
                      (reads, cache, requests, threads), -vvv everything, libraries
                      and SQL included
  --log-file PATH     also write everything, at the debug level and with the time, to
                      this file (for a long run)

Examples:
  bdnex repair -n  preview: which archives are damaged
  bdnex repair     rebuild them as clean CBZ files (the damaged one goes to the trash)
```

### `bdnex convert`

Convert the PDF files of the library to CBZ (next to the original).

```text
usage: bdnex convert [-h] [-n] [--workers N] [--force] [--delete-originals]
                     [--erase-originals] [--from FORMAT] [-v] [--log-file PATH]
                     [query ...]

Convert PDF (or CBR) files that are in the library to CBZ, next to the original, with
the ComicInfo.xml. What happens to the original follows write.delete_original. Only
files matched to an album are converted.

positional arguments:
  query               files to process, same terms as `bdnex ls --files`

options:
  -h, --help          show this help message and exit
  -n, --pretend       show what would be done; change nothing
  --workers N         files written at once (0: the cores less one, at most 4; 1: one
                      by one); default: `write.workers`
  --force             never ask: the database wins, name clashes get a number,
                      originals are kept
  --delete-originals  with --force: the original of a converted file goes to the trash
                      (write.delete_original: yes) instead of staying; for a run
                      nobody watches
  --erase-originals   delete the original of a converted file (and the copy kept of a
                      damaged file repaired in place) as soon as the new file has been
                      written and checked, one file at a time, instead of sending it
                      to the trash: the disk never holds both for more than one file.
                      Nothing is asked, and there is no taking it back (`bdnex undo`
                      cannot restore it)
  --from FORMAT       the format to convert: pdf (the default) or cbr; repeat it for
                      both
  -v, --verbose       more detail: -v what is decided and why (every file), -vv how
                      (reads, cache, requests, threads), -vvv everything, libraries
                      and SQL included
  --log-file PATH     also write everything, at the debug level and with the time, to
                      this file (for a long run)

Examples:
  bdnex convert -n          preview: which PDF files would become CBZ
  bdnex convert --from cbr  convert CBR files instead
  bdnex convert -n          the preview ends with the disk room the run needs, next to what is free
```

### `bdnex undo`

Take back a `write` / `move` / `convert` run.

```text
usage: bdnex undo [-h] [-n] [batch]

``bdnex undo``: take back a `write` / `move` run: files go back where they were, tags
back as they were, a converted file comes out of the trash.

positional arguments:
  batch          the run to take back: its name from the list, or `last`

options:
  -h, --help     show this help message and exit
  -n, --pretend  show what would be taken back; change nothing

Every `bdnex write` / `move` run (and `import --move`) remembers what it changed.
`bdnex undo` lists the runs; `bdnex undo last` or `bdnex undo <run>` takes one back:
renamed files go back to where they were (in the library too), the tags a run wrote in
a CBZ are replaced by the ones the file had, and a CBR or PDF it converted comes back
from the trash. What cannot be taken back: tags written into a PDF, copies, a
converted original that was deleted for good (or emptied from the trash), and files
changed or moved again since (they are listed and left alone).

Examples:
  bdnex undo          list the runs of `bdnex move` you can take back
  bdnex undo last -n  preview taking back the last one
```

### `bdnex trash`

List, restore or empty the files that were replaced.

```text
usage: bdnex trash [-h] [--restore ID] [--place | --reimport] [--empty]
                   [--older-than DAYS] [-y] [-n]

``bdnex trash``: look at, restore or empty the files that were replaced.

options:
  -h, --help         show this help message and exit
  --restore ID       put that file back where it came from
  --place            with --restore: then move it to where its album belongs (as
                     `bdnex move` does)
  --reimport         with --restore: then match it again (you choose the album, the
                     old link is replaced) and move it into the library tree, as
                     `bdnex import --match --force --move` does
  --empty            delete the trashed files for good
  --older-than DAYS  with --empty: only what was trashed that long ago
  -y, --yes          do not ask for confirmation
  -n, --pretend      show what would be done; change nothing

When you choose to keep a new file instead of an existing one, the existing file is
moved here (to `trash.dir` in your library folder), never deleted. Emptying the trash
deletes the files and their records for good.

Examples:
  bdnex trash                             list the files that were replaced
  bdnex trash --restore 12                put one back where it came from
  bdnex trash --empty --older-than 30 -n  preview deleting what was trashed more than 30 days ago
```

## Files that moved

### `bdnex relocate`

Your whole comics folder moved: tell the library the new place.

```text
usage: bdnex relocate [-h] [--find] [--workers N] [-n] [OLD NEW | FOLDER ...]

``bdnex relocate``: your comics moved; tell the library (the whole folder: OLD NEW),
or find the moved files (--find).

positional arguments:
  OLD NEW | FOLDER  the folder the files used to be in, then the folder they are in
                    now; with --find: where to look (default: your collection,
                    `collection_path` in the configuration)

options:
  -h, --help        show this help message and exit
  --find            instead: look for the files the library knows but that are no
                    longer where they were (`bdnex ls --missing`) in the folders
                    given, by size and checksum, and link a single copy again, with
                    its album and history. Nothing on disk is touched
  --workers N       files read at once (0: the cores less one; with --find; 1: one by
                    one); default: `import.workers`
  -n, --pretend     show what would change; change nothing

Files under `collection_path` are stored relative to it: after moving the whole
collection, just change `collection_path`. A folder listed in `import.sources` is one
record in the library: `relocate OLD NEW` with its old path updates that record and
its files follow (then change the path in `import.sources` too). For other files
stored with their full path, `relocate` rewrites the stored paths. It touches nothing
on disk. `bdnex ls --missing` lists what is not found. To find individual files that
were moved or renamed, by their content, use `--find` (`bdnex relocate --find
FOLDER...`).

Examples:
  bdnex relocate /old/comics /new/comics  your whole folder moved: tell the library
  bdnex relocate --find -n ~/comics       files were moved by hand: find them again by their content
```

## Other programs

### `bdnex komga`

See what a Komga server holds for your files (show), or send it the library's metadata (push).

```text
usage: bdnex komga [-h] [--only {books,series}] [--fields LIST] [--no-lock]
                   [--with-review] [--keep-locked] [--library NAME] [--deep] [--json]
                   [--missing] [-y] [-n] [-v] [--log-file PATH]
                   {show,push,scan} [query ...]

``bdnex komga``: see what a Komga server holds for your files, and send the library's
metadata to it.

positional arguments:
  {show,push,scan}      show: what Komga holds for each file, next to the library's
                        value (reads only); push: send the library's metadata to
                        Komga; scan: ask Komga to scan its library (a write or move
                        does it for you: komga.scan)
  query                 only the files of these albums, same terms as `bdnex ls`:
                        format:pdf author:uderzo series:nains year:2010..2015

options:
  -h, --help            show this help message and exit
  --only {books,series}
                        push only the books, or only the series (default: both)
  --fields LIST         push only these fields, comma separated (the others are left
                        as Komga has them): title, number, releaseDate, authors,
                        summary, isbn, links, tags, series-title, publisher, language,
                        genres, series-summary, series-status, series-total, series-
                        link
  --no-lock             push: do not lock the fields sent (a Komga rescan may then
                        undo them); default: komga.lock
  --with-review         push: also send the files whose match waits for a look (`bdnex
                        review`); by default they are left out, so that a doubtful
                        match never puts wrong metadata (and a lock) in Komga
  --keep-locked         push: leave alone a field that is locked in Komga and differs
                        (by default every field that differs is sent: a lock only
                        keeps a Komga rescan from replacing a value, and bdnex's own
                        earlier push set it)
  --library NAME        scan: the Komga library to scan, by name or id (repeat for
                        several; default: komga.scan_libraries, else the one that
                        holds your collection)
  --deep                scan: compare every book with Komga's records, not only the
                        folders that changed (slower; for books Komga misses)
  --json                show: print what Komga holds as JSON
  --missing             show: list the Komga books that no library file matches
                        (instead of the matches)
  -y, --yes             push: do not ask for confirmation
  -n, --pretend         show what would be sent to Komga (push); change nothing
  -v, --verbose         more detail: -v what is decided and why (every file), -vv how
                        (reads, cache, requests, threads), -vvv everything, libraries
                        and SQL included
  --log-file PATH       also write everything, at the debug level and with the time,
                        to this file (for a long run)

Komga does not read the ComicInfo.xml inside a PDF, so `push` is how a PDF gets its
title, summary, credits and the rest in Komga. A Komga book is matched to a library
file by its file name and size (the folders may differ). No comic file is read or
changed.

Examples:
  bdnex komga show format:pdf               what Komga holds for these files, next to the library's values
  bdnex komga push -n                       preview what would be sent
  bdnex komga push --fields title           send only some fields
  bdnex komga scan                          ask Komga to scan the library that holds your collection (a write or move does it for you)
  bdnex komga scan --deep --library Comics  a deep scan of one library, by name
```

### `bdnex serve`

Open the library in a browser (web page and JSON API; read-only unless you allow changes).

```text
usage: bdnex serve [-h] [--host HOST] [--port PORT] [--token TOKEN]
                   [--password-env NAME] [--allow-changes] [-v] [--log-file PATH]

Serve the library over HTTP: a JSON API (documented at /docs) and a web page at /,
read-only unless you allow changes. Needs `pip install 'bdnex[api]'`.

options:
  -h, --help           show this help message and exit
  --host HOST          address to listen on (default api.host: 127.0.0.1, this machine
                       only)
  --port PORT          port (default api.port: 8765)
  --token TOKEN        require `Authorization: Bearer <token>` (default api.token)
  --password-env NAME  the environment variable that holds the web page's password
                       (default BDNEX_PASSWORD; else api.password): the page then asks
                       for api.username (or $BDNEX_USER) and it
  --allow-changes      let the web page run jobs and change the library (default
                       api.allow_changes: false, read-only)
  -v, --verbose        more detail: -v what is decided and why (every file), -vv how
                       (reads, cache, requests, threads), -vvv everything, libraries
                       and SQL included
  --log-file PATH      also write everything, at the debug level and with the time, to
                       this file (for a long run)

Examples:
  bdnex serve                  open the library in a browser (read-only), at http://127.0.0.1:8765
  bdnex serve --allow-changes  let the page run tasks and change the library
```

## Setup

### `bdnex config`

Show or edit the configuration.

```text
usage: bdnex config [-h] [-p] [-e] [-u] [--clear] [-d]

Show or edit the bdnex configuration

options:
  -h, --help      show this help message and exit
  -p, --path      print the config file path
  -e, --edit      open the config file in $EDITOR
  -u, --update    add the options your file does not list yet, commented out (a .bak
                  copy is kept)
  --clear         show the secrets too (API keys, passwords, the fetcher address);
                  they are hidden by default
  -d, --defaults  print every option with its default

Examples:
  bdnex config           show the configuration in use (secrets hidden)
  bdnex config --edit    open it in your editor
  bdnex config --update  add the options your file does not list yet, commented out
```

### `bdnex aliases`

List your short commands, add one (--add) or remove one (--rm) in the configuration file.

```text
usage: bdnex aliases [-h] [--add "NAME = COMMAND  # WHY"] [--rm NAME] [--json] [-n]

``bdnex aliases``: list your short commands, add one or remove one (the configuration
file is edited for you).

options:
  -h, --help            show this help message and exit
  --add "NAME = COMMAND  # WHY"
                        add an alias (or replace the one with that name): a long name
                        that says what it does, the command with its options, and
                        after ` # ` what it is for; repeatable
  --rm NAME             remove an alias of yours, or switch off one of bdnex's;
                        repeatable
  --json                list them as JSON
  -n, --pretend         show what would change; change nothing

An alias is a name for a bdnex command and its options: `bdnex settle-doubtful-matches
-n` runs `bdnex review --auto -n` (what you type after the name is added). bdnex ships
some; yours are added to them (the same name replaces one). --add and --rm write the
`aliases:` list of your configuration file (the previous file is kept as `.bak`, your
comments elsewhere stay). Removing one of bdnex's writes `NAME =`, which switches it
off for you.

Examples:
  bdnex aliases                                                   list the aliases at work: bdnex's own, and yours
  bdnex aliases --add "show-unlinked = ls --unmatched  # files that have no album"
                                                                  add one to your configuration file
  bdnex aliases --rm show-unlinked                                remove it (or switch off one of bdnex's)
  bdnex aliases --add "x = ls" -n                                 preview a change
```

### `bdnex completion`

Print a tab-completion script for bash, zsh or fish.

```text
usage: bdnex completion [-h] {bash,zsh,fish}

Print a tab-completion script: commands, options and file names. Load it with `eval
"$(bdnex completion zsh)"` in your shell's startup file.

positional arguments:
  {bash,zsh,fish}

options:
  -h, --help       show this help message and exit

Examples:
  bdnex completion bash  print a tab-completion script (also zsh and fish)
```
