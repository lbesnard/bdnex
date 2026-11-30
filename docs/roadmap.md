# Roadmap

What exists, and what is planned. bdnex is pre-1.0: see the [changelog](changelog.md) for what changed.

## Available

| Area | Status |
|---|---|
| Packaging with uv, wheel releases, a Docker image (GitHub Container Registry) | available |
| Library database (files, albums, series, credits, stored pages); upgrades keep a copy | available |
| `bdnex init`: the album list, with a progress bar; `--mirror` keeps the whole catalogue | available |
| `bdnex import`: `--match` / `--fetch` steps, `--auto`, background matching, resume, remembered skips, `--as-is`, `--reparse`, `--album` | available |
| Matching with folder names, series + volume, authors and years in file names; folders as series | available |
| Pages through [FlareSolverr](guides/workflow.md#album-pages-where-the-details-come-from) (one or several endpoints) or pages you saved | available |
| The review screen, `bdnex`: folder tree and colours, filters, columns, album search, linking a series, bulk edit | available |
| `bdnex review`: one file at a time, or settled by rule (`--auto`) | available |
| `bdnex check`, `candidates`, cover check with SIFT, `mark` | available |
| `bdnex ls`, `series`, `missing` (shopping list), `stats --by` | available |
| `bdnex write` / `move` / `convert` / `repair`: tags, rename, CBR and PDF to CBZ, damaged archives | available |
| `bdnex undo` for moves, writes and conversions | available |
| `bdnex edit`: metadata by hand, kept across re-imports | available |
| Paths relative to `collection_path`; `bdnex relocate`, `relocate --find` | available |
| Duplicates: side by side, spare versions in `_versions/`, the restorable trash | available |
| Files from outside the collection: sources, `import.outside`, staged files | available |
| Komga: `komga show` and `push` | available |
| Comic Vine as a third place to take an album from | available |
| The web page and JSON API (`bdnex serve`), with tasks, questions and a login | available |
| Source plugins for other sites | available |

## Planned

| Area | Status |
|---|---|
| The review screen's tools on the web page: duplicates and versions, the page preview, undo from a view (the Actions menu of the Library view, the folder tree, filters, confirming, ticking, the bulk edit form, album search and linking by address, series and Comic Vine are there) | planned |
| Keep every replaced `ComicInfo.xml`, with a restore command | planned |
| `bdnex backup` (the database without the re-downloadable sitemaps) | planned |
| A second built-in source (for example BnF) | planned |
| Cover similarity as part of the match score (today it is a check after the fetch) | undecided |

See [Library database](dev/library.md) for what is stored.
