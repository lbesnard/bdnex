<p align="center">
  <img src="docs/_static/bdnex-logo.png" alt="BDneX" width="420">
</p>

![BDneX](https://github.com/lbesnard/bdnex/actions/workflows/ci.yml/badge.svg)
[![codecov](https://codecov.io/gh/lbesnard/bdnex/branch/main/graph/badge.svg?token=V9WJWRCTK5)](https://codecov.io/gh/lbesnard/bdnex)
[![Documentation Status](https://readthedocs.org/projects/bdnex/badge/?version=latest)](https://bdnex.readthedocs.io/en/latest/)

BDneX is a French comics tagger and library manager. **Documentation: <https://bdnex.readthedocs.io/en/latest/>**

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

### What it does
- **Matches** your comic files (`.cbz`, `.cbr`, `.pdf`) to Bédéthèque albums, offline, from the album list, and keeps everything in a searchable SQLite library.
- **Writes** standard `ComicInfo.xml` tags (Komga and other readers understand them), converts CBR and PDF to CBZ losslessly, and renames your files into a tree built from your own templates.
- **Lets you check** the matches: a review screen (`bdnex`) with your folders coloured by what they need, filters, the album beside each file, duplicates and bulk edits; or the same on a web page (`bdnex serve`).
- **Searches** the library (`bdnex ls series:nains author:uderzo year:2010..2015`), lists the volumes you miss, and pushes metadata to Komga.

![The review screen](docs/_static/screens/review-screen.png)

The same on a phone or a tablet (`bdnex serve`, from the demo library): the library as icons, the folders as a drawer, a file with the album beside it.

<p>
  <img src="docs/_static/screens/web-phone-library.png" alt="The library on a phone, as small icons" width="230">
  <img src="docs/_static/screens/web-phone-folders.png" alt="The folders and filters drawer on a phone" width="230">
  <img src="docs/_static/screens/web-phone-file.png" alt="A file next to its album, on a phone" width="230">
</p>

Three ways to use it, **CLI**, **TUI** (`bdnex`) and **web** (`bdnex serve`): [what each one can do](https://bdnex.readthedocs.io/en/latest/guides/features.html).

## Quick install

Python 3.11 to 3.13. Recommended, with [uv](https://docs.astral.sh/uv/) (every optional part included):

```bash
curl -fsSL https://raw.githubusercontent.com/lbesnard/bdnex/main/install.sh | sh
```

`.cbr` files also need `unar` or `unrar` on your system (`bsdtar` reads only some). The other ways (a given release, the `main` branch, a clone) and the
programs bdnex can use are in [Install](https://bdnex.readthedocs.io/en/latest/guides/install.html).

### Or with Docker

The image runs the web page and every command. You need `compose.yaml` and `.env.example` from this repository, nothing else:

```bash
cp .env.example .env          # edit it: COMICS_DIR (your comics folder), BDNEX_PASSWORD, PUID / PGID (`id -u`, `id -g`)
mkdir -p config data covers   # yourself: Docker would create them as root
docker compose up -d          # then open http://localhost:8765/
alias bdnex='docker compose -f ~/bdnex/compose.yaml exec bdnex bdnex'   # the path of your compose.yaml: now `bdnex` works from your shell
```

In the container your comics are `/comics`: a path you give bdnex is a path inside the container. How the folders, the volumes and
`bdnex.yaml` fit together: [Install with Docker](https://bdnex.readthedocs.io/en/latest/guides/docker.html).

## First steps

```bash
bdnex init                       # once: download the album list
bdnex import --match --auto=all ~/comics   # link what matches well, ask nothing
bdnex                            # the review screen: look, fix, confirm
bdnex ls series:nains            # search
bdnex write                      # write ComicInfo.xml into the matched files
bdnex move --copy                # copy into the library tree defined in the config
```

Album pages (authors, summary, ISBN...) come from Bédéthèque, which blocks scripted requests: bdnex works offline from the album list
and does not get around that protection. To complete the albums you need a [FlareSolverr](https://github.com/FlareSolverr/FlareSolverr) instance (its address goes in `fetch.endpoint`), or save the pages from your browser: see
[Album pages](https://bdnex.readthedocs.io/en/latest/guides/workflow.html#album-pages-where-the-details-come-from).

## Documentation

<https://bdnex.readthedocs.io/en/latest/>: the [workflow](https://bdnex.readthedocs.io/en/latest/guides/workflow.html), a
["How do I…?"](https://bdnex.readthedocs.io/en/latest/guides/cookbook.html) page for the common tasks, the configuration and query
references.

## License

bdnex is free software under the **GNU Affero General Public License, version 3 or later** (see [LICENSE](LICENSE)).

Inspired by [beets](https://beets.io), the music library manager.
