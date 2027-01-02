# bdnex

A beets-like library manager for French comics (Bédéthèque): SQLite library, `import` (match + fetch), `ls`, `write`/`move`/
`repair`/`convert`, `edit`, `review`, `check`, `komga`, `serve` (web page + JSON API) and more (`bdnex --help`; the table of
commands is `bdnex/commands.py`). **Two ways in: the command line (the core) and the web page**, which runs its commands. Python 3.11-3.13, run with **uv** (`uv run ...`). Docs: Sphinx in `docs/` (Read the Docs).
About 3100 tests; the whole suite takes ~3 minutes with `-n 4`, so run the tests of what you touched while working and everything before a PR.

## Layout
- `bdnex/ui/*_cmd.py`: one module per command, each with `build_parser()`, `execute(args, ...)` and a thin `run(argv, ...)`.
  **`bdnex/commands.py` is the one table of commands** (name, module, summary, group): the usage text, the dispatch (`ui/dispatch.py`)
  and the tab completion read it. A module that is only one option of a command is named after it (`import_reparse`, `relocate_find`,
  `init_mirror`). Shared UI: `prompts.py`, `keys.py`, `color.py`, `results.py`, `context.py`, `output.py`, `examples.py` (the
  examples at the end of every `--help`).
- **The core never imports `bdnex.ui` or `bdnex.api`** (`library/`, `importer/`, `organizer/`, and the modules beside them;
  `test/test_layers.py`). What both need lives in the core (`describe.py`, `pictures.py`, `library/edits.py`).
- `bdnex/importer/`: `matching.py` (fuzzy), `ranker.py` (a learned second opinion on the candidates: it only reorders and asks, never raises a score; weights `conf/ranker.json`, `tools/rank_weights.py`), `folders.py` (series/versions/unclear), `pipeline.py`, `session.py` (the import loop,
  split in `session_series.py`, `session_report.py`, `session_early.py`, `session_covers.py`, `session_vote.py`; its options are
  `ImportOptions` in `session_types.py`), `confirm.py`, `covers.py`,
  `candidates.py`, `album_search.py`, `mirror.py`, `source.py` + `registry.py` (the plugin contracts: matching sources, and sources you
  give an address to or search by hand, as `bdtheque.py`, `comicvine.py` and `bnf.py`, or a file of the `plugins` folder beside the configuration;
  `plugin.py` is the base of a plugin, `library/plugin_store.py` what plugins keep: a file of its own, never a table in the library;
  `cover_readers.py` who can look at one cover when asked (OCR, AI, plugins): it only reads, and `checked` drops what the quoted words do not hold;
  `docs/dev/plugins.md`), `bedetheque/` (the built-in source).
- `bdnex/organizer/`: `organizer.py` (write/move/repair; `process` is a few small steps, keep it that way), `archive.py`
  (lossless CBZ/CBR/PDF), `comicinfo.py`, `template.py`. Also `bdnex/fileops.py` (see Safety rules), `bdnex/trash.py`, `versions.py`, `komga.py`, `parallel.py`.
- `bdnex/library/`: `database.py` (the `Library` class; its methods by topic in `store_paths.py`, `store_people.py`, `store_albums.py`,
  `store_files.py`, `store_pages.py`), `schema.py` (migrations), `query.py` (query language), `scan.py`, `health.py`, `recheck.py`,
  `review_batch.py`, `edits.py` (checking values typed by hand), `task_history.py`. `bdnex/api/`: `bdnex serve`. `bdnex/config.py` + `bdnex/conf/bdnex.yaml` (every option and default; also
  the source of the commented user file, `config_template.py`).
- Generated or enforced: `docs/reference/commands.md` is generated (`uv run python -m bdnex.ui.cli_reference > docs/reference/commands.md`
  after any option change); `test_docs_in_sync` and `test_examples` fail when docs or examples drift from the code.

## The collection and its sources (keep it straight)
- **One collection**: `collection_path` (old key `directory` still works with a warning). bdnex organises it with the `paths`
  templates; the library tracks its files with **relative** paths.
- **Sources** (`import.sources`: `path`, `mode` copy|move, `name`) are where new files arrive. A file under one is stored as
  `@alias/relative` (table `roots` holds the real folder once, so `bdnex relocate OLD NEW` is one UPDATE); any other outside file keeps
  its absolute path. Always go through `Library._store` / `_resolve`, never build stored paths by hand. A collection folder whose name
  starts with `@` is stored as `./@…`.
- **A `copy` source is read-only**: `Organizer._read_only` refuses write/repair/move on files under it. Never add a code path that
  modifies, moves, converts or deletes such a file. The one exception, which the user asks for: `import --clear-sources` (`importer/unsorted.py`) sends to the **trash** an
  original that is unchanged since its copy and whose copy is in the library and on disk. `--park` / the holding folder only *copies* out of a `copy` source.
- **Copies remember their origin** (`origins` table): `import` skips what was already copied and never re-copies a file that changed at the source.
- `bdnex import .` / `--sources`: a path under a source follows its mode with no question; other outside folders follow `import.outside`;
  `--move` / `--copy` / `--no-move` win for one run.

## Safety rules (the ones that cost the most when forgotten)
- **Every move, copy, rewrite or delete of a user's file goes through `bdnex/fileops.py`** (`move`, `copy`, `build`, `delete`,
  `*_to_free_name`, `claim`, `remove_empty_folders`), or `bdnex/trash.py` (which uses it). Never call `os.remove` / `os.replace` /
  `shutil.move` / `Path.unlink` and the like on a comic yourself, in new code or old. fileops is where the rules live: nothing is written
  over without `replace=True`, no half file under a real name, a read-only source is refused (`in_source=True` is only for
  `--clear-sources` and its restore), a copy needs free room. Pass it `settings=`, or the source and room checks are skipped. A missing
  operation is added **to fileops, with a test**. `test/test_fileops.py` fails when a module does it by hand; its `OWN_FILES` list is
  only for files bdnex makes for itself (config, covers, backups): never add a comic path to get past it.
- **Only `bdnex/library/` writes to the database**: a new write is a method there, never SQL, `sqlite3.connect` or `commit()` elsewhere
  (`test/library/test_change.py` fails). **Writes that belong together go in `with library.change():`** (a method's own `with self.conn:`
  commits at once otherwise), so a crash or a full disk leaves all of them or none. Nothing slow inside it (read the file with
  `analyse_file` *before*), no file operation, and never the trash (it saves its record before it moves the file; it refuses).
- **Every web request goes through `bdnex/net.py`** (`get`, `download`; `session()` only for your own server, as Komga): timeout, size
  limit, a pause per site, and a site that keeps failing is left alone. Never `requests.get` & co. elsewhere (`test/test_net.py` fails).
  The one exception is the page fetcher (`fetchers.py`).
- **Never touch the user's real library, comics or the real site from a session.** A bdnex of this code opens the real library
  read-write and *upgrades* it. Work on copies in the scratchpad. `flaresolverr_fetch` (`bdnex/fetchers.py`, config `fetch.*`) is the
  user's own code: never run it against the site, never change its behaviour or endpoint setup (a failure-handling bug may be fixed with a
  test that fakes `requests.post`), never put their endpoint address in the repo. `init --mirror` is never run for real either.
- **Tests never touch the real home** (autouse `isolated_home` in `test/conftest.py`; it also switches the automatic cover check off).
  `FakeWeb` (`test/helpers.py`) serves fixtures and a real picture. A bug found by reading code gets a test that fails without the fix.
- **Precision before coverage**: a wrong match costs more than an unasked one. `--auto=all` never asks and applies only strong matches
  without a *doubt* (`Match.doubt`, `matching._doubts`); a medium one is queued and decided by its cover (`session_vote`). Never apply a
  medium match unasked. A match that looks wrong is flagged (`files.review`), never unlinked by itself. Change the matcher only with
  `tools/eval_matching.py run/report` on a real library (look at wrong-at-strong, not totals); the cover comparison with
  `tools/eval_covers.py` (change `covers.sift_similarity` / `cover.match_percentage` only with its numbers).
- **`-n` (preview) is read-only and fast**: opens the library read-only, never reads page data. `import --database-only` changes no comic file.
- **A schema change appends a migration** in `schema.py` (never edit a released one), documents the column in `docs/dev/library.md`,
  and the PR says "back up the database first": an older bdnex refuses a newer schema.
- **Stored pages are compressed** (`Library.COMPRESSED_KINDS`): never read `source_cache.content` of an album/series/letter page directly,
  use `cache_get` / `cache_put`. A cover address of an album whose page was not read is a guess (`guess_cover_url`).
- **Covers are fetched with a plain request**, never the page fetcher, and validated as pictures before they are kept.
- **Never commit private data** (fetcher address, a library, comics, paths of the user's library). `TODO.md` is the user's: untracked,
  never committed. Never `git add -A` / `.`: add paths explicitly and read `git diff --cached` first.
- **Dependencies**: images are read and drawn with PyMuPDF only (no PIL, no numpy). OpenCV is a normal dependency but still degrades
  (`covers.opencv_installed()`). Anything optional must degrade, never crash. Anything drawn is a help, never a reason for an import to fail.

## Concurrency (import and organizer)
- **A damaged library is the worst thing that can happen: treat the database file as sacred.** Never carry a SQLite connection across a
  `fork` (SQLite's own advice: the child shares the file's locks and the write-ahead log without knowing it, and closing the inherited handle
  can checkpoint and delete the log under the parent's writes). So: a process that forks workers (`Organizer.run(workers=)`, `parallel.map_ordered`,
  `import` pool, the web page's tasks) has the workers open **their own** `Library.for_settings(...)` and never touch the parent's; where
  it is easy, close the parent's library before the pool starts (see `update_cmd._started`). `database._in_the_child` enforces it: after a fork
  every inherited `Library.conn` is set aside and replaced by one that raises (`test/library/test_fork_safety.py`); never work around it.
  Also: never copy the `.sqlite` alone while it is in use (use `Connection.backup`, see `library/backup.py`), never put it on a network
  mount, never open it from two machines, and a new writer of the file (a thread, a process, a job) is a design question, not a detail.
- **Import fetches while it matches** (`Bedetheque.page_queue` / `PageQueue`, `ImportSession._handle_arrivals`): album then series page
  are downloaded in worker threads; **only the main thread touches SQLite**. A failed page is left to the sequential phase. `--force` and
  `-n` skip the queue. Ctrl-C / abort run `_finish_stored`; never leave the executor open (its threads would hold the exit).
- **Several files at once** (`Organizer.run(workers=)`, `parallel.map_ordered`): workers are forked processes with their own `Library`
  connection (never shared; no in-memory library). `map_ordered` is for read-only work and must not touch a database. A worker holds a
  `_Deferring` prompter: a question raises `Deferred` **before anything is written** and the main process redoes the file. So a
  question must be asked *before* the new file is built (see `_delete_wanted`); never add one after `_build`. `_independent` keeps files
  with the same destination out of the pool. A file is held whole in memory (PDFs can be hundreds of MB): `write.workers` caps it.

## Match checking (`confirm`, `review`)
- `confirm.assess(path, album, embedded)` weighs a file against its *complete* album: pure, offline, no file read. `confirm.judge` is the one
  place that decides (never re-implement it). Strong against = another volume, a "supplément" for a tome, the file's tags naming another
  series; weak = another year, unknown names in a `(group)`. The volume agreeing confirms nothing (the match was ranked on it).
  It runs when a page arrives (`ImportSession._confirm`) and over the library with `bdnex check --matches`.
- **`bdnex review`** is the one command for doubtful matches (`--auto` settles by rule through `ui/verdicts.py`: `settle_verdicts` is the
  one place that applies verdicts; it never touches a file the user chose). `bdnex ls --sitemap` / `--for FILE` and the web page's album
  search are the same offline search (`album_search.search_folded`).
- **Going through the whole collection** is the web page's Library, over `library/folders.py` (the tree: counts and colours from the
  `checked` mark, `fine_folders` / `set_fine`, `to_check`), `library/browse.py` (`rows_for_many`: one indexed query per selection, 1000 rows at most,
  never weigh files one by one for a list; `plan`: where a move puts every file; `facets`), `library/bulk.py` (one form for many files:
  `shared` / `apply`, checks first through `edits.doc_changes`, nothing written when one value is refused) and `library/twins.py` (files of
  one album: `same_album`, `own_album`, `keep_as_version`; the Duplicates page is `library/dupes.py`). `category` (`$category`) is a hand-set field apart from `kind`; `parent_id` +
  `relation` (`version` goes to the spare versions folder). Colours: a file is green when *you* confirmed it (the `checked` mark, any value
  but `unlink`), else cyan auto matched / orange medium match / red doubtful or no album (`browse.level_sql`: the import's score against
  `match.strong_threshold`, `files.review`); a folder takes its worst unconfirmed file. Two columns, not one: **Link** (bdnex's: how it was
  linked) and **Review** (yours). An unlink never confirms. A series / one-shot choice by hand is `Library.assign_series` / `make_oneshot`
  and is stored in the album's edits so a re-import keeps it.
- **The AI** (`importer/ai.py`: providers Claude and OpenAI through `net.post_json`, the `ACTIONS` table, one switch each in the `ai` section;
  `ui/review_ai.py`: `review --ai`): what it links is marked `ai_matched` and is **cyan**. It never sets `checked` (green is the user's, and the answer key of the
  eval tools), never unlinks or touches a file; what it cannot confirm is red (never orange). `ai.after_import` queues it after a `watch` job (`watch.ai_after_import`), for that run's files only. It reads **names only**: the covers are compared here (`ai.winner`, the rule of the import's cover vote) and no album is linked without that; `ocr.py` reads the title on this
  computer, and one small first page is sent only with `ai.read_picture` (off), or by the button of **Search by the cover** (`ai.read_cover`; `ai.find_cover`, `cover_finder.py`: a search on the web, where a detail is kept only with a page the search really returned). Test it on a real library as in `docs/dev/ai-tests.md`, never otherwise. A new action = a row in `ACTIONS`, a config switch, a test that it is off when the switch is.
  An album that is likely and not sure enough is **suggested** (`ai.suggestion`, `ai.weak`, the mark `ai_suggests`), never linked: a red file is not held back from `write` / `move`.
  Each decision is noted in `<library>.ai-history.sqlite` (`library/ai_history.py`, a file of its own: never in the library); `export` puts the user's review beside it (`GET /api/ai/export`,
  `review --ai --export`), so a mistake is read there and replayed, never guessed.
- **The AI on the duplicates** (`library/dupes_ai.py`, `duplicates --ai`) never decides one either: bdnex's rules choose the file to keep (`versions.scores`, the one place that weighs
  files) and leave to the user any group whose covers differ; the model only says whether the names speak of one book, and nothing goes to the trash before the user confirms the list.
- Aliases (`aliases: ["NAME = COMMAND  # WHY"]`, `commands.expand_alias`) are a shorter way to type a bdnex command, nothing else: never
  let one run a shell command. Every command needs rows in `ui/examples.py`.

## The web page (`bdnex/api/`)
- FastAPI + plain static JS/CSS (`static/`, **no build step**, shipped in the wheel). Everything from the server goes through
  `textContent`, never `innerHTML`; the CSP forbids inline scripts (no `<script>` bodies, no `onclick=`).
- **One style**: each topic is a module with `router(ctx) -> APIRouter`, listed in `ROUTES` in `app.py`; `context.Context` holds the
  settings, the task queue and the guards (`guarded`, `changing`, `can_change`, `library`). `app.py` adds only the security layer.
- Reading opens the library read-only. **Changing is off unless `api.allow_changes`**, then needs the token, the `X-Requested-With: bdnex`
  header and a same-site `Origin` (`can_change` in `context.py`); a real change is logged (`protect` → `<library>.changes.jsonl`, `GET /api/history`).
- Tasks are `jobs.SPECS`: a fixed list that gives the commands their options **by name** (`ui/invoke.py`; never a command line to be parsed
  back) and runs their `execute` in a thread, one at a time per lane (`Spec.lane`: **site** = reaches the site through the page fetcher, **covers** = plain cover requests, **library** = the rest; the three go side by side, so a long page read never holds up a change of the library: `jobs.busy()` / `queued()` look at the library lane and at `exclusive` jobs). A task that acts on what the library holds (`Spec.exclusive`: write, move, convert, repair, undo, relocate, `komga-push`, an import that may move files, reset) waits until every lane is idle, jobs queued before it included, and nothing starts beside it: a new task of that kind is `exclusive=True`. A real run adds `force`; previews use `pretend`. **New web feature that writes = a new spec + tests**, a row in `COMMAND_OF` /
  `EVERYTHING` in `test/api/test_jobs_match_the_cli.py` (the line a task shows must read back as the options it passed), and the route
  or task in `docs/guides/api.md`. Finished runs are kept in `<library>.tasks.sqlite` (`library/task_history.py`, `api.keep_tasks_days`).
- A command's logic is a function the CLI and the API both call (`candidates.build_report`, `stats_cmd.summary`, `mark_cmd.apply_marks`,
  `review_batch.settle`, `edits.doc_changes`/`describe_changes`/`parse_assignments`): never a second copy, never validate a field twice.
- **Questions on the page**: `api/webprompter.py` replaces the four low-level prompts (`_select`, `_fuzzy`, `_text`, `_checkbox`) so a job
  can wait for an answer. Commands build their prompter with `prompts.new_prompter(...)`, never `InquirerPrompter(...)`; a new question goes
  through those four methods, not `inquirer.*`, and works with `fragments=None`.
- **Login** (`auth.py`): form + session cookie for browsers, HTTP Basic / bearer token for scripts, `Throttle` after 5 wrong guesses. **API keys** (`auth.Keys`, `keys_api.py`): hashes only, rights `area:read|write`;
  a new route goes in an area of `auth.WHERE` (else every key is refused); what cannot be taken back passes `forever=True` to `can_change` / `run_or_queue` (a task: `Spec.forever`). The
  page's own requests carry `X-Bdnex-Page` so a 401 never opens the browser's Basic box. **Settings page**: the form is built from the
  packaged defaults and the pydantic model; a change goes through `config_template.set_value`; a secret goes in `HIDDEN` (`WRITE_ONLY`: it can be typed there, and never comes back out).
- **Folder watch** (`watch.py`, started by the app's startup event, never by a test client) runs `import --sources --unattended`:
  no prompter, strong matches applied, the rest skipped. Anything that must ask must not run from the watcher.
- **Look at it for real** (see the `check-web-page` skill). Never claim a page works from the code alone.

## Komga (`bdnex komga show|push`, `docs/guides/komga.md`)
- Komga ignores the tags inside a PDF, so metadata is pushed through its API (checked against its OpenAPI file, not a live server).
- A library file is paired with a Komga book by **file name + size** (`komga.match`), never by path; ties are left alone. `show` only reads;
  `push` sends **only what differs**, locks the fields it sends, `--fields` limits it; omitted fields are never sent.
- A new field = a row in `komga.book_fields` / `series_fields`, its lock in `BOOK_LOCKS` / `SERIES_LOCKS`, its name in
  `komga_cmd.BOOK_FIELD_KEYS` / `SERIES_FIELD_KEYS`, the docs table and a test with the fake session.
- `komga_cmd` parses with `parse_intermixed_args` (before Python 3.13 `argparse` rejects options after a positional list).

## Docker (`Dockerfile`, `compose.yaml`, `docker/`, `docs/guides/docker.md`)
- Runs `bdnex serve` as `PUID:PGID`, `HOME` a writable temp folder; config, library, covers are volumes (`/config`, `/data`, `/covers`)
  beside `/comics`. The entrypoint seeds `/config/bdnex.yaml` and an empty library. Login is HTTP Basic (`api.username` / `BDNEX_PASSWORD`);
  `/healthz` is the only open route. A change to the image is tested for real (`docker build -t bdnex:local .`, run with temp volumes, curl
  `/healthz` and a login: CI does the same). Never put a user's fetcher address or password in the image or repo.

## Conventions
- Comments say *why*; docs and code in plain, short English. French only for album data. A bug found by reading gets a test.
- **Prompts**: InquirerPy is wrapped by thin `_select/_text/_fuzzy/_checkbox` methods so tests can script them. **Keys, labels and colours
  live in one table, `ui/keys.py` (`ACTIONS`)**: a question lists the actions it offers, never hand-written `[K]` text. `skip` is always `S`,
  `skip_folder` `F`, `back` `B`, `abort` `A` (red, last); a new answer = a new row there (and the keys table in `docs/guides/importing.md`);
  `build` raises when a question uses a key twice. Write-side questions end with `[A]bort`.
- **Colour is a role, never a colour name** (`ui/color.py`: `role(text, "bad", on)`, `verdict`, `hints`, `paint_score`), with `on = color.enabled(out)`:
  plain text in a pipe, and the text must be identical with and without colour. Log lines (`-v`) go through `color.LogFormatter`.
- **A command starts with `ui/context.py`**: `settings = context.settings(...)`, `context.has_library(settings, "nothing to ...")`,
  `context.bad_query(err)` (exit code 2). Never write your own "No library yet" or `except ConfigError`.
- **Results are drawn by `ui/results.py`**: a command names the outcome (a row in `STYLES`); it never picks a colour or prints its own `●`.
- **Shared options and formats**: `-n` is `add_pretend(parser, ...)`, `--workers` is `add_workers(parser, ...)` (`ui/output.py`); sizes,
  durations, short paths are `bdnex/formatting.py`. Do not write another `megabytes`.
- **Verbosity** (`ui/output.py`, `ImportSession.verbosity`): default = phases, a count line per percent and only the files that need a look;
  `-v` = every file (`session.detail()`); `-vv` = debug; `-vvv` = libraries + SQL; `--log-file` always gets debug. A new per-file message goes
  through `detail()`, a decision for the user's eye through `_attention`, and a skip carries its reason in `result.note`. Every step of a slow
  command is said as it happens. Long commands show phases with `banner()`.
- **Config**: a new option needs the default (with a `# comment`) in `bdnex/conf/bdnex.yaml`, the pydantic model in `config.py` and
  `docs/guides/configuration.md` or `docs/reference/options.md`; renamed keys go in `RENAMED_KEYS` / `MOVED_KEYS`; bump `CONFIG_VERSION` only for removals.
- Terminal pictures (kitty, iTerm2, tmux) cannot be verified without the user's terminal: say so honestly.

## Checks before a PR
`test/integration/` runs the real `bdnex` program on a generated library of CBZ, CBR and PDF files (`world.py`): preview/write/move/again with
the disk and the database checked after (`test_journey.py`), every GET route of the web page (`test_web_smoke.py`: a new route that needs a
parameter it cannot make must be named in `NOT_ASKED`), and older schema versions opened and upgraded (`test_upgrade.py`). They are part of the normal run.

A test that passes is not a test that checks: for logic that decides (matching, confirm, bulk, twins, the organizer, anything that writes) run
`uv run python tools/mutation_check.py MODULE TEST_FILES... --n 60` (one deliberate bug at a time in a copy; a *survivor* is behaviour no test pins down: write the
test, then check it fails when the bug is put back; no `-n` for its tests).
`uv run pytest -q -n 4` (parallel: about 2.5 minutes instead of 6; CI does the same with `-n auto`), `uv run ruff check --select F bdnex` (catches undefined names the tests miss), `uv run python -m compileall -q bdnex`
(Python >= 3.11 syntax), and `uv run sphinx-build -W -E -q docs <scratch>/html` (needs `uv sync --extra docs`). CI also runs 3.11-3.13, the
docs and a Docker build. PRs target `main`; **do not stack** (a PR based on another branch is merged into that branch and never ships):
branch from `origin/main`, and if two changes touch the same code put them in one PR. Commit and PR trailers come from the session's
attribution reminder. See the `pr-checklist` skill.
