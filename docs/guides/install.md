# Install

**Docker is the recommended way to run bdnex**: the web page and every command, nothing else to install ([Docker](docker.md)).
This page is the other way, for those who prefer to install it on their computer (it needs Python 3.11 to 3.13).

## Stable release (recommended)

[uv](https://docs.astral.sh/uv/) is the recommended installer:

```bash
curl -fsSL https://raw.githubusercontent.com/lbesnard/bdnex/main/install.sh | sh
```

The script fetches the latest GitHub release wheel and installs it with `uv tool` (falling back to `pipx`, then `pip`),
**with every optional part** (`bdnex[all]`: the web page, `bdnex serve`, Comic Vine, and the packages of the
[language model](importing.md#a-language-model-as-a-second-opinion-optional) that helps the matcher). With uv, use the `all` extra: you do not have to pick `api`, `comicvine`, `text-model`... one by one.

The model itself (about 80 MB) is downloaded once, by the first command that matches files, and each matching worker needs about 500 MB more memory with it.
`match.text_model: ""` in your config turns it off.

Or with uv alone, always the **latest release** (no version to type):

```bash
uv tool install --force "bdnex[all] @ $(curl -fsSL https://api.github.com/repos/lbesnard/bdnex/releases/latest \
  | grep -o 'https://[^"]*\.whl')"
```

The same line upgrades an installed bdnex to the newest release. A specific release, from the
[Releases page](https://github.com/lbesnard/bdnex/releases):

```bash
uv tool install --force "bdnex[all] @ https://github.com/lbesnard/bdnex/releases/download/vX.Y.Z/bdnex-X.Y.Z-py3-none-any.whl"
```

## Latest from source (the `main` branch)

```bash
uv tool install "bdnex[all] @ git+https://github.com/lbesnard/bdnex.git"
uv tool upgrade bdnex          # later: pulls the newest commit of the branch
```

From a clone, to work on bdnex itself:

```bash
git clone https://github.com/lbesnard/bdnex.git
cd bdnex
uv sync --extra dev --extra all
uv run bdnex --help        # `uv run` uses the clone; a bdnex installed earlier may be older
```

## Programs bdnex needs on your system

```{important}
To read the **album pages** (authors, publisher, ISBN, summary: everything but the title, series and volume), bdnex needs a
**[FlareSolverr](https://github.com/FlareSolverr/FlareSolverr) instance**, or several to go faster, because bedetheque.com blocks plain
scripted requests. Run it yourself (it is a small Docker container, `ghcr.io/flaresolverr/flaresolverr`; the [Docker](docker.md) `compose.yaml` has a ready-to-uncomment service) and put its address in
`fetch.endpoint` of `bdnex config --edit`. Matching your files needs none of this: it works offline from the album list.
```


| For | You need | Without it |
|---|---|---|
| reading `.cbr` files (match, covers, `write`, `move`, `repair`) | `unrar` or `unar` (best), or `bsdtar` (it fails on many real RAR files); a `7z` only if it has the RAR codec: many builds do not) | every CBR fails with `Failed the read enough data` in the log |
| the cover check (`cover.check`, `candidates --cover`) | OpenCV (installed with bdnex; a build without it, e.g. an unusual platform, degrades) | covers are still downloaded, but not compared |
| fetching pages (the default fetcher) | a [FlareSolverr](https://github.com/FlareSolverr/FlareSolverr) instance, its address in `fetch.endpoint` | no page can be fetched (see [Album pages](workflow.md#album-pages-where-the-details-come-from)) |
| *optional:* a sharp cover in a terminal question (`cover.picture`) | [`chafa`](https://hpjansson.org/chafa/) (`sudo apt install chafa`, `brew install chafa`) | the picture is drawn with plain half blocks: coarser, but it works |
| *optional:* the fuzzy album search in the match question | [`fzf`](https://github.com/junegunn/fzf) | the built-in search is used |

On Debian or Ubuntu: `sudo apt install unar` (free software, in the main repository), or `sudo apt install unrar` (it needs the
`non-free` / `multiverse` repository). `libarchive-tools` gives `bsdtar`, which reads some RAR files and fails on others.
The Docker image already has `unar`, `bsdtar` and OpenCV.

## Tab completion (optional)

`bdnex completion bash|zsh|fish` prints a completion script for the commands, their options and file names.
Load it from your shell's startup file:

```bash
eval "$(bdnex completion zsh)"        # ~/.zshrc  (use bash in ~/.bashrc)
bdnex completion fish > ~/.config/fish/completions/bdnex.fish
```

The script is read from the program's own `--help`, so it follows the version you installed.

## Before you upgrade

bdnex is pre-1.0: the configuration file and the library database change, and some upgrades convert the database in place, after
which an older bdnex refuses to open it. **Back up the library database before upgrading** (bdnex also keeps
`bdnex.sqlite.bak-v<N>` when an upgrade changes it; `bdnex config --defaults` shows where it is), and keep a backup of your
collection too.

Next: [The workflow](workflow.md).
