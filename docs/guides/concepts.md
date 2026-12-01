# Concepts: the words bdnex uses

A few words come back on every page. Here is what each means, once.

## Library, collection, sources

| Word | What it is |
|---|---|
| **library** | bdnex's **database**, one SQLite file (`bdnex config --path` shows where; `library:` in the configuration). It knows your files, the albums they match, series, authors, the stored pages. It is not your comics: **back it up** ([Safe workflows](safe-workflows.md)). |
| **collection** | the **folder** that holds your comics (`collection_path`). `bdnex move` organises it with your `paths` templates. The library stores the files' paths relative to it, so moving the whole folder is one command ([Maintaining](maintaining.md#paths-and-moving-your-collection)). |
| **source** | a folder where **new** files arrive (a downloads folder, a NAS inbox), listed in `import.sources`. `mode: move` empties it as files are placed; `mode: copy` is **read-only**: bdnex never changes, moves or deletes what is in it ([Importing](importing.md#your-collection-and-where-new-files-come-from)). |

## Albums, series, one-shots

- An **album** is one book on Bédéthèque; a **file** is one `.cbz`, `.cbr` or `.pdf` of yours. Several files can belong to one album (two
  scans, a spare *version*: [Versions](versions.md)).
- A **series** is albums with a volume number (`Nains T03`); a **one-shot** has none. You can change which a file is by hand
  ([the workflow](workflow.md#fixing-a-whole-folder-at-once)).
- A **category** and a **collection** (or *cycle*) are labels used by your path templates (`$category`, `$collection`): see
  [Writing](writing.md#path-templates).

## Matched, fetched, linked

An import has two steps ([Importing](importing.md#two-steps)):

1. **Match**: the file name is compared to the album list from `bdnex init`, offline. The file is **linked** to an album. At this point
   the album is *matched*: it has a series, a volume, a title, and shows `[not fetched]` in `bdnex ls`.
2. **Fetch**: the album's page is read (authors, publisher, ISBN, summary, genres). The album is then *complete*. This needs
   [FlareSolverr or saved pages](workflow.md#album-pages-where-the-details-come-from).

Nothing changes in your comic files until you `write` or `move`.

## How sure is a match: the four colours

The review screen (`bdnex`) and the folders list use four colours. **They say how bdnex linked a file and whether *you* confirmed it**:

| Colour | Meaning |
|---|---|
| {green}`green` | **confirmed**: you decided (kept the match, linked it, or said there is no album online) |
| {cyan}`cyan` | **auto matched**: a strong match, nothing against it, not confirmed yet |
| {orange}`orange` | **medium match**: applied with a lower score, not confirmed yet |
| {red}`red` | **doubtful** (something is against the match) or **no album**: look here first |

A folder takes the colour of its worst file you have not confirmed. Two columns tell the same in words: **Link** (how bdnex linked it)
and **Review** (what you decided). More in [Checking the matches](checking-matches.md#the-review-screen-bdnex).

```{important}
**Precision before coverage.** A wrong match costs more than a missing one, so `--auto=all` applies only strong matches that nothing
contradicts, and a doubtful one is flagged for you, never unlinked by itself.
```

## Preview, undo, trash

`-n` (preview) shows what a command would do and changes nothing. A `write`, `move` or `convert` run can be taken back (`bdnex undo`), and the edits you make to the library itself (a form, a link, a confirm) with the **↶ ↷** buttons of the web page or `z` / `Z` in the review screen.
A file that is replaced goes to the trash, not away ([Versions](versions.md#the-trash)). See [Writing](writing.md).
