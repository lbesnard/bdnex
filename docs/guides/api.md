# Web page and HTTP API

`bdnex serve` opens your library in a browser, and offers the same data as a JSON API for scripts (Komga helpers,
dashboards, shell one-liners). By default it is **read-only**: you can look at everything, and nothing can be changed.
For people who prefer a page to a terminal it can also **run tasks** (the same operations as the command line) once you
allow it.

```bash
pip install 'bdnex[api]'      # the extra: fastapi and uvicorn
# from a clone: uv run --extra api bdnex serve   (or once: uv sync --extra api)
bdnex serve                   # http://127.0.0.1:8765/, read-only
bdnex serve --allow-changes   # the page may also run tasks and answer reviews
```

## The page

What each view does is in [The web page](webapp.md).

## Tasks, and what "allow changes" means

Everything that changes your library or your files is a **task**: `check --fix`, download the album list (`init`), record
files as they are, `park` (put files in the holding folder), `clear-sources` (move the originals of what was copied to the trash), **import** (match and read the pages of new files), `reparse`, `series-summaries` (the server starts it by itself, once: the series summaries an older bdnex could not read), write tags, move into the collection,
`convert` PDFs, repair, undo a move, `relink` (the task of `bdnex relocate --find`: files moved by hand), `relocate`, `update` (read again the files that changed on the disk; `all`: every file, to check that the archives are whole; `check_formats`: `cbz` and / or `cbr` only; `not_read_for`: `30m`, `10h` or `2d`, skip what was read lately, to go on with a stopped run), `editions` (choose the edition of each file by its cover: `check --editions`), `editions-recheck` (the same, and change an edition already chosen when another's cover is clearly closer: `check --editions --recheck`), empty the trash (and restore a file from the Trash page), `wish-fetch` (read the pages of the wished albums) and `wish-covers` (their covers: a queue of its own), `review-ai` (let the AI look at the matches), `komga-show` / `komga-push` (compare with and send to [Komga](komga.md)), and `reset`. A task is
one of these commands run in the background, with the same code as the terminal. Each has a **Preview** (changes
nothing: `-n`) and **Run for real**. Only one task runs at a time; the next ones wait in a queue (status `queued`) and start by themselves, in the order they were asked. You can watch the output, and cancel a running or a queued task.

**Questions on the page.** A real run started from the page (`"interactive": true`, which the page always sends) asks
what the terminal would ask: which album is right, which side wins a conflict, what to do with a duplicate or a name
clash. The question appears at the top of the task, with the **same answers, keys and colours** as in the terminal
(`D`, `S`, `A`... press the key, or tap the answer; see [the keys](../reference/import.md#the-keys-of-every-question)). The task
waits for you, can be cancelled while it waits, and goes on when you answer. Untick it and the run never asks: the
database wins a tag conflict, a name clash gets a number, originals are kept, and an import applies `--auto=all`.
The question comes with what the terminal draws beside it: the **first page of the file** being matched, or the two covers of
a review. Each candidate album has a **page ↗** link to its page on the site, to check before choosing. The page tells you when
a question waits: the tab title changes to "❓ bdnex: waiting for you", a banner with an **Answer** button shows on every view
and, if you press **Notify me** (browsers only allow notifications on HTTPS or localhost), a notification appears when the tab
is in the background. The same questions can be answered from a phone. Two tasks can not run unasked: `reset` only starts when the page can ask
you to confirm, and "Empty the trash" asks "Delete them for good?" (untick the box and it goes ahead, after the page's own
"cannot be taken back" confirmation). `init` has no preview: it downloads the album list (about 70 MB). The task `bootstrap` is `init --from` on the `bootstrap.tar.gz` next to the library file, if there is one (`bootstrap` in `GET /api/overview`): album pages and covers from a `bdnex export`, merged into the library; it waits for every other task. Reading apps get the library as an OPDS catalogue at `/opds` (see [Read on a tablet](opds.md)). Editing is on the page too (open an album, then **Edit**; the Settings view
edits the configuration); `stats --by`, `candidates`, `mark` and `aliases` stay on the command line. The list of earlier runs is kept in a small database of its own beside the library
(`<library>.tasks.sqlite`), with each run's output (and, for an import, what became of each file, as data: the Imports page reads that, not the printed lines), so it survives a restart; the Tasks page loads older runs as you scroll. Runs older than
`api.keep_tasks_days` (30) are removed, at the start of the server and once a day. A task that was running when the server stopped is listed
as "interrupted" (what it already did stays done: run it again to continue). With `watch.enabled` the server also runs an import of the sources by itself (see [Importing](importing.md#watching-the-sources-watchenabled)).
The import task can also be told to touch no file
(`--database-only`) or to leave files where they are (`--no-move`).

Changes are off until you turn them on, with `api.allow_changes: true` in the configuration or `--allow-changes` for one
run. When they are on:

- the **login** (password or token) is required for every change as soon as one is set, and `bdnex serve` refuses a network address without one;
- a change must carry an `X-Requested-With: bdnex` header and may not come from another site (the `Origin` must be the
  page's own address), so a web page you happen to visit cannot drive your local server;
- tasks are a fixed list with checked options: queries are plain terms (never flags), and folders must be inside your
  collection or your import sources;
- the page and the terminal can both be open. Looking is always safe, but run changes from one place at a time: only the
  page's own tasks are serialised, the command line takes no lock.

### A change while a task runs: the queue

A change of the library that a task could be working on (trashing files, deleting from the trash, hearts, confirming, unlinking, choosing an edition, marking a series complete, deciding a duplicate, linking, a wish, editing the ticked files) is **not refused** while a task runs: the answer is `{"queued": <job id>, ...}` and the change is done when its turn comes, in order, as an *operation* job (`GET /api/jobs/<id>`; its `result` is what the answer would have been, and a refusal that only shows at its turn, such as an album that was removed meanwhile, fails the job and says why in its `lines`). The page says so and, when the task has run it, how it went. Without a running task the change is done at once and nothing is `queued`.

A few routes still answer **409 "a task is running"** because they cannot wait: the forms for an album, many albums and marks (they give their problems in the answer), the settings and Paths (the running task reads the configuration file), Undo and Redo (a step that waits would take back another one) and the bulk decision of identical pairs. `test/api/test_queue.py` lists them with their reasons and fails when a new refusal is added without one.

## Options

| option | default | meaning |
| --- | --- | --- |
| `--host` | `api.host` (`127.0.0.1`) | address to listen on |
| `--port` | `api.port` (`8765`) | port |
| `--token` | `api.token` | require `Authorization: Bearer <token>` |
| `--password-env` | `BDNEX_PASSWORD` | the environment variable that holds the page's password (else `api.password`); the user name is `$BDNEX_USER` or `api.username` |
| `--allow-changes` | `api.allow_changes` (`false`) | let the page run tasks and answer reviews |

The server listens on this machine only. To reach it from another one (a phone, a NAS), give an address such as
`--host 0.0.0.0` **and a password or a token**: without one bdnex refuses to start, because the API shows your file
paths. With a **password** (`api.password`, or `BDNEX_PASSWORD` in the environment, with the user name `api.username`) the
page shows a **login form** (and a *Log out* line in the menu at the top right), which works on a phone and with a password manager. A successful login
sets a session cookie (HttpOnly, SameSite=Strict, Secure over HTTPS) that lasts `api.session_hours` (a week by default) when you tick **Remember me** on the login form (without it, the cookie goes when the browser closes and the session ends after 12 hours; a script that posts `/api/login` without `remember` gets the long one) and
ends at once when you log out; a restart of the server (or of the Docker container) does not: the sessions are kept, as hashes, in `<library>.sessions.json` beside the library (a volume in Docker; delete the file to log everybody out). Scripts send the same login as HTTP Basic
(`curl -u name:password`), the **token** (`Authorization: Bearer ...`), or an [API key](#api-keys); any of them is accepted when several are set.
Five wrong guesses from one place lock it out for five minutes (`429`, with `Retry-After`). Behind a reverse proxy set
`api.behind_proxy: true` so that the place is the client the proxy forwards: the **last** `X-Forwarded-For` address, the one
your proxy appended (the first ones are whatever the client chose to send); otherwise every visitor looks like the proxy and
one bad guesser would lock everybody out. Do not set it when the server is reachable directly: a visitor could then choose
its own address. The server also answers only to the **names it expects** in the `Host` header (a page of another site whose
name points at your machine, "DNS rebinding", would otherwise pass the same-site check): while it listens on `127.0.0.1` those
are `localhost`, `127.0.0.1` and `::1`; add the names you use with `api.allowed_hosts` (a list of names such as `bdnex.example.org`, your reverse
proxy's name; a pasted `https://…/` address is reduced to its name); a server that listens on other addresses answers to any name unless `api.allowed_hosts` lists them. The
schema and the interactive docs (`/openapi.json`, `/docs`, `/redoc`) need the same login as the rest. A body without a
`Content-Length` (chunked) is refused. Every answer carries `X-Frame-Options: DENY`, `nosniff` and a content security
policy (the page loads nothing from elsewhere), and a request body over 1 MB is refused.
`/healthz` needs no login and shows nothing of the library, for a container's health check. There is no encryption
(HTTP Basic sends the password as it is): put a reverse proxy with HTTPS in front of it if it leaves your home network.
To run it in a container, see [Docker](docker.md).

## API keys

A script, a reading app or a reverse proxy does not need your password: give it a key of its own, made on the **Settings** page (*API keys*), with a name,
the boxes of what it may do and, if you like, an end (30 days, 90 days, a year). The key is shown **once**, when it is made. **Revoke** stops one key at once
and leaves the others alone. *Reading app*, *Read only* and *Everything* tick the boxes for you.

| area | read | write |
| --- | --- | --- |
| **Reading apps (OPDS)** | `opds:read`: the catalogue at `/opds`, its covers, pages and downloads, and nothing else | |
| **Library** | `library:read`: albums, files, series, people, wishlist, duplicates, review, trash, history | `library:write`: edit, link, confirm, move files to the trash, undo |
| **Tasks and imports** | `tasks:read`: the tasks and their output, previews, the import folders, the backups there are | `tasks:write`: run them (import, write, move, convert, back up...) |
| **Settings** | `settings:read`: the options and path templates (never a password or a key) | `settings:write`: change them |
| **What cannot be undone** | | `delete:write`, beside the write box of the library or the tasks: delete from the trash for good, erase converted originals, restore or reset the library |
| **API keys** | | `keys:write`: see, make and revoke keys; it makes none that may do more than itself |

Writing brings reading of the same area. The web page needs *Library: read* at least; with fewer boxes, what the key may not see says so. A task run with
`tasks:write` may change the library (an import does), whatever the library's boxes say.

It is sent as `Authorization: Bearer bdnex_...`, or as the password of an app that only knows a user name and a password (any user name):

```
curl -H "Authorization: Bearer bdnex_..." http://192.168.1.20:8765/api/stats
```

- A key never opens more than the server does: without `api.allow_changes`, no key writes. A change still needs the `X-Requested-With: bdnex` header.
- Keys come beside a login, not instead of one: the server still needs `api.password` or `api.token` to be reached from the network, and with neither it lets
  everybody in, so it makes no key.
- The history (`/api/history`) names the key that made a change.
- Only a hash of each key is kept, in `<library>.api-keys.json` beside the library (a copy of that file opens nothing). Deleting the file and restarting the
  server revokes them all.
- To let a proxy that already checks who you are open the page with no second login, see [Docker](docker.md#one-login-only-authelia-authentik).

## Endpoints

JSON. The reading endpoints are `GET`; the ones that change something are marked and need `api.allow_changes`. `q` takes the same terms as [`bdnex ls`](queries.md)
(`series:nains year:2010..2015 ^genre:humour`, quote values with spaces).

| endpoint | returns |
| --- | --- |
| `/api/albums?q=&limit=&offset=` | albums matching `q`, paged (`limit` up to 1000, 100 by default): `count` is how many match in all, `items` one window (cut in the database, so a big library is not read to show 100 albums) |
| `GET /api/suggest?q=&scope=` | the search boxes' drop-down (`scope`, as for `/api/browse/files`, only what the Imports page lists in that window, or `trash` for what is in the trash, with a `files` list of file names too): up to 5 `series`, `albums` and `people` (`id`, `label`, `note`; an album the library holds no file of has `missing: true`) whose name looks like `q` (words in any order, letters in order, a typo forgiven; nothing under 2 letters). Answered from the names kept in memory, read again when the library changed (at most every 20 s): a few milliseconds a key |
| `/api/people?q=&limit=&offset=` | every credited name once (a name is one row of the library's `people` table), most albums first, with the number of albums by role, the other spellings (`also`) and `bedetheque_id` (the author's id on the site, `null` when no page named them) |
| `GET /api/categories` | the categories in use (`Manga`, `Comics`…), each with its number of albums, most used first; the Category box of the edit forms offers them |
| `GET /api/people/{id}/author` | one author for the author popup: what you have of them by role, the address of their page on the site, `can_read` (the library knows their id there) and, once their page was read (task `author-read`, `{"command": "author-read", "preview": false, "person": 12}`, on the site's lane, `"refresh": true` asks again), `page` (born, activity) and every `series` of their bibliography with its `state` (`complete`, `missing`, `unread`, `absent`), `owned`, `missing`, `library_id`, and a `summary`; 404 for an unknown person. An album's JSON has `people`: the id of each credited name, to open this. A one-shot you have (an album with no volume number has no series row in the library) counts as `complete` through the series link of its stored page |
| `GET /api/people/{id}/author/series/{site id}` | the volumes of one series of that author's page, each with `owned`, `wanted`, `album_id`, `url`: from the series page when it was read (task `author-read` with `"series": <site id>`), else `volumes` is `null`; 404 for a series not on the author's page |
| `POST /api/people/rename` `{id, name}` | **change**: another name for a person; the old one is remembered; a name already taken makes the two one person. One undoable step; waits behind a running task (`{"queued": job}`) |
| `POST /api/people/merge` `{keep_id, ids}` | **change**: make `ids` the person `keep_id` (their credits become his, their names his other spellings). One undoable step; waits behind a running task |
| `POST /api/people/split` `{id, names}` | **change**: one person who is really several becomes the people `names` (2 or more; each gets every credit, a name already a person is that person); his name is remembered as standing for all of them (`person_splits`). One undoable step; waits behind a running task |
| `GET /api/people/joined?name=…` | for names typed in a form: which look like two people written with a comma (`Moebius, Giraud`: nobody's, and each part is a person), with who they would be |
| `/api/albums/{id}` | one album with its credits, genres, files and your `marks` (the album's, and each file's). Each file has a `row`: what the Library's list and card say of it (`favorite`, `read`, `link`, `score`, `cover`, `editions`...) |
| `POST /api/albums/{id}/edit` | **change (a preview is not):** edit an album's fields by hand: `{"preview": true, "fields": {"title": "…", "credits": {"Writer": ["A"]}}}`; answers `changes` (as `bdnex edit -n` prints them) and, when stored, the new album. A bad value is `400` with the reason. `"only_file": FILE_ID` : when other files share the album, that file gets an album of its own (a copy) first, so only it changes (three files of one site page can be volumes 1, 2, 3) |
| `POST /api/edit` | **change (a preview is not):** `{"q": "series:nains", "set": ["publisher=Soleil"], "preview": true}`, as `bdnex edit QUERY --set`; at most 2000 albums, never an empty query |
| `/api/albums/{id}/cover?width=` | the album's saved cover image (404 when none was downloaded yet). With `width` (60 to 800) a small kept picture: 200 px for a tile, 400 px for the album's window (made once, in `cover.dir/thumbs/`; a cover already that small, or any other width, gets the cover itself) |
| `/api/files?q=&limit=&offset=` | files matching `q` (the `--files` terms), with their absolute paths |
| `/api/series?name=&missing=true` | series, what you own, and the albums you lack when the series page is known. Also `genre=`, `year=` (of the albums you have of it), `sort=name\|missing\|owned\|complete\|year\|rating`, `desc=true`, and `without=integrale,hs,other` (those are not counted, nor missing; `other` is luxury and limited printings, box sets, book-club editions, magazines, art books and the like) |
| `/api/missing?name=&specials=&new=&how=` | the shopping list, as `bdnex missing`: the albums of your series you have no file for (`items`: series, volume, title, `url`, `wanted`), how many `series` they are from, and `unknown`, the series with no album list yet. `specials=true` adds the albums with no volume number, `new=60` keeps what appeared in the last 60 days, `how=list\|markdown\|csv` answers the list as `text` instead |
| `/api/trash` | files waiting in the trash, with `size` (bytes they take) and `free` (bytes left on that disk) |
| `/api/trash/search?q=` | the `ids` of the entries of the trash that a search finds, in the language of `bdnex ls` (a file that never had an album is found by its name) |
| `GET /api/wishlist?q=&genre=&year=&kind=&origin=&rating=&rating_on=&sort=&desc=&limit=&offset=` | the albums you want and have no file for (`bdnex wish`): `rating`, `votes` and `weighted` (see *the weighted rating* below; `sort=rating` or `weighted`, albums nobody rated last; `rating=3|3.5|4|4.5` for at least that many stars on the number `rating_on` names, `none` for the unrated), label, series, volume, year, publisher, `authors`, `genres`, address, the day wished, `read` (their page was read), `has_cover`. `q`: words of the title, series, authors or publisher; `kind`: `series` or `oneshot`; `sort`: `added` (default), `title`, `series`, `year`, `authors`, `publisher` (`desc` flips it); `limit` (at most 500) and `offset` page the sorted, filtered list. Also `total` (the wishlist), `count` (after the filters), `unread`, and `genres` / `years` with their counts for the filters |
| `POST /api/wishlist` | **change:** `{"albums": ["245127", "https://…-245127.html"], "fetch": true, "origins": {"245127": "Manga"}}` (`origins`: what a Top 5 page said of each album, Franco-Belge, Manga or Comics; kept as the `origin` mark, listed by `origin=`): wish for albums (offline: the record comes from the album list); answers `added`, `messages` (an album you already have is refused with its reason) and `job` (the `wish-fetch` task that reads their pages; with it a `wish-covers` task downloads their covers, in its own queue, beside it) |
| `POST /api/series/{id}/complete` | **change:** `{"complete": true}` says you are done with the series (nothing is missing from it, whatever the site lists), `false` takes it back; `/api/series` and `/api/series/{id}` say `complete` |
| `POST /api/favorites` | **change:** `{"file_ids": [1, 2], "favorite": true}`: the heart on several files, one step for Undo (a file that does not exist changes none) |
| `POST /api/files/{id}/favorite` | **change:** `{"favorite": true}` puts the heart (the file mark `favorite`) on a file, `false` takes it off; the Library's files and a file's card say `favorite`, and the filter is `Favorite:yes` |
| `GET /api/imports` | the folder watch and the import folders: `watch` (`enabled`, `interval`, `settle`, `stage`, `last_at`, `next_at`), `sources`, `counts` and `files` of what is left in them (`new`, `changing`: still being copied, `skipped`, `duplicate`, `failed` and `corrupted`: rejected, with the reason in `problem`; how many are `imported`, of which `clearable`), `unsorted` (the holding folder and how many files wait in it: the list is the Library's, `#/imports` with `scope=to check`), the latest `runs` of the watch (`outcomes`, `seconds`, `progress` while one runs) |
| `GET /api/imports/run/{id}` | what one run did, file by file: `items` (`name`, `outcome`, `album`, `score`, `why`) and `problems` (the lines of its output that say what went wrong) |
| `POST /api/imports/look` | **change:** import from the folders now: starts the task the watch starts (it waits behind a running one); answers `started`, `job` and, when nothing started, a `reason` |
| `GET /api/imports/compare?path=` | a file of an import folder next to the library files it may duplicate (the identical bytes, its album, the closest names): format, size, pages, sharpness, which one looks better and why. Reads the whole file |
| `GET /api/imports/cover?path=&width=` | the first page of a file of an import folder, as a small picture |
| `GET /api/imports/history?q=` | what the imports did with files, newest first, from the import log: outcome, score, album and the reason; `q` is part of a file name |
| `POST /api/imports/trash` | **change:** body `{paths}`: move to the trash the files of the import folders that an import found in the library already (restorable from the Trash page); a copy-only source, a file not in that state and a missing file are left and named While a task runs it waits its turn behind it: the answer has `queued` (the job) and the result (`trashed`, `left`) is the job's. |
| `POST /api/wishlist/remove` | **change:** `{"album_ids": [1, 2]}`: take several wishes back, one step for Undo |
| `POST /api/bdgest/preview` | **reaches the site (unless the page is kept):** `{"kind": "month", "year": 2026, "month": 9}`, `{"kind": "year", "year": 2026, "origin": 0}` or `{"kind": "address", "url": "…"}`, with `refresh` to ask the site again: the albums of a bdgest.com Top 5 as lists (`readers`, `readers-manga`…, `editorial`, `year`), each album marked `new`, `wished` or `owned`. Only the two Top 5 pages are ever read; the page is kept compressed in the library (`source_cache`, kind `bdgest_top`) and read again offline |
| `GET /api/bdgest/cover?url=&width=` | a cover thumbnail of a Top 5 page (`https://www.bedetheque.com/cache/thb_couv/…` only), fetched once and kept in `cover.dir` |
| `DELETE /api/wishlist/{album_id}` | **change:** take a wish back (404 when the album is not wished for) |
| `/api/stats?q=` | what `bdnex stats --json` prints: albums (read or only matched), files (linked, damaged, flagged, by format), stored pages; `q` limits it to a query. **Breaking:** the old flat counts are gone (`/api/overview` has the front page's) |
| `/api/fields` | the fields a query can use, each with its kind and a line of help (`bdnex ls --fields`) |
| `/api/health` | version, schema, whether a token or a login is required |
| `/api/overview` | the counts and state the front page shows, the running tasks (`running`: id, label, last line, and `progress` such as `12/38` when the task counts its files), whether changes are allowed, and `album_list` (the albums of the downloaded list: 0 until `init` ran; the first-run window reads it) |
| `GET /api/browse/files?virtual=true` | the same files as they will be after `bdnex move`: in the order of their new paths, each with `dest` (the new path, or `dest_why`), `now` and `moving`, plus how many are `moving` and how many are `unplaced`. After a change of the library the last answer is given at once with `updating: true` while the new one is worked out: ask again. Changes nothing |
| `GET /api/browse/tree?scope=last 7 days` | the folders and counts of the files of that window only (the same `scope` as `/api/browse/files`), with or without `virtual=true` |
| `GET /api/browse/tree?virtual=true` | the folders as they will be after `bdnex move`. With `virtual=true`, a `folder` of `/api/browse/files` and `/api/browse/ids` is one of these: the files that will land in it |
||||||| 2ff0f63
| `/api/collection` | the collection folder, for the first run: `path`, `exists`, `comics` (how many CBZ, CBR and PDF files are under it) and `config` (the file that sets it) |
| `/api/series/{id}` | one series, volume by volume: owned or missing, with each album's `rating` and `votes` |
| *the weighted rating* | the site's rating pulled toward the mean of your library's ratings, the more so the fewer votes it rests on (`(votes × rating + 10 × mean) / (votes + 10)`; a 5.0 from two votes is under a 4.6 from three hundred; with no vote count read, the site's rating is kept): `weighted` next to `rating` on the same rows, on `/api/albums/{id}`, on each volume of `/api/series/{id}` and, as the mean of its albums' weighted ratings, on each series. `sort=weighted` in `/api/browse/files` and `/api/series`, and `weighted:` in a search. The page shows it by default; the little box next to the ★ of the Library table (and by the series sort) switches to the site's own number, kept in the browser |
| *the star rating* | the source's score (out of 5) and the votes it rests on: `rating` and `votes` on every row of `/api/browse/files`, on `album` in `/api/browse/file/{id}`, and on each volume of `/api/series/{id}`. A series in `/api/series` has `rating` (the mean of the ratings of its albums in the library, each counted once), `rated` (how many) and `votes` |
| `/api/files/{id}/cover?width=` | the first page of a file, as a small picture (`width` 60 to 800, 320 by default; the icon views ask for the size they draw) |
| `/api/files/{id}/page/{n}?width=` | page `n` (from 1) of a file, as a picture at most `width` pixels wide (100 to 1600); `X-Page-Count` says how many pages it has |
| `/api/files/{id}/download` | the file itself, as it is on the disk, as an attachment named like the file (nothing is converted or written; 404 when the file is not on the disk). The Library card and the album popup have a download icon |
| `/api/review` | the matches waiting for a look |
| `/api/browse/tree` | the folders of the collection, nested, each with `total`, `confirmed`, `issues` (red), `medium` (orange) and a `status` (`done` green, `auto` cyan, `medium` orange, `problem` red); a folder with very many children comes in groups by first letter |
| `/api/browse/tree` (to check) | each folder also has `check` (why it is to check by hand: more than one series name, more than one destination folder, series and one-shots mixed; else empty), `fine`, `below_check`, and for a folder to check `series` and `dests`; the root has `to_check` (folders not marked fine) and `checking` (true while the destinations are worked out in the background, about two seconds on a big library: ask again). `/api/overview` has `to_check` too (`null` until it is known) |
| `POST /api/version-labels`, `POST /api/version-labels/forget` | **change:** `{"name": "Autres couleurs"}` remembers a name for *another version of this album* (kept in the library's `meta`; offered next time in the forms and on the Duplicates page; `added` is false when it was known) / stops offering a remembered one (the names of `duplicates.version_labels` are changed in the settings). `version_labels` (all the names) and `version_labels_remembered` come with `/api/browse/bulk/form` and `/api/dupes` |
| `POST /api/browse/folder-fine` | **change:** `{"folder": "Series/Fell", "fine": true}` says a marked folder is fine as it is (stored in the library's `meta`); `false` looks at it again |
| `/api/browse/facets?group=&q=` | the filters of the library browser: groups (Colour, Link, Review, Other, Added, Quality, Size, Kind, Status, Category, Collection, Genre, Author, Series, Publisher, Format, Language) with the number of files for each value; a long group lists its biggest values, `group` and `q` narrow one |
| `/api/browse/files?folder=&facet=&sort=&desc=&limit=&offset=` | the files of a selection (`sort=` one of `file album link score review colour rating added`…, `added` being when the file came into the library; `desc=true` the other way, files with no value last): `folder` (a stored folder, repeat it) and `facet=Group:value` (repeat it; a size is any range in MB: `Size:under 25 MB`, `Size:30 to 80 MB`, `Size:500 MB and more`). Folders are alternatives, the values of one group are alternatives, groups go together. Each file has its album, `link`, `score`, the `level` colour (`green` `cyan` `orange` `red`), what you decided (`review`) and where a move would put it (`dest`) |
| `/api/browse/find?q=&limit=` | find files by a few letters, as fzf does (`gun t3`): the best matches with their folder, album and colour, and `folders` (every folder that holds a match, for the tree) |
| `/api/browse/file/{id}` | what one file says (its tags, its pages) next to what its album says: the details of the Library view's card; `same_album` is what the file is linked to: its album, every file of that album (this one marked `current`, the main file first, each with `file_id` and `folder` to open it), what the album is a version of (`version_of`) and its own `versions`, each with its files |
| `/api/browse/ids?folder=&facet=` | the ids of every file of a selection (to tick them all), at most 2000 |
| `/api/browse/bulk/form` | **POST** `{file_ids}`: what the edit form shows for these files: for each field the value they share (`null`: they differ), their kind, the number of each file, whether some albums come from the site (so a field can be put back) |
| `/api/browse/bulk` | **Change.** While a task runs it answers `{"queued": job}` and is done when its turn comes (the job's `result` is the answer below); a form that would be refused (a bad value) is refused at once with 400, queued or not. **POST** `{file_ids, values, kind, volumes, specials, restore, mark, version}`: `mark` left out confirms the matches only when the form says which album the files are (series, title, volume, kind); files with no album are left alone (`skipped`); `version` (`Noir et blanc`, `Dossier`…, see `version_labels` in `/api/browse/bulk/form`) makes each file another version of its album (`versions`, `version_failed`). Also: set what the form changed on every file, (`values`: only the changed fields, an empty text clears; `kind` `series` or `oneshot`; `volumes` and `specials` by file id; `restore`: fields to put back to the site's value; `mark`: also confirm the files). Everything is checked first: one refused value writes nothing (400, with why) |
| `/api/browse/decide` | **Change.** While a task runs it answers `{"queued": job}` and is done when its turn comes (the job's `result` has `done`). **POST** `{file_ids, action}`: confirm (`keep`) or `unlink` every ticked file |
| `/api/browse/trash` | **Change.** **POST** `{file_ids}`: move every ticked file to the trash (restorable from the Trash page; the Library's *Actions → Move to the trash*). A file of a copy-only source or not on the disk is left and named: `{trashed, left, left_count}`. Refused (409) while a task runs |
| `/api/files/{id}/komga` | the page of this file's book in Komga (`state: found`, `url`), paired by file name and size as `komga show` does; or why there is none: `not_configured` (put `komga.url` and `komga.api_key`), `none` (Komga does not have it, or several look alike), `error` (Komga unreachable, login refused). The list of Komga's books is kept 5 minutes |
| `/api/komga/status` | is the list of Komga's books ready? `state`: `not_configured`, `loading` (being read in the background), `ready` (`books`, `age`) or `error` (`message`). Calling it starts the reading; the server also starts it at start-up. A file's `/komga` answers `loading` until it is ready |
| `GET /api/paths` | the templates (`series`, `oneshot`) and `rules` in use, with the `variables` and `functions` a template may use |
| `POST /api/paths/preview` | `{series, oneshot, rules: [{match: [...], template}]}`: checks them like the configuration does (`errors`, each with where) and shows where every file would go: `moves`, `stays`, `unplaced`, `folders` (with examples), `no_category`. Offline: nothing is written or moved |
| `POST /api/paths` | **Change.** The same body: writes `paths.series`, `paths.oneshot` and `paths.rules` into the configuration file (checked as a whole, the old file kept as `.bak`) and applies them now |
| `/api/albumlist/search?q=&limit=` | search the album list offline (words in any order or a whole file name; typos and missing articles forgiven): `items` with `label`, `url`, `volume`, `score`. The list is loaded once (a few seconds); 409 until `bdnex init` has downloaded it |
| `/api/browse/candidates?file_id=&limit=` | the albums one file could be, best first, with the evidence of each score (what `bdnex candidates` lists) |
| `/api/browse/sources` | where an album can come from: `items` (`name`, `title`, `search`: it can be searched, `help`, `missing`: what has to be set up first), Bédéthèque first, then Comic Vine, the BnF, bdtheque.com and your [plugins](../dev/plugins.md); `covers`: who can look at a cover (`name`, `title`, `sends`: who gets the picture, `missing`); `problems`: the plugins that did not load, and why |
| `/api/browse/sources/search?source=&q=` | **Reaches the site:** search one of them by words (Comic Vine: its series, one request, cached; Bédéthèque's is `/api/albumlist/search`): `items` with `label`, `url` (for `/api/browse/link/plan`), `about`, `type` (`series` or `album`). 404 when it has no search, 409 with the sentence to follow when it failed (`comicvine.api_key` is not set...) |
| `/api/browse/cover/read` | **Change (it sends a picture, and may cost money).** **POST** `{file_id, service, with_name}`: one of the `covers` of `/api/browse/sources` (`ocr`: this computer, nothing leaves; `openai`, `claude`; a plugin) looks at the first page of one file. `words` to search, `fields` (`value`, `printed`: the words it was read from, `agrees`: read twice), `items` (pages it found), `cost` in dollars. Nothing is linked or written |
| `/api/browse/link/plan` | **Reaches the site.** **POST** `{file_ids, text, as_series}`: what an album number or address, a series page address (each file gets the album with its volume number), a bdtheque.com series page, a Comic Vine issue or volume, or (`as_series`) the series of an album stands for, and the album each file would get. Nothing is linked. Reading a series page fetches and stores it, and Comic Vine counts against its hourly limit, so it is a change like any that reaches the site |
| `GET /api/update` | `{enabled, current, newer, releases}`: the latest GitHub release when it is newer than this bdnex (`newer`: `{version, url}`, else null) and the last few releases, newest first (`releases`: `{version, url, date, notes, newer, current}`; the page lists them in a popup when the version is clicked). Looks at most every hour, one plain request that sends nothing about you; `api.check_updates: false` turns it off (`enabled: false`, no request) |
| `GET /api/undo`, `POST /api/undo`, `POST /api/redo` | the step Undo would take back and the one Redo would do again (`undo`, `redo`: `{id, label, at}` or null; also in `/api/overview`). **Change** (the POSTs): take back / do again the last edit of the library (never a comic file); 409 when a task runs or something else changed those rows since, 404 when there is nothing |
| `/api/browse/link/apply` | **Change.** While a task runs it answers `{"queued": job}` and is done when its turn comes (the job's `result` has `linked`, `messages`, `job`). **POST** `{source, links: [{file_id, target}], fetch}`: link the files to the albums of a plan (`source` `bedetheque`, `comicvine`, `bnf`, `bdtheque` or a plugin's). The links are written at once from what the plan knows; with `fetch` a task (`import --fetch`) reads the pages of the new Bédéthèque albums afterwards (`job` in the answer) |
| `/api/review/batch` | the next files to check, as `bdnex` shows them: `size`, `q` (the `ls --files` query), `unmatched`, `all`, `again`; each item has `kind` (`wrong`, `unconfirmed`, `unmatched`, `ok`), `why`, `facts`, `cover`, `previous`; `total` is how many there are in all |
| `POST /api/review/{file_id}/decide` | **change:** `{"action": "keep"}`, `"unlink"` or `"leave"` for any file of a batch (flagged or not); the file is marked `checked`, so the next batch leaves it out |
| `POST /api/review/{file_id}` | **change:** `{"action": "keep"}` or `{"action": "unlink"}`; `{"action": "album", "album": "245127"}` uses that album (its number or page address; the `apply-album` task, answered with `job`); `{"action": "rematch", "interactive": true}` starts the `rematch` task, which asks which album. Neither task ever moves a file |
| `/api/candidates?q=&low=&per_file=&limit=&offset=&cover=` | the albums each file could be, with where each score comes from, what for and against each candidate says, and (`cover=true`, needs OpenCV) how much its cover looks like the file's: what `bdnex candidates --json` prints, a window of `limit` files at a time (`cover` makes a request per candidate whose cover is not saved: keep `limit` small) |
| `POST /api/marks` | **change (a preview is not):** `{"q": "series:nains", "set": {"checked": "keep"}, "remove": ["old"], "albums": false, "preview": true}`, as `bdnex mark`; find them with `attr:checked` in any query |
| `/api/history?limit=&offset=` | what the page and the API changed, newest first: when, who (`login@address`), the call and what it did. A preview, a refused or a failed call is not in it. Kept in `<library>.changes.jsonl` (the last 2000) |
| `GET /api/dupes?state=open\|resolved\|all&why=&editions=&album=&folder=&facet=&q=&scope=&offset=&limit=` | the Duplicates page: groups of files that look like one book (identical bytes, one album, a similar first page, a spare version next to its main file, or a spare file with no main file), merged when they share a file, each with `common` (series, title, volume), `relation`, `suggest` (the file to keep: `file_id`, `reason`, and `close` when the best two are about as good) and, per file, `score` (`total` out of 100 with its `parts`, or `out`: why the file is not in the running), `advice` (what *Use the suggestion* answers: `keep`, `trash`, `spare`, or `null` when a person has to say), `where`, `dest` (where `move` would put it), size, pages, `dpi` and `quality`, `damaged`. `common` also has `authors`, `publisher`; each file has `album` (what its album says) and `says` (what its own tags say: Series, Title, Number, Year, Publisher, Writer) to check a match. `counts` (open, resolved), `covers_scanned` (no hash is stored until the *Scan covers* task has run); `editions=true` also lists files that are different editions of one album (two books: not listed by default); `folder`, `facet`, `q`, `scope` (as for `/api/browse/files`) keep only the groups with a file of that Library view |
| `GET /api/dupes/group?key=` | one group as it is now (`item`), or `item: null` when its files are not a group any more (a file was linked to another album, edited, trashed): the page takes the card away |
| `POST /api/dupes/resolve` | **change:** `{"key": "2-28", "choices": [{"file_id": 2, "action": "keep"}, {"file_id": 28, "action": "trash"}]}`; `action` is `keep` (the main file), `spare`, `version` (with `note`), `trash` (restorable) or `unlink` (the file stays on the disk and leaves its album; `unlinked` in the answer). Every file needs an answer, one file stays, one main file per album: checked first, `400` with the reason and nothing changed. One undo step (a trashed file is restored from the Trash page) |
| `POST /api/dupes/dismiss`, `POST /api/dupes/reopen` | **change:** `{"key", "how": "not a duplicate"\|"kept as they are"}` remembers the group as decided without touching the files; `/reopen` lists it again |
| `GET /api/dupes/ai` | the AI on the duplicates: `off` (why it cannot be asked), `prompt`, `rules`, `to_ask` and `cost` (about, in dollars), `yours` (how many groups are left to you, by reason), `ready` (its answers that wait for your yes: `key`, `title`, `keep`, `trash`, `why`). Nothing is sent; the task `duplicates-ai` asks |
| `POST /api/dupes/ai/apply` | **change:** `{"keys": [...]}` does what `ready` says for these groups; one whose files changed since is refused and named in `failed` |
| `POST /api/dupes/identical` | **change (a preview is not):** `{"preview": true}` says how many groups of identical copies under one album would keep the suggested file and trash the others; `{"preview": false}` does it |
| `/api/duplicates`, `/api/check?matches=true` | what `bdnex duplicates` and `bdnex check` report; `only=files` (one of `/api/check/groups`) runs one group of checks, which is what the Health page does (the one that reads every file takes a while); `matches=true` also weighs every match against its album page (`bdnex check --matches`: slower; each doubtful one comes as a record in `matches`) |
| `/api/config` | the settings that matter to the page (no token, no fetcher address) |
| `/api/jobs/available`, `/api/jobs?before=&limit=`, `/api/jobs/{id}?after=` | the tasks you can start; the runs, newest first (`more` says older ones are left: ask again with `before` = the lowest number you got); one run with its output from line `after` |
| `POST /api/jobs` | start a task: `{"command": "move", "preview": true, "query": ["series:nains"]}` (while another runs: 409, or `"queue": true` to wait its turn, status `queued`; the page always does); `"interactive": true` lets a real run ask its questions; `move` also takes `"copy_files": true` (a copy) and `"as_is": true` (only put the files in place: no tags, no conversion, nothing rebuilt); `import` takes `steps`, `auto` and `files`; `match-again` (the Library's **Match the ticked again**: `{"command": "match-again", "query": ["fileid:3,7"], "preview": false}`) runs `import --force --database-only --auto=all` on those files, except the ones you confirmed or whose album you chose. A preview needs no permission; `"preview": false` is a **change** |
| `POST /api/jobs` with `matches` or `quality` | `bdnex check --matches` (the preview lists the doubtful matches; a real run, `--fix`, flags them for review) and `bdnex check --quality` (the dpi of the files that have none; `"again": true` measures them all; no preview). Both take `query` |
| `POST /api/jobs` with `review-ai` | `bdnex review --ai`: [the AI](checking-matches.md#let-an-ai-do-the-first-look) looks at the files nobody confirmed, within the switches of the `ai` section. The preview says how many files and about what it costs, and sends nothing. Takes `query`, `kinds` (`none`, `red`, `orange`, `cyan`), `"again": true` (also the files it was asked about before) and `"dry_run": true` (with `"preview": false`: the AI is asked and paid, its answers shown and kept, no match changed) and `"apply": true` (do what the dry runs said, asking and paying nothing). With `ai.after_import` the server starts it by itself after a `watch` run, on the files that run brought |
| `GET /api/ai/count?q=series:nains` | how many files the AI would look at, by kind (`none`, `red`, `orange`, `cyan`: the ones the switches allow): `files`, `answered` (by a dry run: free) and about what the others `cost` in dollars. `q` once for each term, none for the whole library; `again=true` counts the ones it already checked too. `hundred`: about what 100 files cost. Nothing is sent |
| `GET /api/files/{file_id}/suggestion/cover`, `POST /api/files/{file_id}/suggestion/dismiss` | the cover of the album the AI suggests for a file it linked to nothing (`suggestion` in `GET /api/browse/file/{file_id}`), fetched once and kept; and **change:** forget the suggestion. To accept it, link the file with `POST /api/browse/link/apply` |
| `GET /api/ai/export` | what the AI decided on each file and what you made of it since, as one file to download ([to improve its search](checking-matches.md#let-an-ai-do-the-first-look)): names of files and of albums, no path, no picture, no key |
| `GET /api/backups` | the copies of the library file kept in `backups/` (`name`, `size`, `at`; newest first), the folder, `enabled`, `every_hours`, `keep_days` and `error` (the last try's, if it failed). The page's menu at the top right shows the last one; its *Back up the library now* is the `backup` task (`POST /api/jobs` with `{"command": "backup", "preview": false}`: it writes a file, so it needs `api.allow_changes` like the other tasks). *Restore this copy* is the `restore` task (`{"command": "restore", "backup": "<name>", "preview": false}`): the library as it is now is copied first, and it runs alone, after every other task |
| `GET /api/keys` | the [API keys](#api-keys): `items` (`id`, `name`, `rights`, `hint` the last 4 characters, `created`, `expires`, `used`, `expired`), never a key itself, and `areas`, the rights there are. Needs a login or `keys:write` |
| `POST /api/keys` | **change:** `{"name": "tablet", "rights": ["opds:read"], "days": 90}` (no `days`: no end) makes a key; `key` in the answer is the only time it is shown. 409 when the server has no login |
| `DELETE /api/keys/{id}` | **change:** revoke a key, at once |
| `GET /api/settings`, `POST /api/settings` | every option with its kind, default and help (no token, password or fetcher address; `ai.api_key` can be set, and only `"set": true` is ever answered); **change (a preview is not):** `{"changes": {"write.pdf": "tag"}, "preview": true}`. The whole file is validated before it is written, the previous one is kept as `.bak`, comments stay, and the running server follows at once (except `api.*`: restart) |
| `GET /api/files/{id}/editions` | the editions of the file's album (the original and its reprints), each with its facts and cover, the cover's score against the file's first page, the edition the cover clearly looks like (`suggestion`), the one chosen, and how many covers are not downloaded (`missing`) |
| `GET /api/albums/{id}/editions/{edition}/cover?width=` | the cover of one edition, once downloaded (404 before); `width` as for the album's cover |
| `POST /api/files/{id}/editions/covers` | **reaches the site:** download, as a task in the background, the covers of the album's editions that are not on disk; `{"queued": job id or null, "missing": n}` |
| `POST /api/files/{id}/edition` | **change:** `{"edition": "41070"}` says which edition the file is (`null`: not chosen); 409 for an edition the album does not have. One step for undo |
| `POST /api/files/{id}/edition/auto` | **change:** choose the edition the file's cover clearly looks like; 409 when none stands out |
| `POST /api/albums/{id}/editions/auto` | **change:** the same for every file of the album (`{"chosen": [...], "left": [names]}`), one step for undo |
| `POST /api/files/{id}/spare`, `POST /api/files/{id}/unlink`, `POST /api/files/{id}/trash` | **change:** mark a file as a spare version (`{"spare": true}`), forget its album, or move it to the trash (restorable). Never for a file under a copy-only source |
| `/api/jobs/{id}/events?after=` | the task's output as server-sent events (`text/event-stream`): a `line` event per output line, `question` when it waits for an answer, `end` with the status when it is over. The page polls instead; this is for scripts and other pages |
| `/api/jobs/{id}/image` | the picture shown with the question the task is waiting on (404 when there is none); `GET /api/overview` has `waiting` (the task, its question) |
| `POST /api/jobs/{id}/answer` | **change:** answer the question a task is waiting on: `{"question": 3, "choice": 0}` (`choices` for a list, `text` for a typed value). The question, with its answers, is in `GET /api/jobs/{id}` as `question` |
| `POST /api/jobs/{id}/cancel` | **change:** ask a running task to stop |

A bad query answers `400` with the reason. Reading opens the database read-only, so looking cannot damage it and can
happen while an import runs. After upgrading bdnex, run any other command once so the library is migrated: the
server reports `503` instead of migrating it itself.

## Examples

```bash
curl 'http://127.0.0.1:8765/api/albums?q=series:nains'
curl -H 'Authorization: Bearer s3cret' 'http://nas:8765/api/series?missing=true'
```

Find an album's number (`id`), then read the album itself (credits, genres, its files, and its editions when the page lists several):

```bash
curl 'http://127.0.0.1:8765/api/albums?q=gunnm'            # "items": [{"id": 16976, "title": "L'ange rouillé", ...}]
curl 'http://127.0.0.1:8765/api/albums/16976'              # that album in full
curl 'http://127.0.0.1:8765/api/files?q=id:16976'          # its files, with their own numbers (`file_id`)
```

The list gives each album a few fields; the single album has the rest. In a browser the same addresses show the JSON (on a server with a login, log in on the page first). The album's popup on the page has an address too, `#/albums/16976`, that you can bookmark or send.

A script that lists what is missing from each series:

```python
import requests

api = "http://127.0.0.1:8765/api"
headers = {"Authorization": "Bearer s3cret"}  # only when api.token is set
for series in requests.get(f"{api}/series", params={"missing": "true"}, headers=headers).json()["items"]:
    print(series["name"], f"{series['owned']}/{series['known']}")
    for album in series["missing"]:
        print("   ", album["title"], album["url"])
```

A script with an [API key](#api-keys), given in the environment (`BDNEX_KEY=bdnex_... python example.py`). Reading needs the box *Library: Read*; the heart needs
*Library: Write*, and `api.allow_changes` on the server:

```python
import os
import requests

URL = "http://192.168.1.20:8765"  # the address you open bdnex at

bdnex = requests.Session()
bdnex.headers["Authorization"] = f"Bearer {os.environ['BDNEX_KEY']}"
bdnex.headers["X-Requested-With"] = "bdnex"  # needed for every change


def call(method, path, **options):
    answer = bdnex.request(method, URL + path, timeout=30, **options)
    if not answer.ok:
        raise SystemExit(f"{answer.status_code}: {answer.text}")  # says which box is missing
    return answer.json()


# Read (box "Library: Read"): the first 5 files of a search
found = call("GET", "/api/files", params={"q": "series:nains", "limit": 5})
print(found["count"], "files found")
for file in found["items"]:
    print(file["file_id"], file["path"])

# Write (box "Library: Write"): put the heart on the first one (Undo takes it back)
if found["items"]:
    print(call("POST", f"/api/files/{found['items'][0]['file_id']}/favorite", json={"favorite": True}))
```

To send the metadata to a Komga server, use [`bdnex komga push`](komga.md). To do it yourself, read `/api/files` for the paths and the album each belongs to
(`album_id`), then call Komga's own API for the books. The bdnex side is one request:

```bash
curl 'http://127.0.0.1:8765/api/files?q=series:nains&limit=1000'
```
| `POST /api/trash/delete` | **change:** body `{ids}`: delete for good the ticked entries of the trash; a record that points outside the trash is only forgotten, a file that cannot be deleted keeps its record |
