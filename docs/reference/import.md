# Import reference

Every option of `bdnex import`, the keys of every question, and how much it tells you while it runs. The way it works, step by step, is in [Importing](../guides/importing.md).

## Options

| Option | Effect |
|---|---|
| `-m`, `--match` / `-f`, `--fetch` | run only that step (default: both) |
| `--force` | redo the selected steps for files that are already done |
| `--auto` / `--auto=all` / `--no-auto` | apply strong matches without asking / never ask / check every file (overrides `import.auto`) |
| `-n`, `--pretend` | show what would happen; no database change, no page fetched, no question asked |
| `-W`, `--move`, `--copy` | afterwards write the tags / move into the library tree / copy there |
| `--series` / `--no-series` | assume every folder with several files is a series without asking / never group files by folder (overrides `import.series`) |
| `--database-only` | only fill the library: no comic file is moved, copied, written, converted, replaced or deleted, whatever the configuration says (a duplicate is skipped). Not with `-W`, `--move`, `--copy` |
| `--unattended` | ask nothing: confident matches are applied, the others stay skipped for you (`--skipped` asks about them later); no question about duplicates, name clashes or conflicts. What the folder watch of `bdnex serve` runs |
| `--no-move` | leave files from outside your library folder where they are (`import.outside`) |
| `--cover-check` / `--no-cover-check` | compare each cover with the album's (overrides `cover.check`) |
| `--workers N` | processes that match names and read each file ahead (overrides `import.workers`) |
| `-v` | list the `already` files too, and more detail |

Note that `--force` does not mean "never ask": that is `--auto=all`.

Defaults for thresholds and duplicate handling live in the
[configuration](../guides/configuration.md) (`match:`, `duplicates:`, `import:`).

## The keys of every question

All questions of bdnex (import, review, write, move, repair) take their keys and colours from one table, so
the same answer is the same key everywhere. Press the highlighted letter, in either case, or use the arrows and Enter.

| Key | Answer | Colour |
| --- | --- | --- |
| `S` | skip this file (or this folder, in the series question) | yellow |
| `F` | skip the whole folder (match question) | yellow |
| `B` | back to the previous file | blue |
| `A` | abort: what is decided is kept, run it again to continue | red, always last |
| `Y` / `N` | yes / no | green / yellow |
| `K` | keep the match (review), or keep the file as it is (conflicts) | green / red |
| `L` | unlink the file from the album (review); leave it as it is (damaged archive, outside files) | yellow |
| `D` | the database wins (conflicts) | green |
| `W` | the database wins for the rest of the queue (conflicts) | green |
| `E` / `I` | enter a search / enter an album Id or address | cyan |
| `R`, `C`, `M` | rematch, choose (files, fields), move | cyan |

A key is the same in every question where its answer exists, and a question never uses one key twice. Green is the safe
answer, yellow puts it off, red is destructive or stops the run. `NO_COLOR=1` turns the colours off, the keys stay.

## What the import tells you: `-v`, `-vv`, `-vvv`, `--log-file`

A big collection must neither scroll for hours nor hide why a file was left alone. Four levels, on every command:

| Option | What you see |
|---|---|
| (none) | the phases, a line every percent or so (`[1200/18743] 6%  about 2 h left`), and **only the files that need a look**: `skipped: name - to the cover vote at the end of the run (its cover decides): no match: best guess BD-Berserk-Tome-36-... scored 63, under 70, the lowest score applied`, `duplicate: ... - identical to ...`, `failed: ...` |
| `-v` | every file, and under it what was decided and why: the album and its match score as a percentage, the page fetched, the reason a file was skipped; a `cover: 87%  file name` line when a file's cover was compared with its album's (it comes a little after the match: the pages and covers are downloaded in the background). On a terminal both numbers are coloured, red (bad) to green (good) |
| `-vv` | how: what each worker read, cache hits and misses, requests and their time, with the thread's name on each line (bdnex's own messages only) |
| `-vvv` | everything, for debugging bdnex itself: the debug messages of every library too, and each SQL statement. Very long |
| `--log-file PATH` | in addition, writes everything bdnex logs at the debug level, with the time, to this file, whatever the level on the screen: run a long import with `--log-file import.log`, keep the screen quiet, and send the file when something looks wrong |

The reasons are also kept: each skipped file is recorded with the score of its best guess (`bdnex import --skipped` asks about them again).
