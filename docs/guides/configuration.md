# Configuration

## The file

bdnex reads `~/.config/bdnex/bdnex.yaml` (or `$XDG_CONFIG_HOME/bdnex/bdnex.yaml`,
or the file named by `$BDNEX_CONFIG`). `bdnex config --path` prints which one is in use and says whether it came from `$BDNEX_CONFIG`. To keep a second library, see [How do I…?](cookbook.md#keep-a-second-library-another-database-another-collection-folder).

On the **first launch** bdnex creates the file there and tells you to edit it. The only
required edit is `collection_path`, your comics folder. Every other option is listed below it,
**commented out**, with its default and what it does:

```yaml
config_version: 2
collection_path: ~/comics

# match:
  # strong_threshold: 90      # title score (0-100): applied without asking
  # medium_threshold: 70
```

To change an option, remove its leading `# ` (and the `# ` of its section line, here `# match:`).
Only what is active counts: every other option comes from the packaged defaults and is merged
underneath, so options added in a new bdnex release work without touching your file.

**Keeping the file complete.** When a new version brings options your file does not list, bdnex
says so once per run (`note: 3 option(s) are not in your config file yet`). `bdnex config --update`
adds them, commented out, in the right section; no value you wrote is changed, an option you already
have (active or commented) is never repeated, and the previous file is kept as `bdnex.yaml.bak`. It also puts the
list of possible values back (`# convert | skip`) after any option of yours that has no comment, so you can
see what to type; a comment you wrote yourself is left alone.

**A commented-out option is not a setting.** `# pdf: convert` shows the default and changes nothing: PDFs are
still converted. To keep them as PDFs, remove the `# ` and write `pdf: tag` (the tags go into the PDF) or `pdf: skip` (the PDF is left as it is).

**From the web page.** With `bdnex serve --allow-changes` the **Settings** page shows every option with its possible values and
default, and saves a change into this same file (checked as a whole first, the previous file kept as `bdnex.yaml.bak`, your
comments kept). Folders (`collection_path`, `library`), secrets (`api.token`, `api.password`, `komga.api_key`, `komga.password`, `comicvine.api_key`, the fetcher address) and lists
(`import.sources`) are edited in the file; the templates and `paths.rules` have their own **Paths** page, which shows where your files would go.

## Commands

| Command | Effect |
|---|---|
| `bdnex config` | print the effective configuration (defaults + yours); the secrets (API keys, passwords, the fetcher address) are shown as `<hidden>` |
| `bdnex config --clear` | the same, with the secrets in clear (do not paste it into a bug report) |
| `bdnex config --defaults` | print every option with its default |
| `bdnex config --update` | add the options your file does not list yet, commented out, and restore the list of possible values after options that lost it or that have an old one (`# convert | skip`); a comment with your own words is never touched |
| `bdnex config --path` | print the config file path |
| `bdnex config --edit` | open the file in `$VISUAL` / `$EDITOR` |

## Validation and stale files

The merged configuration is validated on every start. A mistake is reported by key
name, all at once, and bdnex does not continue:

```text
~/.config/bdnex/bdnex.yaml: invalid bdnex config:
  - imprt: unknown option (typo?)
  - match.strong_threshold: Input should be less than or equal to 100
```

A file written by an older bdnex has no `config_version` (or a lower one). It is
reported as **stale**: keys that no longer exist are ignored with a warning, the
rest keeps working. Review it with `bdnex config --defaults`, then set
`config_version` to the current value to silence the warning.

## Every option

Every option with its default and what it does is in [Configuration options](../reference/options.md); `bdnex config --defaults` prints the same. How the file is checked and the `yes` / `no` rule are there too.

## Where the files go: the destination (`paths`)

`bdnex move` puts every file under your **collection** (`collection_path`), in a path built from a **template**, one for series
albums and one for one-shots. The extension (`.cbz`) is added for you, and every value is made safe for file names, so a title can
never create a folder.

### The default structure

```yaml
paths:
  series:  'Series/$series/$series - T$volume:02 - $title%ifdef{edition, [$edition]}'
  oneshot: 'OneShot/$language/$title - $authors/$title - $authors%ifdef{edition, [$edition]}'
```

```text
<collection_path>/
├── Series/
│   └── Nains/
│       ├── Nains - T01 - Redwin de la Forge.cbz
│       └── Nains - T02 - Bézu.cbz
└── OneShot/
    └── <language, as the site writes it>/
        └── <title> - <authors>/
            └── <title> - <authors>.cbz
```

A word starting with `$` is a **field**, filled from the album; `/` separates the folders; `$volume:02` pads a number to two digits
(`T01`). An album that is a spare *version* of another goes to a `_versions/` folder inside its album's folder ([Versions](versions.md)).

### The fields

| Field | What it is |
|---|---|
| `$kind` | `series` or `oneshot` |
| `$series` | the series name (the site adds the year to some: `paths.series_year: strip` drops it) |
| `$title` | the album's title |
| `$volume` | the tome number; `$volume:02` zero-pads it. When the tome has no number, its *special* (`HS 1`, `INT`) |
| `$special` | what the site calls the tome when it is not a number (`INT` intégrale, `HS` hors-série), else empty |
| `$language`, `$year`, `$publisher`, `$isbn` | as the album page says |
| `$genre` | the **first** genre of the album |
| `$authors` | writer and penciller, together, separated by commas |
| `$writer`, `$penciller`, `$colorist` | each role alone |
| `$collection`, `$cycle` | the site's own *Collection* and *Cycle*, or yours (`bdnex edit`, the web page's forms, a `paths.collections` rule, or a family bdnex knows: `paths.families`). `paths.site_collection: ignore` leaves the site's *Collection* out |
| `$category` | **yours**: BD, Manga, Comics... (empty until you set it) |
| `$subseries` | **yours**: a subfolder inside the series, for an album the site does not list |
| `$edition` | the edition a **file** is, when you chose one (`a2005`, `b2016`: the page's own letters; `EO` for the original), else empty. It is how two editions of one album get two names: see [Editions](checking-matches.md#editions) |

A field can be empty (a one-shot has no series, an album page was not read). `paths.missing_field` says what happens then: `ask`
(the default: you are asked, and the answer is saved), `placeholder` (`Unknown`) or `skip` (the file is left alone).

### Build another structure

Change the two templates, then **preview**: `bdnex move -n` lists every file's new place, and the **Organised** tab of the review
screen shows the whole tree before anything moves.

```yaml
paths:
  series: 'Series/$publisher/$series/$series - T$volume:02 - $title'                  # a level per publisher
  # series: '$category/$series/$series - T$volume:02 - $title'                        # Manga, Comics... once you set $category by hand
  # series: 'Series/%upper{%left{%asciify{$series},1}}/$series/$series - T$volume:02 - $title'   # a folder per first letter: N/Nains/...
  # series: 'Series/$series/$series - %if{$special,$special,T$volume:02} - $title'    # keep INT and HS in the name
```

- **Functions**, written `%name{arguments}` (`%upper{}`, `%left{text,n}`, `%asciify{}`, `%first{}`, `%if{test,then,else}`,
  `%ifdef{field,then,else}`...), can hold fields and other functions. `%ifdef{collection,$collection}` is a folder level that
  **disappears** when the field is empty, which is how you add an optional level (collection, cycle, category) without empty folders.
- **Other places for some albums**: a rule per collection, author or publisher, below.
- **Rename a value in paths only** (`paths.rewrite`) or clean characters (`paths.replace`): see [Writing](writing.md#path-templates).
- The full list of functions, `$collection` / `$cycle` rules, `$subseries` and `$category`: [Writing, path templates](writing.md#path-templates).

```{important}
Changing a template does not move anything by itself. The next `bdnex move` **renames the files already in place** to match it, so
always run `bdnex move -n` first, and remember `bdnex undo` takes a move back ([Writing](writing.md#taking-a-run-back-bdnex-undo)). Check the
destination of a series before you write or move it: its series name and collection are part of the path.
```

## Other templates for some albums: `paths.rules`

`paths.series` and `paths.oneshot` are the defaults. To place some albums elsewhere (a collection, an author),
list rules. To match one of several values, use a regular expression. Each rule has a `match` (the same terms as [`bdnex ls`](queries.md), all must match) and a
`template`. The first rule that matches the album wins; an album that matches none uses the default.

```yaml
paths:
  rules:
    - match: ['series:/^(antares|bételgeuse|centaure)$/']   # a regex: one of these series
      template: 'Collections/Aire Libre/$series/$series - T$volume:02 - $title'
    - match: author:uderzo
      template: 'Uderzo/$series/$series - T$volume:02 - $title'
```

`match` may be one string. Anything the query language knows works: `publisher:`, `genre:`, `language:`, `year:`,
`kind:oneshot`, `any:`... Check the result with `bdnex move -n`.

## Hooks: your own commands after bdnex did something

```yaml
hooks:
  after_import: ["bdnex komga push -y"]   # after an import that linked files
  after_write: []                          # after `bdnex write` wrote files
  after_move: ["/home/me/rescan-komga.sh"] # after `bdnex move` moved or copied files
```

Each entry is a command, split like a shell would split it but **not run by a shell**: no pipes, no `&&`, no `~`; put
those in a small script and name the script. A hook runs only when the command changed something (nothing for a preview or
when no file was linked), gets `BDNEX_EVENT`, `BDNEX_COMMAND` and `BDNEX_CHANGED` (how many files) in its environment, and
may take ten minutes. One that fails, is missing or takes too long is reported and never makes the bdnex command fail.
The web page (`bdnex serve`) runs the same commands, so its jobs fire your hooks too.

## Aliases: commands with a name that says what they do

```yaml
aliases:
  - "settle-doubtful-matches = review --auto  # weigh flagged and medium matches, confirm, switch or unlink them (asks once)"
  - "list-files-without-album = ls --unmatched  # files that are skipped, failed or not linked"
```

`bdnex settle-doubtful-matches -n` is then `bdnex review --auto -n`: what you type after the alias is added. Each alias is
`NAME = COMMAND OPTIONS`, then, after ` # `, `WHY` (what it is for). NAME is lower case (letters, digits and
dashes), not already a command, and the command is a bdnex command, not another alias. **Long names are the point**: they say
what they do, and `bdnex --help` lists your aliases with their explanation. Nothing else is run: an alias is only a shorter way
to type bdnex, never a shell command.

**bdnex ships a list of them** (`bdnex config --defaults` prints it, and `bdnex --help` shows them): `first-import`,
`import-skipped-files-again`, `fetch-albums-not-read-yet`, `rebuild-albums-from-stored-pages`, `list-doubtful-matches`,
`settle-doubtful-matches`, `preview-settle-doubtful-matches`, `check-every-match`, `list-files-without-album`,
`list-series-with-missing-albums` and `find-files-moved-by-hand`. They work without any change to your file, and **yours
are added to them**: an alias of yours with the same name replaces the one of bdnex, and `NAME =` (nothing after the
`=`) removes it. `bdnex config --update` writes them, commented out, into your file so you can see them.

**`bdnex aliases` lists them and edits the file for you**:

```bash
bdnex aliases                                                             # bdnex's own and yours, with what they run and why
bdnex aliases --add "show-unlinked = ls --unmatched  # files that have no album"   # add one (the same name replaces)
bdnex aliases --rm show-unlinked                                          # remove one of yours
bdnex aliases --rm first-import                                           # switch off one of bdnex's (writes `first-import =`)
bdnex aliases --add "x = ls" -n                                           # preview: nothing is written
```

`--add` and `--rm` write the `aliases:` list of your configuration file: the whole file is checked first, the previous
one is kept as `bdnex.yaml.bak`, and your comments elsewhere stay. `--json` lists them as JSON.

## Metadata source

```yaml
source: bedetheque          # or an installed plugin, or "package.module:factory"
plugins: {}                 # free-form options of third-party sources, by name
```

See [Metadata source plugins](../dev/plugins.md).

## Page fetching (the `fetch` section)

bdnex needs the album pages of Bédéthèque, which sit behind an anti-bot protection. A **fetcher** is a function that
takes a URL and returns the page as bytes. The default is `bdnex.fetchers:flaresolverr_fetch`, which asks a
[FlareSolverr](https://github.com/FlareSolverr/FlareSolverr) server whose address you give; setting `fetch.endpoint` is
all it takes (`fetch.fetcher` is only for a function of your own):

```yaml
fetch:
  endpoint: "http://localhost:8191/v1"   # your FlareSolverr
```

- **Several endpoints:** `fetch.endpoint` may be a list (it was a single string before; a single string still works).
  They are used **round-robin**, and when one fails the next is tried; one that failed is left alone for a minute as long
  as another works. With more than one, album pages are also fetched **in parallel**, as many at a time as there are
  endpoints (or `fetch.parallel`, 1 to 16; leave it empty: an endpoint takes one request at a time, so one per endpoint is the most that can run,
  fewer leaves endpoints idle and more only queues; it matters for a `fetch.fetcher` of your own). **The pause `fetch.delay` belongs to an endpoint**: after each request an
  endpoint rests for a random 3 to 10 s (by default) before it is asked again, and a request goes to the free endpoint that
  has rested longest. So endpoints work side by side, each at its own pace, and one endpoint is never asked twice at once.
  Several endpoints mean the album pages come faster, but the site still sees one request per endpoint per pause: use that
  only with servers that can take it. The progress bar lists
  the titles being fetched at that moment (`Abaddon-Shadmi-Tome-1-Abaddon · Ada-Baldi-Ada · …  (3 of 6 fetched)`, cut to the
  width of your terminal); it advances page by page, in order, because each page is handled as soon as it is the next one. To see which endpoint
  served each page, run `bdnex import -v`: every page logs `… fetched through http://flare2:8191/v1 in 3.2s`, and a
  failing endpoint is reported (even without `-v`) as `… failed (…): trying the next endpoint`.

  ```yaml
  fetch:
    endpoint:
      - "http://flare1:8191/v1"
      - "http://flare2:8191/v1"
    parallel: 2            # optional: defaults to the number of endpoints
  ```

- **No `endpoint`:** the default fetcher has nothing to talk to, so album pages are read from the pages you
  saved from your browser into `bedetheque.pages_dir` (under any name ending with the album id, e.g. `245127.html`).
  `bdnex import` says so once, at the start.
- **Your own fetcher:** write a function `def fetch(url: str) -> bytes` and name it, with whatever it needs in
  `endpoint` (free strings, kept as a list; a fetcher reads them with `load_config().settings.fetch.endpoint`, a
  list even when you wrote one address):

  ```yaml
  fetch:
    fetcher: "my_package.my_module:fetch"
    endpoint: "http://localhost:8191"
  ```

- **No `fetcher` and no `endpoint`** read the saved pages. (`bdnex.importer.bedetheque:flaresolverr_fetch`, the old name of the
  default, still works if an older file names it.)

The setting is **checked when the configuration is read**: a module that can not be imported, a name that is not in it
or that is not a function is reported by key (`fetch.fetcher: module 'x' has no function 'y'`, with a hint when the
`:` is in the wrong place), before anything runs. Covers are never fetched by it: they are plain image downloads.

Every request goes through one scheduler, which owns the pauses. Album pages go to the FlareSolverr endpoints, each resting
`fetch.delay` (3 to 10 s) after a request, on its own. Covers and sitemap files are plain requests from this machine: one at a
time, resting `cover.delay` (default 0.5 to 2 s) after a cover and `bedetheque.sitemap_delay` (0.5 to 1.5 s) after a sitemap file. How a fetcher obtains a page, and respecting the site's terms of use, is up to you.

## Import sources

`collection_path` is the one folder bdnex organises. `import.sources` lists the folders new comics arrive in; each has a
`path`, a `mode` and, optionally, a `name`:

```yaml
import:
  sources:
    - {path: ~/Downloads/comics, mode: move}
    - {path: /mnt/nas/inbox, mode: copy, name: nas}
```

- **`mode: copy`** (the default): the originals are never modified. **`mode: move`**: the files are moved in and
  the folders they empty are removed.
- **`name`** is how the library refers to the folder (`@nas/…`); it defaults to the folder's name, and two sources
  must not end up with the same one. Set it so renaming the folder does not change it.
- `bdnex import --sources` imports what is new in all of them; `bdnex import <folder>` inside one follows its mode.
  See [Importing](importing.md) for the details, and [Paths](maintaining.md) for `bdnex relocate`.
