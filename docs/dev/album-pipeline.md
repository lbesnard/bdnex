# Plan: import one album at a time, four at once

Status: **a plan, not code.** It builds on the cover vote and the text model of PR #459, so it starts once that is merged.
Nothing here changes how `import` behaves until the last step, and that step is a measured, reversible switch.

## The problem

`import` works in **phases over the whole run**: match every file, vote on the undecided ones by cover, read every album page,
then download and compare every cover. On a run of a few thousand files this has costs that are not about speed:

- **Nothing is finished until everything is.** A file matched in minute 1 has no page, no cover and no confirmation until the
  last phase, hours later. An interruption leaves a library of half-done files, and a phase that was cancelled (the vote used to
  be one) loses its whole queue, which lives in memory only.
- **No honest progress.** Each phase has its own counter and its own estimate. Before the vote existed as a numbered step, a user
  watched "Reading 692 album pages" without knowing what else was still to come.
- **Late discovery.** A problem with an album (the page cannot be read, the cover is another book's) shows up in a later phase,
  long after the file was matched, so the files that need a person are found last.

## The idea

Make the **unit of work one file on its way to a finished state**, and keep a few of them (four to start) in flight at once, each at
its own stage:

```
 match -> (cover vote, only if undecided) -> album page -> cover save + compare -> confirm -> done
```

A finished file is complete in the library: linked, page read, cover kept, confirmed or flagged. Progress is "file N of M, about
H hours left", measured on finished files.

## What stays as it is

- **Only the main thread touches SQLite.** Workers return data, and the main thread writes it (as `Bedetheque.page_queue` and the
  cover threads do now). No new writer of the library file; no connection crosses a fork (see `CLAUDE.md`, Concurrency).
- **The request pace.** The site fetcher and the cover requests each keep their one shared polite spacing. Four albums in flight
  do **not** mean four times the requests per second: the limit is shared, so the site sees the same load as now. The gain is that
  the waiting of one album is spent on the work of another, instead of every phase waiting for its own requests.
- **The decisions.** Matching, `_doubts`, the cover vote and `confirm.judge` are used as they are. Only *when* they run changes.
- **The journal.** `_start_journal` / `_undo_journal` already undo a file half done; an interrupt rolls back the files in flight and
  keeps the finished ones.

## Design

1. **A controller** (`importer/pipeline_run.py`, new) holds a window of at most `import.in_flight` units (default 4). It takes the
   next file, runs the stage that needs no library write in a worker thread, and applies the result in the main thread.
2. **Stages** are the functions that exist today, split at the point where they touch the library: `_select` + the matcher
   (workers), `_vote` (threads for the covers, main thread for the library), `_album_for` (page: a thread; store: main),
   `_check_cover` (download: a thread; compare + write: main).
3. **Shared work is not repeated.** Two files of one album (editions, volumes of a series whose page is read once) wait on the
   same page request: `PageQueue` already de-duplicates by address, and the cover cache by cover address.
4. **Order that matters.** A folder's decisions depend on its earlier files (`chosen`, `followed`, series detection in
   `folders.py`). Units of one folder run **in order**; units of different folders run side by side. Results are reported in the
   original order of the files.
5. **Memory.** The matching workers are forked processes, each holding the text model (about 460 MB); `resolve_workers` already
   sizes them to the container. The window adds threads only, no new process.
6. **Interruption.** Ctrl-C stops taking new units, lets the ones in flight finish or roll back, and says how many files are
   finished. `import --skipped` / `--fetch` remain the way to go on.

## Steps, each its own PR

1. **The controller behind an option**, `import.pipeline: phases` (today's behaviour, the default) or `albums`. The stages are
   extracted without changing behaviour; the existing tests must pass unchanged with `phases`.
2. **Equivalence tests**: the same fake library and site, run both ways, must give the same links, flags and notes (order of the
   report aside). This is the test that decides whether the split is right.
3. **Measure on a copy of a real library** (never the real one): wall time, requests per kind, peak memory, files finished after one
   hour, on a few hundred files. Compare with `phases`.
4. **Progress and interruption**: "file N of M" with an estimate from finished files; test Ctrl-C at every stage.
5. **Make `albums` the default** only if step 3 shows it is not slower and not heavier. `phases` stays one release as the way back.

## Open questions

- **Does it really finish sooner?** The polite spacing is the bottleneck. If it is the whole of it, the total time is the same and the
  gain is only completeness, resilience and honest progress. That is already a reason to do it, but step 3 says which it is, and
  the plan should not promise speed it cannot show.
- **The window size.** Four is a guess. The measurement in step 3 picks it (and whether it depends on the number of fetch endpoints,
  which the user's setup has three of).
- **Series pages.** A series page is read once for all its volumes; the order in which units reach it decides who waits. To check
  on a real series (a long one) before the default changes.
- **The web page's tasks.** `jobs.SPECS` runs `import` as a thread inside the server; the controller must not start processes there
  beyond what the matcher already does. To be checked with the tests of `test/api`.

## Not in this plan

Changing a threshold, the model, or what counts as a match. Making the requests faster than the polite pace. Running two imports at once.
