# Plan: import one album at a time, several at once

Status: **a plan, not code.** The cover vote, the text model and the per-endpoint page pace are in `main` now. Nothing here changes how `import`
behaves until the last step, and that step is a measured, reversible switch.

## The problem

`import` works in **phases over the whole run**: match every file, vote on the undecided ones by cover, read every album page, then download and
compare every cover. On a run of a few thousand files this has costs that are not only about speed:

- **Nothing is finished until everything is.** A file matched in minute 1 has no page, no cover and no confirmation until the last phase, hours
  later. An interruption leaves a library of half-done files.
- **No honest progress.** Each phase has its own counter and its own estimate.
- **Late discovery.** A problem with an album (the page cannot be read, the cover is another book's) shows up in a later phase, long after the file
  was matched, so the files that need a person are found last.
- **Idle time.** While a phase waits for its requests, the others do nothing: the pages (through the fetch endpoints) and the covers (from your own
  address) are different pacing domains, and today they never run together.

## The idea

Make the **unit of work one file on its way to a finished state**, keep a few of them in flight at once, each at its own stage:

```
 match -> (cover vote, only if undecided) -> album page -> cover save + compare -> confirm -> done
```

A finished file is complete in the library: linked, page read, cover kept, confirmed or flagged. Progress is "file N of M, about H hours left",
measured on finished files.

**For runs that never ask** (`--auto=all`, unattended, the folder watch, the web page's tasks). A run that asks you questions works on one file at a
time, with Back, and stays as it is.

## The request scheduler (the first piece)

The threads of a unit never wait for politeness. They say *"I need this page"* or *"I need this cover"* and wait for the answer. One **scheduler per
kind of request** owns the queue and decides which endpoint serves the next one and when, from each endpoint's own pause:

- **Pages**: the fetch endpoints (`fetch.endpoint`). An endpoint takes one request at a time and rests `fetch.delay` after each; a request takes the
  free endpoint that rested longest. This already exists, inside `flaresolverr_fetch` (`_acquire` / `_release`); it becomes a scheduler of its own.
- **Covers**: plain requests from this machine, no endpoint. One *host pace* shared by every thread, so that several albums in flight do not
  multiply the requests to the image host. Today each cover request sleeps its own random 3 to 10 s in its own thread, and the vote may have six at
  once: that is the part that does not scale to a window.

The window of units in flight **follows the number of fetch endpoints** in the configuration (three endpoints, three units), never a fixed number.

## What stays as it is

- **Only the main thread touches SQLite.** Workers and threads return data; the main thread writes it. No new writer of the library file, no
  connection across a fork (`CLAUDE.md`, Concurrency; the library was once damaged by a bug of SQLite itself in write-ahead-log mode with several
  connections: fewer connections is the safe direction).
- **The decisions.** Matching, `_doubts`, the cover vote and `confirm.judge` are used as they are. Only *when* they run changes.
- **The journal.** An interrupt rolls back the write in flight and keeps the finished files; a file linked without its page is a valid state
  (`PARTIAL`, `import --fetch` goes on).

## What has to change first

- **The per-file state lives in the session object today**: `_journal`, `_voting`, `_vote_said`, `_vote_weak`, `_undecided`, `_pending`, `_covers`,
  `_by_page` are single values. Units in flight would overwrite each other. They move into a **unit object** first.
- **Log lines assume they follow their file's own line** (`match: ...`, `cover: ...` under `[n/M] name`). With units in flight they interleave: every
  per-file line must name its file (the vote's lines already do).
- **`--force` skips the early page queue** that overlaps fetching with matching, so a `--force` run, which is what a re-run of a library is, gets none
  of the overlap today. It is where the pipeline helps most.
- **A stuck or killed worker** fails its own file at once now (the pool notes which file each worker holds); a unit in a window needs a timeout per
  stage, so that it never keeps a slot for ever.
- **Memory**: a matching worker holds about 700 MB with the language model (`textmodel.WORKER_MB`, measured), and the default number of workers
  already follows the CPU quota and the memory still free. The window adds threads, no process.

## TODO, each its own PR

- [ ] **A. The request schedulers.** The per-endpoint pace of pages becomes a scheduler of its own (same behaviour, same tests), and the covers get a
  host pace shared by all threads. Also useful on its own: today's vote.
- [ ] **B. A unit object** for the per-file state of the session (`_journal`, the vote's notes, the pending page and cover of a file), and a file name
  on every per-file log line. No change of behaviour; the existing tests pass unchanged.
- [ ] **1. The controller behind an option**, `import.pipeline: phases` (today, the default) or `albums`. The stages are the functions that exist
  today, split where they touch the library (the matcher and the downloads in threads, every write in the main thread). `albums` only for runs that
  never ask.
- [ ] **2. Equivalence tests**: the same fake library and site, run both ways, give the same links, flags and notes (order of the report aside).
  Differences that are *wanted* are written down: the vote of a file runs before later files of its folder are matched, which can only help the
  folder's decisions.
- [ ] **3. Measure on a copy of a real library** (never the real one), on a few hundred files: wall time, requests per kind, peak memory, files
  finished after one hour. First on today's code, with the time of each phase and how much of it is waiting, to know what there is to gain.
- [ ] **4. Progress and interruption**: "file N of M" with an estimate from finished files; test Ctrl-C at every stage.

Not before step 3 has numbers: making `albums` the default. `phases` stays one release as the way back.

## Open questions

- **Does it really finish sooner?** The polite spacing is the bottleneck. Pages and covers are separate paces, so overlapping them can approach the
  slower of the two instead of their sum; but if one of them is nearly the whole run, the total time is the same and the gain is completeness,
  resilience and honest progress. That is already a reason to do it, and the plan does not promise speed that step 3 cannot show.
- **Series pages.** A series page is read once for all its volumes; the order in which units reach it decides who waits. To check on a real, long
  series before the default changes.
- **The web page's tasks.** `jobs.SPECS` runs `import` as a thread inside the server; the controller must not start processes there beyond what
  the matcher already does. To be checked with the tests of `test/api`.
- **A folder's decisions** (`chosen`, `followed`, series detection) depend on its earlier files: units of one folder run in order, units of
  different folders side by side, and the report keeps the order of the files.

## Not in this plan

Changing a threshold, the model, or what counts as a match. Making the requests faster than the polite pace. Running two imports at once.
