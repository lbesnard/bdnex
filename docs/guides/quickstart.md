# Quick start

Two ways to do the same four things. Pick the one you like; you can switch at any time, because both work on the same library.

1. **Download the album list** (once, a minute or two): what your file names are matched against.
2. **Link your comics** to their albums (seconds to minutes, offline, no comic file is changed).
3. **Look and fix**: confirm the right matches, correct the wrong ones.
4. **Write the tags into the files and put them in order**, when you are happy.

Not installed yet? [Install](install.md) or [Docker](docker.md). Set `collection_path` to your comics folder first (`bdnex config --edit`, or `/config/bdnex.yaml` in Docker).

## A. In the web page

```bash
bdnex serve --allow-changes        # or, in Docker: docker compose up -d (changes are already allowed there)
```

Open `http://localhost:8765/` and log in. On an empty library a window opens. It shows your comics folder and how many files it sees there, then: **Download the album list**, then **Import and match**, then (optional, it can take hours)
**Fetch the details**: each step has a progress bar and a **Skip**. Closing it is fine; the **Set up your library…** card on the Overview opens it again.

Then **Library** (look, tick, confirm, edit), **People** (merge the same author written twice), and **Actions ▾** to write the tags and move the files. See [the web page](webapp.md).

## B. In the terminal

```bash
bdnex init                                    # 1. the album list
bdnex import --match --auto=all ~/comics      # 2. link what matches well; nothing is asked, no file changes
bdnex serve --allow-changes                   # 3. http://localhost:8765/ : look, fix, confirm in the Library
bdnex write -n ; bdnex move -n                # 4. preview first, then without -n
```

Doing 1 and 2 in the terminal and 3 and 4 in the web page (or the other way round) is fine. [The workflow](workflow.md) explains each step,
[How do I…?](cookbook.md) answers the usual questions, and [Features by tool](features.md) says what each tool can do.

```{important}
Nothing touches your comic files until step 4, and every step has a preview (`-n`, or **Preview** on the page). Back up your library file before upgrading bdnex ([Safe workflows](safe-workflows.md)).
```
