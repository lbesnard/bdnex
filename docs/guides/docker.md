# Install with Docker

The image runs `bdnex serve`: the web page and the API, with a login. It is meant for one person (or a family) on a
home network, or behind a reverse proxy such as Traefik. Every command of the command line is also in the
container: `docker compose exec bdnex bdnex import ...`.

## Start it

```bash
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
files. The first start writes a configuration and an empty library. Every start opens the library once for writing, which upgrades a library made by an older release (a copy of the old one is kept beside it first, so **back up `/data` before the first start of a release that changes the schema**, as the changelog says). Until a library is upgraded the page says "this bdnex needs schema vN".

| Volume | In the container | What it holds |
|---|---|---|
| `COMICS_DIR` | `/comics` | your comics: the collection (`collection_path`) |
| `CONFIG_DIR` (`./config`) | `/config` | `bdnex.yaml`, your configuration |
| `DATA_DIR` (`./data`) | `/data` | the library (SQLite) |
| `COVERS_DIR` (`./covers`) | `/covers` | the downloaded covers: map it wherever you like, even to another disk |

Keep `/data` and `/config` in volumes: they are your library (the saved pages of `bedetheque.pages_dir` are in `/data/pages`, the trash is inside
your comics folder). If one of the three folders is missing or not yours, the container says so at start and stops. The container runs as `PUID:PGID`, so the files it
writes in your comics folder belong to you, not to root.

## Limits: keep one container from taking the machine

`compose.yaml` gives the container `cpus: 2`, `mem_limit: 2g` and `memswap_limit: 2g` (the same value: the container may not use swap, which is what turns a memory spike into a host that stops answering). Without a limit a container may use every CPU and all the memory of the
host: a runaway task (a long import on a small machine) then slows everything, even your ssh session. With the limit, bdnex slows down or is
restarted (`restart: unless-stopped`) and the machine stays yours.

To change them, edit the lines in `compose.yaml` and apply them with `docker compose up -d` (no rebuild; the container is recreated). Check
what is in force, and what it uses now:

```bash
docker inspect bdnex --format 'cpus={{.HostConfig.NanoCpus}} memory={{.HostConfig.Memory}} memory+swap={{.HostConfig.MemorySwap}}'   # 2000000000, 2147483648 and 2147483648
docker stats bdnex                                                                              # CPU %, memory, I/O (Ctrl-C to leave)
```

A library of tens of thousands of files needs about 0.5 GB for the page; raise `mem_limit` and `memswap_limit` together (`3g`, `4g`) if you write PDFs of hundreds of MB with
`write.workers` above 1, since each file is held whole in memory. If the container is killed for memory, `docker inspect bdnex --format
'{{.State.OOMKilled}}'` says `true`.

If `docker stats` shows the memory climbing over days (the server's log lines end with `server memory …`), one setting to try is `MALLOC_ARENA_MAX: "2"` under `environment:`. It makes the C library share a few memory pools between the server's threads instead of keeping one per thread. It is not in the default file because it was not shown to change anything on a real library; it is harmless to try.

To find out where the memory goes, add `BDNEX_TRACE_MEMORY: "1"` under `environment:` for a while (and keep `mem_limit` at 3g or more). The server then follows every Python allocation (it holds a few hundred MB more and runs several times slower) and, at the end of each task, logs what Python holds (`memory after task #12: Python holds 310.4 MiB`). If the server's size keeps growing while "Python holds" does not, what grows is not Python's (a picture or archive library, or the memory allocator). With `"2"` it also logs, a few minutes after each task and in a thread of its own, the lines of code that hold more than after the task before.

## When the page does not answer

`docker logs --timestamps bdnex` shows the start-up line, every request (`GET /api/albums 200 35 ms (server memory 212 MiB)`; not the pictures and the page's own files, unless one made the server grow by 20 MB or more: that line ends with `, +45 MiB`), what each task says (`#263 Reading 12 files...`), when a task starts and ends with the memory the server holds (at its end also what is left after the server gave back what is free, how many Python objects and small blocks are alive, how much memory `malloc` has handed out and not got back (and how much of it is in big blocks: pictures, pages, a library's buffers), and which kinds of Python object grew since the task before: a number that keeps rising from one task to the next is memory somebody holds, a leak, while the size of the process alone also moves with fragmentation), and a warning for every request that took 3 s or more (`slow request: ... took 41.2 s`). A long task or one slow request just before the silence is the first thing to look for. The image starts the server with `-v`; add `-vv` to its command for more detail (every read, cache hit and download). What you run yourself with `docker exec bdnex bdnex ...` prints in your terminal, not in `docker logs`; add `--log-file /data/bdnex.log` to keep it.

Then check the host (`uptime`, `free -h`, `df -h`, `dmesg -T | tail`), `docker inspect bdnex --format '{{.State.OOMKilled}} {{.RestartCount}}'`, and that `/comics` still lists (a stalled network mount freezes everything that reads it).

## The library file and Docker volumes

The library (`/data/bdnex.sqlite`) is kept in SQLite's write-ahead-log mode (`library_wal: true`): the page's reads and a task's writes do not
wait for each other, and you will see `bdnex.sqlite-wal` and `bdnex.sqlite-shm` beside the file while bdnex runs (they go when the last
connection closes). It needs `/data` on a **local disk**. On a network share (NFS, SMB) set `library_wal: false` in `/config/bdnex.yaml`: the
file is then switched back at the next start. To copy the library while bdnex runs, use `sqlite3 bdnex.sqlite ".backup copy.sqlite"`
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

After changing `compose.yaml` run `docker compose up -d` (it recreates the container); after changing `bdnex.yaml` restart it
(`docker compose restart bdnex`). Files bdnex writes in `/comics` belong to `PUID:PGID`, so give them your own ids (`id -u`, `id -g`).

## The first time

The album list (what file names are matched against) is downloaded by the command line, once:

```bash
docker compose exec bdnex bdnex init
docker compose exec bdnex bdnex import --as-is /comics     # or any other command; see the guides
```

## Using `bdnex` from your shell

In the image `bdnex` is installed on the `PATH`: there is no `uv` in it, so the command is `bdnex ...`, not `uv run bdnex ...`. Make a
shell alias that runs it in the running container (in `~/.bashrc` or `~/.zshrc`):

```bash
alias bdnex='docker compose -f ~/bdnex/compose.yaml exec bdnex bdnex'   # the path of your compose.yaml
bdnex ls --help
bdnex                           # the screen works: `exec` gives the container a terminal
```

`docker compose exec` is the right form here: the service is called `bdnex`, but the container's own name is made by Compose
(`<folder>-bdnex-1`), so `docker exec bdnex ...` finds nothing unless you set `container_name: bdnex` in `compose.yaml`. With it,
`alias bdnex='docker exec -it bdnex bdnex'` works too (`-it` is needed for the review screen and for questions; a plain `docker exec`
has no terminal). The same works over ssh.

Two things to keep in mind: a path you give is a path **inside** the container (`bdnex import /comics`, not `~/Comics`: it is the
folder you mapped to `/comics`), and the container must be running (`docker compose up -d`). A one-off command that needs no running
container is `docker compose run --rm bdnex bdnex ...` (it starts a second container on the same volumes: do not run two at once on the
same library).

Edit `./config/bdnex.yaml` for the rest (`bdnex config --update` lists every option). New downloads: map their folder as
a volume (the commented `INBOX_DIR` line) and add it to `import.sources` as `/inbox`. Your page fetcher
(`fetch.endpoint`) goes in that file too, never in the image, and it must be reachable from the container. `compose.yaml` has a commented-out FlareSolverr service (optional, highly recommended: it gets the album pages past the site's checks); uncomment it and point `fetch.endpoint` at `http://flaresolverr:8191`.
CBR files are read with `unar`, which the image has (and `bsdtar` as a last resort: it fails on many RAR files, so a CBR whose first page does not show on the web page is usually a missing `unar`). The cover check works in the image: OpenCV is a normal
dependency (about 100 MB of the image).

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

```{important}
A page that answers **"this name is not one the server answers to"** reached bdnex, but its name is not in `api.allowed_hosts`.
Write the name as the browser shows it, without `https://` or a trailing `/`, then `docker compose restart bdnex`.
```

## What the page can do

Browse, check matches, edit the metadata of an album (or of every album of a search), change the settings, and run the tasks of the command line:
`init`, `import` (the page asks you which album is right, which side wins a conflict...), `reparse`, `write`, `move`,
`convert`, `repair`, `undo`, `relocate`, the trash and `reset`. See [the web page](webapp.md) and [the API](api.md).
Still on the command line (`docker compose exec bdnex bdnex ...`): `missing`, `stats --by`, `candidates`, `mark`, and the review screen `bdnex`.
