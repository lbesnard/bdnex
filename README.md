<p align="center">
  <img src="docs/_static/bdnex-logo.png" alt="BDneX" width="420">
</p>

![BDneX](https://github.com/lbesnard/bdnex/actions/workflows/ci.yml/badge.svg)
[![codecov](https://codecov.io/gh/lbesnard/bdnex/branch/main/graph/badge.svg?token=V9WJWRCTK5)](https://codecov.io/gh/lbesnard/bdnex)
[![Documentation Status](https://readthedocs.org/projects/bdnex/badge/?version=latest)](https://bdnex.readthedocs.io/en/latest/)

**BDneX looks after a collection of French comics.** It finds each of your files (`.cbz`, `.cbr`, `.pdf`) in the
[Bédéthèque](https://www.bedetheque.com) catalogue, keeps the details in a library you can browse and search,
tidies your folders, and hands everything to your reader (Komga and others). You use it from your browser.

**Documentation: <https://bdnex.readthedocs.io/en/latest/>**

> [!WARNING]
> **bdnex is under active development (pre-1.0).** The commands, the configuration file and the library
> database change often, **with breaking changes at any time and no deprecation period**. Some upgrades
> convert the database in place, after which an older bdnex refuses to open it.
>
> Until there is a 1.0 release: **back up your library database before upgrading** (bdnex also keeps `bdnex.sqlite.bak-v<N>` when an upgrade changes it) (`bdnex config --defaults`
> shows where it is), pin the version you install, and read the release notes. bdnex only changes your comic
> files when you ask it to (`write`, `move`, `repair`, or an import that places files); keep a backup of your
> collection as well.

> [!NOTE]
> **About this project.** I created bdnex around 2021 as a personal tool, but I did not have the time to keep
> developing it. I recently picked it up again and, working with [Claude](https://claude.com/claude-code)
> (an AI coding assistant), added the features of the roadmap (library database, matching, import, write/move,
> API and more). Much of the code is therefore AI-assisted; I review and test it, but it is young. Please keep
> backups of your comics and report any problem you find.

![The Library: your folders, coloured by what they need, and your files](docs/_static/screens/web-library.png)

## What you can do with it

- **Manage your library.** Browse your whole collection by folder, series, author, year or format. Folders are coloured
  by what still needs a look, so you always know where to go next. Spot duplicates, compare two copies page by page,
  keep the best one and send the others to a trash you can restore from.
- **Match files to albums by themselves.** bdnex reads the file name, even a messy one (`coria 1tt bob morane`), and finds the album in
  the Bédéthèque list. A small language model (included in the Docker image) reads the whole name as a second opinion, so look-alike titles are told apart. When several
  albums are possible, the **covers** decide: your file's first page is compared with each candidate's cover. Strong matches are applied,
  doubtful ones are put in a queue for you to confirm, and nothing medium is ever applied without asking.
- **Get the metadata, and edit it.** Each comic is matched to its album: series, volume, title, authors, publisher,
  summary, cover, ISBN. Not sure about a match? Compare the covers, pick another album, or correct any field by hand,
  for one file or for hundreds at once.
- **Organise series, wishlist and authors.** See which volumes of a series you own and which are missing, keep a wishlist
  of the albums you are looking for, and tidy the people (merge two spellings of one author).
- **Convert to CBZ.** CBR and PDF files become CBZ without losing a single page, and damaged archives can be repaired.
- **Write `ComicInfo.xml`.** The tags go inside the files, in the standard format that Komga, Kavita, ComicRack and
  most readers understand. Files can be renamed and moved into a folder tree built from templates of your own
  (`Series/Title/Title - T01.cbz`).
- **Push to Komga.** Komga ignores the tags inside PDFs; bdnex sends the metadata through its API instead, only what
  differs, and asks Komga to scan after a change.
- **Import by itself.** Drop new files in an inbox folder: bdnex notices them, matches them, and puts what it is sure of
  in a holding area for you to check before it joins the collection.

bdnex only changes a comic file when you ask it to.

## Install with Docker (recommended)

The Docker image is the easiest way to run bdnex, and the one that is tested: it includes everything bdnex can use
(archive tools, image libraries) and runs the web page for you. You need `compose.yaml` and `.env.example` from this
repository, nothing else:

```bash
mkdir bdnex && cd bdnex
curl -fLO https://raw.githubusercontent.com/lbesnard/bdnex/main/compose.yaml
curl -fLO https://raw.githubusercontent.com/lbesnard/bdnex/main/.env.example
cp .env.example .env          # edit it: COMICS_DIR (your comics folder), BDNEX_PASSWORD, PUID / PGID (`id -u`, `id -g`)
mkdir -p config data covers   # yourself: Docker would create them as root
docker compose up -d          # then open http://localhost:8765/ and log in
```

The page asks for the user name `bdnex` and the password you wrote in `.env`. In Docker it is allowed to change things from the start (the login is what protects it), and it needs about 5 GB of memory for a big import (`mem_limit` in `compose.yaml`).

Almost everything is done on the web page: importing, checking matches, editing, converting, writing, moving, Komga,
settings. The command line is rarely needed, but when it is, one line makes `bdnex` available from your shell:

```bash
alias bdnex='docker exec bdnex bdnex'      # then: bdnex --help, bdnex stats, bdnex ls series:nains
```

A command that asks you questions in the terminal needs `docker exec -it bdnex bdnex …` (the `-it` gives it a terminal).

In the container your comics are in `/comics`: a path you give bdnex on the command line is a path inside the container.
How the folders, the volumes and `bdnex.yaml` fit together: [Install with Docker](https://bdnex.readthedocs.io/en/latest/guides/docker.html).

<details>
<summary>Without Docker</summary>

Python 3.11 to 3.13, with [uv](https://docs.astral.sh/uv/):

```bash
curl -fsSL https://raw.githubusercontent.com/lbesnard/bdnex/main/install.sh | sh
bdnex serve --allow-changes     # then open http://localhost:8765/
```

`.cbr` files also need `unar` or `unrar` on your system. The other ways to install (a given release, the `main` branch,
a clone) and the programs bdnex can use are in [Install](https://bdnex.readthedocs.io/en/latest/guides/install.html).
</details>

## First steps

1. Open the web page. On a new library a window walks you through three steps: **download the album list** (once, about
   70 MB), **link your comics** to their albums, and **read the album pages** for the details.
2. Open the **Library**. Folders are green when you confirmed them, cyan when bdnex matched them with confidence, orange or
   red when a match is doubtful or missing. Open a file to see it next to its album, then confirm it, change the album, or edit it.
3. When you are happy, write the tags and move the files from the Library's *Actions* menu (or the **Tasks** page).
4. To import new downloads by itself, map their folder into the container and turn the folder watch on: [Import new downloads by themselves](https://bdnex.readthedocs.io/en/latest/guides/docker.html#import-new-downloads-by-themselves).

The page also works on a phone and a tablet.

<p>
  <img src="docs/_static/screens/web-phone-library.png" alt="The library on a phone, as small icons" width="230">
  <img src="docs/_static/screens/web-phone-folders.png" alt="The folders and filters drawer on a phone" width="230">
  <img src="docs/_static/screens/web-phone-file.png" alt="A file next to its album, on a phone" width="230">
</p>

## Good to know

- **Album pages** (authors, summary, ISBN…) come from Bédéthèque, which blocks scripted requests. bdnex works offline from the
  album list and does not get around that protection. To complete the albums you need a
  [FlareSolverr](https://github.com/FlareSolverr/FlareSolverr) instance (its address goes in **Settings**, `fetch.endpoint`),
  or save the pages from your browser: see
  [Album pages](https://bdnex.readthedocs.io/en/latest/guides/workflow.html#album-pages-where-the-details-come-from).

## Documentation

<https://bdnex.readthedocs.io/en/latest/>: the [workflow](https://bdnex.readthedocs.io/en/latest/guides/workflow.html), a
["How do I…?"](https://bdnex.readthedocs.io/en/latest/guides/cookbook.html) page for the common tasks, the
[web page](https://bdnex.readthedocs.io/en/latest/guides/webapp.html), and the configuration and query references.

## About

Bug reports and ideas are welcome on [GitHub](https://github.com/lbesnard/bdnex/issues).

The covers in the screenshots are public-domain French comics from [Wikimedia Commons](https://commons.wikimedia.org): *Les Nouvelles Aventures des Pieds Nickelés* (Louis Forton), *Les Cent Métiers de Bécassine* (Pinchon and Caumery), *La Famille Fenouillard* (Christophe) and *Histoire de Monsieur Jabot* (Rodolphe Töpffer).

## License

bdnex is free software under the **GNU Affero General Public License, version 3 or later** (see [LICENSE](LICENSE)).

Inspired by [beets](https://beets.io), the music library manager.
