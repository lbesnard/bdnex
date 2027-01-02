# Configuration options

Every option with its default and what it does. How the file is found, edited and checked, and the topics that need more than a line (templates, hooks, aliases, page fetching, import sources), are in [Configuration](../guides/configuration.md).

## Every option

```yaml
collection_path: ~/comics                 # your collection (required); file paths are stored relative to it
library: ~/.local/share/bdnex/bdnex.sqlite
library_wal: true                       # readers and writers of the library do not wait for each other (needs a local disk: false on a network share)

match:
  use_embedded: true                     # a file's own ComicInfo.xml (its album's web address, series and number) helps to match it
  volume_bonus: 5                        # points when the file's volume is the album's (the adjustments after the title score: 0-50)
  volume_penalty: 15                     # ... and when it is another volume
  year_bonus: 2                          # ... when the album's page has the year of the file
  author_bonus: 3                        # ... when it has an author of the file name
  text_model: auto                         # a folder with the small language model (`model.onnx`, `tokenizer.json`: see docs/guides/importing.md), or `auto` (see text_model_url) that reads the whole file name and lowers the score of the albums it finds unlike it; empty: the word match alone. Needs `pip install "bdnex[text-model]"`
  text_model_url: https://github.com/lbesnard/bdnex/releases/download/text-model-v1/bdnex-text-model-v1.tar.gz                    # `text_model: auto` downloads the model from here once (https, a .tar.gz with model.onnx and tokenizer.json) into `text-model` beside the library
  text_model_sha256: 32044098f12ee01d2c06e42a3fe25ca45992b80ba7ecb3f7daa6db53b07dee8f                 # the checksum that file must have: without it nothing is downloaded
  text_model_penalty: 100               # points taken off an album for a whole point (1.0) of similarity it is behind the closest one (0: the model is read and does nothing)
  ranker: true                          # a learned second opinion on which album a file is (needs the language model): it can put another album first and ask about a first choice it doubts; it never raises a score
  ranker_confidence: 0                  # a first choice the ranker gives less of a chance than this (0-1) is asked about, not applied unasked (0: it only orders; 0.9 asks about 10% more files and avoids a quarter of the wrong ones)
  min_margin: 10                         # a first choice with another album fewer points behind is asked about, not applied unasked (0: off)
  strong_threshold: 90                   # applied without asking when import.auto is true
  medium_threshold: 70                   # between medium and strong: ask
  auto_all: strong                       # what `import --auto=all` (never ask) applies: strong (only confident matches, the rest wait) | medium (also the ones in between)
  cover_vote: true                       # a file left undecided is decided by its cover: compared with the covers of its best candidates (needs OpenCV)
  cover_vote_tries: 5                    # how many candidates the vote compares at most: the best three, then the next ones when none of those covers is the file's (3: only the best three)
  cover_vote_import_min: 40                  # similarity a candidate's cover needs to win the import's vote on a file with no album yet (it must lead the others by 15). Measured on 4,750 files you confirmed: the median right cover scores 52, 73% reach 45, 87% reach 35, only 18% reach 60 (`cover_vote_min`, which `bdnex review --auto` uses to change a link)
  cover_vote_min: 60                     # similarity (0-100) a candidate's cover needs to win that vote; it must also lead the others by 15

import:
  mode: in_place                         # in_place | copy | move
  auto: false                            # false: you check every file; true: strong matches are unasked
  workers: 0                             # processes that match names and read each file ahead (check + checksum, once); 0 = CPU cores - 1, 1 = none
  lookahead: 100                         # files matched ahead of the one you are reviewing
  outside: ask                           # files from outside `collection_path`: ask | move | copy | leave
  unsorted: _unsorted                    # a folder of the collection where the folder watch (`import --unattended`) puts what it imports, for you to check: files nothing could be matched to (recorded with no album) and, with `watch.stage`, the matched ones too; moved or copied as the source says; empty: they stay in the source
  sources: []                            # folders new files come from, each copied or moved in: see below
  thumbnails: auto                       # a picture of the file's first page beside the match question: auto | kitty | iterm2 | never
  series: ask                            # several files in a folder: ask | always (assume a series) | never (match each file alone)
  resume: true                           # a file already linked to an album is not matched again (`--force` redoes it)

duplicates:
  keys: [series, volume]                 # what makes two albums the same edition: series | volume | title
  action: ask                            # ask | skip | keep_both | replace
  unasked: spare                         # with `ask`, when nobody can be asked (--auto=all, the watch) and the album already has another file: spare (linked as a spare version, for the Duplicates page) | skip (left unimported)
  prefer: [cbz, cbr, pdf]                # the format suggested first when two files are the same book
  versions_dir: _versions                # spare versions of an album, inside `collection_path`
  versions_place: beside       # beside: `_versions` inside the album's own folder; top: `_versions/<the album's path>`
  version_labels: [Noir et blanc, Autres couleurs, Nouvelle édition, Édition originale, Édition spéciale, Tirage de tête, Version numérique, Dossier, Cahier, Croquis]  # the names offered for "another version of this album" (on the web page); you can type another and bdnex offers to remember it

quality:
  page_height_in: 11.7                   # inches of page height a CBZ / CBR picture stands for, to estimate its dpi (11.7 = A4); a PDF knows its own

ai:                                     # let a language model review the matches (`bdnex review --ai`): what it links is cyan, for you to confirm. Only names are sent to the provider, no picture unless read_picture is on: bdnex compares the covers itself
  provider: none                        # who is asked: none (off) | claude | openai
  model: ""                             # empty: the small one (claude-haiku-5-5, gpt-6-luna); or another model of the provider, by its exact name
  api_key: null                         # the provider's API key (it can be typed on the Settings page, which never shows it): or set BDNEX_AI_API_KEY, which wins
  max_cost: 2                           # dollars one run may spend: it stops there, and the next run goes on
  hints: ""                             # your own advice to the AI, added after its fixed instructions (1000 letters at most), e.g. "an Intégrale is never a single volume"
  after_import: false                   # after each automatic import of `bdnex serve` (the folder watch, or Import now), let the AI look at the files it brought: only those, and each file once. It spends money by itself, up to max_cost each time
  find_missing: true                    # the AI may: find the album of a file that has none
  change_doubtful: true                 # the AI may: link a doubtful (red) file to another album, or say the album it has is right
  check_medium: true                    # the AI may: do the same with a medium (orange) match; the ones it cannot confirm turn red
  doubt_strong: false                   # the AI may: look at the auto matched (cyan) files too and turn the ones that look wrong red; it changes no link of theirs
  search_again: true                    # the AI may: search the album list again with a simpler title, when no album is likely enough
  search_series: true                   # the AI may: search by the name of the series alone, then find the file among its albums
  search_oneshot: true                  # the AI may: search the one-shots alone, by title (a name that says OS, or has no volume)
  open_pages: true                      # the AI may: have bdnex open an album's page on Bédéthèque when the cover of a likely album is missing
  read_ocr: true                        # when the names find nothing: read the title on the first page, on this computer (OCR; a language file of 1 MB is downloaded once)
  read_picture: false                   # the AI may, as a last resort: look at a small picture of the first page to read its title. The only picture that is sent without you asking
  read_cover: true                      # when you press the button for one file (Match with a different album…): the AI may read what is printed on its cover. Nothing is sent before
  find_cover: true                      # when you press the button for one file: a model of OpenAI may find the book of its cover on the web, and fill in its details. Nothing is sent before
  find_model: ""                        # the model of OpenAI that does it (empty: gpt-6.1-terra): it needs a better one than reading names

trash:
  dir: .bdnex-trash                      # replaced files wait here, inside `collection_path`

watch:
  enabled: false                         # `bdnex serve` looks at the import sources by itself and imports what is new, asking nothing
  interval: 15                           # minutes between two looks
  settle: 60                             # seconds a file must stand still before it is imported: one still being copied waits for the next look (0: no wait)
  stage: true                            # a file the watch imports is put in the holding folder (`import.unsorted`) for you to check, then accepted into the collection on the Imports page (false: placed at once, as `import.mode` / the source's mode say)

backup:
  enabled: true                          # copies of the library file (compressed, in `backups/` beside it; `bdnex serve` makes them by itself, a command makes the first when there is none)
  every_hours: 8                        # a copy at most this often, and only when the library changed since the last one
  keep_days: 4                          # copies older than this are removed (the newest two always stay)
  min_free_space: 500                   # MiB that must stay free on the disk after a copy; with less room no copy is made, and `bdnex check` says so
  folder: ""                            # where the copies go (empty: `backups` beside the library file; put it on another disk when you can)

hooks:                                   # commands of your own, run (not through a shell) after bdnex changed something
  after_import: []                       # e.g. ["bdnex komga push -y"]: after an import that linked files
  after_write: []                        # after `bdnex write` wrote files
  after_move: []                         # after `bdnex move` moved or copied files

cover:
  download: true                         # keep each album's cover as a file in `dir` (linked from the library)
  dir: ~/.local/share/bdnex/covers       # where the cover files are kept
  check: auto                            # compare each file's cover with its album's: auto (when OpenCV is installed) | true | false
  delay: [0.5, 2]                        # seconds this machine rests after a cover (or sitemap) request before the next one: every plain request goes one at a time through the scheduler
  match_percentage: 3                    # similarity (0-100) below which a cover is not the album's: a right match scores about 50, another series about 0 (measured)
  # how a picture is drawn in the terminal. One of:
  #   symbols  text drawn by chafa (any terminal, ssh, tmux; without chafa it falls back to blocks)
  #   blocks   text drawn by bdnex itself (nothing to install, the coarsest)
  #   kitty    a real picture (the sharpest, when your terminal shows it: kitty, Ghostty, WezTerm); needs chafa
  #   iterm2   a real picture (iTerm2, WezTerm); needs chafa
  #   sixel    a real picture (foot, WezTerm, Windows Terminal, tmux 3.4+...); needs chafa
  # A real picture needs `set -g allow-passthrough on` in tmux, and a tmux inside a tmux usually blocks it.
  picture: symbols
  # tmux can leave a real picture on the screen after it is closed (tmux issues 5126, 5894): a temporary workaround, see the next option.
  redraw_after_picture: false           # true: clear the terminal and redraw the whole screen when a real picture is closed; try it if pictures stay on screen

api:
  host: 127.0.0.1                        # `bdnex serve` listens here; anything but this machine needs a password or a token
  port: 8765
  token: null                            # when set, requests must send `Authorization: Bearer <token>`
  username: bdnex                        # the login of the web page, with `password`
  session_hours: 168                     # how long a browser stays logged in (the page has a login form and a log out)
  behind_proxy: false                    # true behind your own reverse proxy: the client is the last `X-Forwarded-For` address (the one your proxy added)
  allowed_hosts: []                      # names the server answers to (the `Host` header): empty = localhost names while it listens on 127.0.0.1, any name otherwise; a DNS-rebinding page is refused
  password: null                         # when set, the web page asks for `username` and this password (HTTP Basic: use HTTPS beyond your LAN)
  allow_changes: false                   # true: the web page can run jobs and change the library (see the docs)
  check_updates: true                    # the web page asks GitHub (one plain request, at most every hour) whether a newer release exists and says so under the version; false: no request
  keep_tasks_days: 30                    # the Tasks page keeps the runs of this many days; older ones are removed

comicvine:
  api_key: null                          # your key (https://comicvine.gamespot.com/api/): or set BDNEX_COMICVINE_API_KEY, which wins. Comic Vine allows 200 requests an hour
  timeout: 20                            # seconds to wait for each answer
  cache_days: 14                         # an answer is kept this long next to the library (comicvine-cache.sqlite), so a second look costs no request

komga:
  url: null                              # your Komga server, e.g. http://localhost:25600 (`bdnex komga` sends the library's metadata there)
  api_key: null                          # a Komga API key (Komga: account settings, API keys); used before username / password
  username: null                        # or the login of a Komga account that may edit metadata
  password: null
  lock: true                             # lock the fields bdnex sets, so a Komga rescan does not undo them
  keep_locked: false                     # true: a push leaves every field locked in Komga alone, those bdnex locked itself too (what you correct in bdnex later is then not sent): best with `lock: false`
  timeout: 30                            # seconds to wait for each answer of Komga
  scan: true                             # after a write / move task, ask Komga to scan its library, once (only when url and a login are set; the account needs the administrator role)
  scan_libraries: []                     # the Komga libraries to scan, by name or id; empty: the only one, or the ones whose folder looks like collection_path

write:
  format_preferred: cbz                  # cbz | none: convert other formats to CBZ (per cbr / pdf below), or never convert
  cbr: convert                           # convert | skip
  pdf: convert                           # convert | tag | skip (tag: keep the PDF, write the tags into it; skip: leave it as it is)
  pdf_mode: auto                         # auto | extract | render (extract keeps the scanned images untouched)
  pdf_dpi: 200                           # resolution when PDF pages have to be rendered
  pdf_render_format: auto                # for pages that have to be drawn: auto | png | jpeg (leave on auto: it picks per page)
  pdf_jpeg_quality: 90                   # quality (1-100) of a drawn page saved as JPEG: higher = bigger and closer to the PDF
  delete_original: ask                   # after a CBR / PDF was converted: ask | yes | no
  use_trash: true                        # a deleted original goes to the trash folder (false: deleted for good)
  min_free_space: 200                    # MiB that must stay free on the disk (and for the database) after writing
  conflict: ask                          # a ComicInfo.xml that differs from the database: ask | file | database
  corrupted: ask                         # a damaged archive that can not be repaired: ask | leave | move
  size_tolerance: 20                     # % the new archive may differ in size from the original (0 = no check)
  size_change: ask                       # when it differs more than that: ask | accept | refuse
  workers: 0                             # files written at once by write / move (0: the cores less one, at most 4, fewer when the free memory would not hold that many files of this size; 1: one by one)
  workers: 0                             # files written at once by write / move (0: the cores less one, at most 4, fewer when the free memory would not hold that many files of this size; 1: one by one)

paths:
  oneshot: 'OneShot/$language/$title - $authors/$title - $authors%ifdef{edition, [$edition]}'
  series: 'Series/$series/$series - T$volume:02 - $title%ifdef{edition, [$edition]}'
  rules: []                              # other templates for some albums, first match wins (see below)
  missing_field: ask                     # an empty value in a template: ask | placeholder | skip
  placeholder: Unknown                   # what `placeholder` writes
  series_year: keep                      # keep | strip: leave the year the site adds to some series names (`Batman: Dark Victory (1999)`) out of $series
  replace: {}                            # beets' `replace`: '[\u2010]': '-'   (REGEX: replacement, in every folder and file name)
  rewrite: {}                            # beets' `rewrite`: 'series .*Tintin.*': Tintin   ("FIELD REGEX": the new value of that field, in the paths)
  site_collection: use                   # use | ignore: `ignore` leaves the site's own "Collection" (often the publisher's label) out of `$collection` in paths
  families: false                        # true: the series of one family (Aldébaran, Bételgeuse, Antarès...) get one `$collection`, from bdnex's own list
  collections: {}                        # 'path .*/Astérix/.*': Astérix   ("FIELD REGEX": the collection of the albums that match: `$collection`)

fetch:                                   # how web pages are fetched, for every source
  endpoint: null                         # your FlareSolverr (http://localhost:8191/v1), or a list of them; empty: saved pages
  delay: [3, 10]                         # seconds waited before each page request
  parallel: null                         # pages fetched at once; empty: one per endpoint
  fetcher: null                          # your own "package.module:function" (url -> page bytes); empty: FlareSolverr

bedetheque:
  sitemap_delay: [0.5, 1.5]              # seconds waited between sitemap files
  pages_dir: ~/.local/share/bdnex/pages  # where album pages saved from your browser are looked up
```

(`bedetheque.fetcher`, `fetcher_endpoint`, `parallel` and `delay` moved to `fetch:` because the fetcher is not Bédéthèque's: any source
uses it. The old keys still work, with a warning; `bdnex config --update` moves them in your file, with their comments.)

## How the configuration is checked

Every command (except `bdnex config` and `completion`, which cope with a broken file) reads and checks the whole
configuration before it does anything, so a mistake is reported by key, not halfway through a run:

- **Types and ranges:** `import.workers: -1`, `match.strong_threshold: 500` or `write.delete_original: maybe` are errors.
- **Unknown keys** (a typo such as `imprt:`) are errors; keys an older bdnex used are warnings.
- **Path templates:** `paths.oneshot`, `paths.series` and every `paths.rules[].template` may only use the variables
  bdnex knows (`$kind $series $title $volume $language $year $publisher $isbn $genre $authors $writer $penciller
  $colorist`). `$autor` is refused with the list of the right ones.
- **Rules:** every term of `paths.rules[].match` must be valid [query](../guides/queries.md) syntax (a regular expression that
  does not compile, a number that is not one).
- **The fetcher:** `fetch.fetcher` must import and be callable.
- **Match thresholds:** `match.strong_threshold` must not be below `match.medium_threshold`.
- **Sources:** the collection and the sources must be separate folders (a source can not be the collection, contain it or
  sit inside it, and sources can not be nested in each other). `mode` is `copy` or `move`, a `name` is letters, digits, `_` and `-`, and no two sources share a name or a folder.
- **Warnings** (the command goes on): a `collection_path` that is not an existing folder (a disk that is not mounted?), an old
  `bedetheque.fetcher` / `fetcher_endpoint` / `parallel` / `delay` (now in `fetch`), an out-of-date `config_version`.

`bdnex config --edit` checks the file again as soon as you leave the editor and tells you what is wrong, so you do not
find out at the next command. Values changed by the program after loading are checked too.

## `yes` and `no` in YAML

YAML reads an unquoted `yes` or `no` as true or false. For `write.delete_original: yes | no` bdnex accepts both
spellings, quoted or not. (Other options take words such as `ask`, `skip` or `always`, which are not affected.)
