# Install with Docker

The image runs `bdnex serve`: the web page and the API, with a login. It is meant for one person (or a family) on a
home network, or behind a reverse proxy such as Traefik. Every command of the command line is also in the
container: `docker compose exec bdnex bdnex import ...`.

## Start it

```bash
mkdir bdnex && cd bdnex       # any folder: it will hold the config, the library and the covers
curl -fLO https://raw.githubusercontent.com/lbesnard/bdnex/main/compose.yaml
curl -fLO https://raw.githubusercontent.com/lbesnard/bdnex/main/.env.example
cp .env.example .env          # then edit it: COMICS_DIR, BDNEX_PASSWORD, PUID / PGID (`id -u`, `id -g`)
mkdir -p config data covers   # yourself: Docker would create missing folders as root, and the container does not run as root
docker compose up -d
```

The image is the one each release publishes on the GitHub Container Registry (`ghcr.io/lbesnard/bdnex`, tags `latest` and the
version): nothing is built on your machine, and you do not need the repository, only `compose.yaml` and `.env`. To update:
`docker compose pull && docker compose up -d`. To stay on a release, set `BDNEX_VERSION=0.13.0` in `.env`. To build the image
from a checkout instead (your own changes): `docker compose -f compose.yaml -f compose.build.yaml up -d --build`.

Open `http://localhost:8765/`: the browser asks for the user name (`BDNEX_USER`, `bdnex` by default) and the
password (`BDNEX_PASSWORD`). The compose file refuses to start without a password, because the page can change your
files: in Docker changes are **allowed from the start** (`api.allow_changes: true` is in the configuration the first start writes, and the image starts `bdnex serve --allow-changes`), and the login is what protects them. Outside Docker the page is read-only until you ask for changes. The first start writes a configuration and an empty library. Every start opens the library once for writing, which upgrades a library made by an older release (a copy of the old one is kept beside it first, so **back up `/data` before the first start of a release that changes the schema**, as the changelog says). Until a library is upgraded the page says "this bdnex needs schema vN".

| Volume | In the container | What it holds |
|---|---|---|
| `COMICS_DIR` | `/comics` | your comics: the collection (`collection_path`) |
| `CONFIG_DIR` (`./config`) | `/config` | `bdnex.yaml`, your configuration |
| `DATA_DIR` (`./data`) | `/data` | the library (SQLite) |
| `COVERS_DIR` (`./covers`) | `/covers` | the downloaded covers: map it wherever you like, even to another disk |

Keep `/data` and `/config` in volumes: they are your library (the saved pages of `bedetheque.pages_dir` are in `/data/pages`, the trash is inside
your comics folder). If one of the three folders is missing or not yours, the container says so at start and stops. The container runs as `PUID:PGID`, so the files it
writes in your comics folder belong to you, not to root.

CPU and memory limits, and what to check when the page stops answering, are comments in `compose.yaml`. The container may use up to **5 GB** (`mem_limit: 5g`; it only takes what it uses): on a small machine lower `mem_limit` and `memswap_limit` together.
An import needs about 1.5 GB plus 0.77 GB per matching worker (with the language model, which is on by default; `match.text_model: ""` makes the workers
much smaller). The default number of workers follows the container's CPU quota (`cpus`), the memory still free in the container **and the memory still available on the whole host** (other containers and the system count: a `mem_limit` of 5 GB does not help when the host has 0.5 GB left), so leave `import.workers` at 0. Run
**one import at a time** in a container: a second one (a preview `-n` included) is a second pool of workers inside the same memory limit.

```{note}
The first build downloads a few hundred megabytes of Python packages (OpenCV, PyMuPDF, the text model's runtime...). On a slow connection a package can time out
(`ReadTimeoutError ... files.pythonhosted.org`): run the same `docker compose build` again, the packages already downloaded are kept in the build cache and it carries on.
```

## The library file and Docker volumes

**SQLite.** The image builds its own SQLite (3.55.0, pinned by its checksum) instead of using Debian's 3.46.1: SQLite 3.7.0 to 3.51.2 have a bug
([the "WAL-reset" bug](https://sqlite.org/news.html), fixed in 3.51.3) where a checkpoint racing a write, in write-ahead-log mode with several connections
open on the file, can lose pages and corrupt the database. The web page opens a connection for every change you make, while an import and the page's own
reads go on: exactly that. The build stops if Python does not load the fixed one (`docker exec bdnex python -c "import sqlite3; print(sqlite3.sqlite_version)"` says which it runs). Outside Docker, bdnex checks the SQLite of your Python and keeps the library in the rollback journal when it has the bug (it says so).

The library (`/data/bdnex.sqlite`) is kept in SQLite's write-ahead-log mode (`library_wal: true`): the page's reads and a task's writes do not
wait for each other, and you will see `bdnex.sqlite-wal` and `bdnex.sqlite-shm` beside the file while bdnex runs (they go when the last
connection closes). It needs `/data` on a **local disk**. On a network share (NFS, SMB) set `library_wal: false` in `/config/bdnex.yaml`: the
file is then switched back at the next start. The container also keeps compressed copies of the library in `/data/backups` (`backup.*`: every 8 hours when it changed, the last 4 days; see [Backups](maintaining.md#backups)). To copy the library while bdnex runs, use `sqlite3 bdnex.sqlite ".backup copy.sqlite"`
or stop the container first; copying only the `.sqlite` file of a running bdnex can miss what is still in the `-wal` file.

## Host folders, volumes and the configuration file

Inside the container bdnex only sees four folders. Each one is **your folder on the host, mounted at a fixed place**
(`compose.yaml`, `volumes:`: `host-folder:/place-in-the-container`). The configuration file written on first start
(`/config/bdnex.yaml`) already points at the places **inside** the container, so you never put a host path in it.

```text
 on your computer (.env)                 in the container              in /config/bdnex.yaml
 COMICS_DIR=/media/bd/comics    ───►     /comics     ───────────────►  collection_path: /comics
 CONFIG_DIR=./config            ───►     /config     (bdnex.yaml itself)
 DATA_DIR=./data                ───►     /data       ───────────────►  library: /data/bdnex.sqlite
 COVERS_DIR=./covers            ───►     /covers     ───────────────►  cover.dir: /covers
```

So to point bdnex at your comics, set **only `COMICS_DIR` in `.env`** (the host path) and leave `collection_path: /comics` alone.
Changing `collection_path` to a host path would make bdnex look for a folder that does not exist in the container.

```{important}
**Every path you type to bdnex, on the command line or in the YAML file, is a path inside the container.**
```

`docker compose exec bdnex bdnex import /comics/new` works; `~/Comics/new` does not exist there. The same holds for a
second folder: to import new downloads from `/media/bd/inbox`, add a volume line in `compose.yaml`
(`- "/media/bd/inbox:/inbox"`, there is a commented `INBOX_DIR` example) and name `/inbox` in `/config/bdnex.yaml`:

```yaml
import:
  sources:
    - path: /inbox
      mode: move
      name: downloads
```

A ready-made file with this inbox and the folder watch on is `examples/docker/bdnex.yaml` in the repository (its steps are just below). Until a source is listed,
the Imports page of the web app says so, with the lines to add.

After changing `compose.yaml` or `.env` run `docker compose up -d` (it recreates the container); after changing `bdnex.yaml` only, restart it
(`docker compose restart bdnex`). If you changed both, `docker compose up -d` does it all. Files bdnex writes in `/comics` belong to `PUID:PGID`, so give them your own ids (`id -u`, `id -g`).

## The first time

On an empty library the web page opens a window that does this for you (album list, import, fetch: see the [Quick start](quickstart.md)). The same by the command line, once:

```bash
docker compose exec bdnex bdnex init                                # the album list (once, a minute or two)
docker compose exec bdnex bdnex import --match --auto=all /comics   # links what matches well; nothing is asked, no comic file changes
```

Then open the **Library** to look at the result (`docker compose exec bdnex bdnex ls -c` prints how many albums are linked).
`import --as-is /comics` is something else: it only *records* the files (name, size, pages, their own tags), with no matching and no network.

## Import new downloads by themselves

New files arrive in a folder (your downloads); bdnex looks at it every few minutes and imports what it matches with confidence. Nothing is asked and nothing goes
straight into your collection: the files wait in a holding folder (`_unsorted`, inside `/comics`) on the **Imports** page, for you to check. Five steps, in this order:

1. **Make the folder** on your machine, say `/media/bd/inbox` (not inside your comics folder).
2. **`.env`**: uncomment `INBOX_DIR=` and write that folder.
3. **`compose.yaml`**: uncomment the line `- "${INBOX_DIR}:/inbox"` under `volumes:`.
4. **`config/bdnex.yaml`** (the file the first start wrote): add these two blocks, or start from `examples/docker/bdnex.yaml`, which has them
   (`curl -fLO https://raw.githubusercontent.com/lbesnard/bdnex/main/examples/docker/bdnex.yaml`; copy it over `config/bdnex.yaml` before the very first start, or paste its `import` and `watch` blocks into the existing file):

   ```yaml
   import:
     sources:
       - path: /inbox          # a path INSIDE the container: the volume of step 3
         mode: move            # move: the file leaves the inbox once imported. copy: the original stays
         name: inbox
   watch:
     enabled: true
   ```

5. **`docker compose up -d`** (steps 2 and 3 changed the container, so a plain restart is not enough). Open the **Imports** page: it shows the watch on and the time of
   the next look. Drop a file in the folder, wait (a file is taken once it has stood still for a minute), or press **Import now**.

What the watch does with each file, and the Imports page, are in [Importing](importing.md#watching-the-sources-watchenabled).

## Using `bdnex` from your shell

In the image `bdnex` is installed on the `PATH`: there is no `uv` in it, so the command is `bdnex ...`, not `uv run bdnex ...`. Make a
shell alias that runs it in the running container (in `~/.bashrc` or `~/.zshrc`):

```bash
alias bdnex='docker exec bdnex bdnex'
bdnex ls --help
bdnex stats
```

`compose.yaml` names the container `bdnex`, which is what `docker exec bdnex` looks for. A command that asks questions in the terminal
(an import that does not settle everything by itself) needs a terminal: `alias bdnex='docker exec -it bdnex bdnex'` gives it one, and a
plain `docker exec` has none. The same works over ssh. Most of the work is done on the web page, which asks its questions itself.

Two things to keep in mind: a path you give is a path **inside** the container (`bdnex import /comics`, not `~/Comics`: it is the
folder you mapped to `/comics`), and the container must be running (`docker compose up -d`). A one-off command that needs no running
container is `docker compose run --rm bdnex bdnex ...` (it starts a second container on the same volumes: do not run two at once on the
same library).

Edit `./config/bdnex.yaml` for the rest (`bdnex config --update` lists every option). New downloads: map their folder as
a volume (the commented `INBOX_DIR` line) and add it to `import.sources` as `/inbox`. Your page fetcher
(`fetch.endpoint`) goes in that file too, never in the image, and it must be reachable from the container. `compose.yaml` has a commented-out FlareSolverr service (optional, highly recommended: it gets the album pages past the site's checks); uncomment it and point `fetch.endpoint` at `http://flaresolverr:8191`.
CBR files are read with `unar`, which the image has (and `bsdtar` as a last resort: it fails on many RAR files, so a CBR whose first page does not show on the web page is usually a missing `unar`). A page that `unar` cannot read (it stops some RAR 5 pages at 512 KiB) is read again with `bsdtar` (or `unrar` / `7z` when there is one) and checked against the page's stored CRC32, so such a file is read, not reported as damaged. The cover check works in the image: OpenCV is a normal
dependency (about 100 MB of the image).

Your own sources (`mysource.py`, [step by step](../dev/first-plugin.md)) go in `./config/plugins/`: they stay when the image is updated, and need no restart.

## Using a library you already have on the host

You can start the container on the library, covers and comics that the command line on the host already uses, and run
both. The library stores the paths of your files **relative to `collection_path`**, so the same database works with
`/comics` in the container and your own folder on the host.

1. In `.env`, point the folders at the host's: `COMICS_DIR` (the host's `collection_path`), `DATA_DIR` (the folder that
   holds `bdnex.sqlite`, by default `~/.local/share/bdnex`; write the full path) and `COVERS_DIR` (the host's `cover.dir`).
2. Keep **two configuration files**. The host keeps its own, with host paths. The container's is the one in `CONFIG_DIR`
   and has container paths:

   ```yaml
   collection_path: /comics
   library: /data/bdnex.sqlite
   cover:
     dir: /covers
   bedetheque:
     pages_dir: /data/pages
   ```

   The library file must have the same name as the host's (`bdnex.sqlite`) or `library:` must name it.

```{important}
**Do not copy your host's `bdnex.yaml` into `CONFIG_DIR`.** `~` in the container is a temporary folder, so bdnex would open,
and create, an empty library there: the page would show nothing while your real library sits in `/data`. `grep -n "~"
config/bdnex.yaml` lists the host paths left in the file, and `docker compose exec bdnex bdnex ls -c` must print your album
count.
```

Both at once is fine for reading and browsing. Do not run two commands that change the library (`import`, `write`, `move`)
at the same time. Use the **same bdnex version** on both sides (`BDNEX_VERSION` in `.env`): a newer bdnex upgrades the
shared database, and an older one then refuses it. A source folder (downloads) is stored once with its real host path:
mount it in the container at the **same path**, or run its imports from the host.

## Behind Traefik, or any proxy

A login lasts `api.session_hours` (a week) and survives restarting the container: the sessions are kept in `/data/bdnex.sqlite.sessions.json` (only a hash of each, readable by the container's user only), so keep `/data` a volume.

The login (a form and a session cookie) travels as it is without HTTPS, so use HTTPS as soon as the page leaves your LAN. Set
`api.behind_proxy: true` in `/config/bdnex.yaml` so that the limit on wrong guesses sees each client, not the proxy, and list the name
you type in the browser in `api.allowed_hosts` (the name only: `bdnex.example.org`, one entry for each name you use). Drop `ports:` and add the
labels shown in `compose.yaml` (router, entrypoint, TLS, port 8765). The proxy must pass `Host` and `Origin` unchanged: the
page refuses a change that comes from another site. You can also let the proxy do the login (Traefik's `basicauth`
middleware) and keep the page's own as a second lock.

### One login only (Authelia, Authentik...)

When the proxy already checks who you are, it can log in to bdnex for you: it adds an [API key](api.md#api-keys) to the requests it lets through, and the
page opens with no second login. bdnex itself stays closed: somebody who reaches the container without the proxy still needs the login or a key.

1. Keep a password (`BDNEX_PASSWORD`), log in once, and make a key on the **Settings** page: *Everything* to do all from the page, or fewer boxes.
2. Let the proxy send it, **after** its own check, and only on the bdnex site:

```
# nginx, in the location that has `auth_request`
proxy_set_header Authorization "Bearer bdnex_...";

# Caddy, after `forward_auth`
reverse_proxy bdnex:8765 {
    header_up Authorization "Bearer bdnex_..."
}
```

```yaml
# Traefik: a middleware listed AFTER Authelia's on the router (`middlewares: authelia, bdnex-key`)
http:
  middlewares:
    bdnex-key:
      headers:
        customRequestHeaders:
          Authorization: "Bearer bdnex_..."
```

Everybody the proxy lets in then has the rights of that key, and the history shows its name. A route the proxy leaves open (a bypass of `/opds` for a
reading app, say) must not add the key: the app sends its own.

```{important}
A page that answers **"this name is not one the server answers to"** reached bdnex, but its name is not in `api.allowed_hosts`.
Write the name as the browser shows it, without `https://` or a trailing `/`, then `docker compose restart bdnex`.
```

## What the page can do

Browse, check matches, edit the metadata of an album (or of every album of a search), change the settings, and run the tasks of the command line:
`init`, `import` (the page asks you which album is right, which side wins a conflict...), `reparse`, `write`, `move`,
`convert`, `repair`, `undo`, `relocate`, the trash and `reset`. See [the web page](webapp.md) and [the API](api.md).
Still on the command line (`docker compose exec bdnex bdnex ...`): `stats --by`, `candidates` and `mark`.
