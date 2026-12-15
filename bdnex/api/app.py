"""The FastAPI application.

Reading: the database is opened read-only for every request. Changing (jobs, review answers) is off unless
``api.allow_changes`` is true, and then needs the login whenever one is set (the token as a bearer header, or the
user name and password as HTTP Basic, which a browser asks for and then remembers), a header a web page of another site
cannot send, and a request from the page's own address.
"""

from __future__ import annotations

import contextlib
import functools
import logging
import os
import shlex
import sqlite3
import time
from pathlib import Path
from typing import Any, Optional

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from bdnex import ratings
from bdnex.api import auth, settings_api
from bdnex.api.history import History
from bdnex.api.backup_keeper import BackupKeeper
from bdnex.api.watch import Watcher
from bdnex.api.jobs import SPECS, Busy, JobError, JobManager, progress_of
from bdnex.formatting import mebibytes, process_bytes, process_memory, trim_heap
from bdnex.config import Settings, user_config_path
from bdnex.api.browse_api import details_of
from bdnex.library import Library, browse, journal, series_list
from bdnex.organizer import template as tpl_module
from bdnex.library.query import QueryError

STATIC = Path(__file__).resolve().parent / "static"
MAX_LIMIT = 1000
from bdnex.ui.edit_cmd import MAX_BULK  # albums one edit may change (the CLI has the same limit)
MAX_BODY = 1_000_000  # bytes of a request body: the page sends a few lines of JSON
LOOPBACK_NAMES = {"localhost", "127.0.0.1", "::1"}  # what `Host` says when the server is reached on this machine


def bare_name(text: str) -> str:
    """The host name in a `Host` header or in `api.allowed_hosts`: lower case, without a scheme, a path or a port. A pasted address
    (`https://bdnex.example.org/`) is a mistake people make, and it should work rather than lock them out."""
    name = text.strip().lower().split("://", 1)[-1].split("/", 1)[0]
    if name.startswith("["):
        return name[1:name.index("]")] if "]" in name else name
    return name.rsplit(":", 1)[0] if name.count(":") == 1 else name


class JobRequest(BaseModel):
    command: str
    preview: bool = True        # a preview changes nothing: the real run has to be asked for
    query: list[str] = []
    paths: list[str] = []
    copy_files: bool = False    # `move` leaves the originals where they are
    as_is: bool = False         # `move` only puts the files in place: no tags, no conversion, nothing rebuilt
    batch: Optional[str] = None
    interactive: bool = False   # a real run asks its questions on the page (else it never asks)
    delete_originals: bool = False  # write / move / convert, not asking: a converted original goes to the trash
    steps: list[str] = []       # import: match and / or fetch
    auto: str = ""              # import: how much to ask (`strong`, `all`)
    files: str = ""             # import: `database_only` (touch no file) or `no_move`
    force: bool = False         # import: redo the steps for files that are done (rematch a file)
    backup: str = ""            # restore: the name of the copy to go back to
    formats: list[str] = []     # convert: `pdf` and / or `cbr`
    older_than: Optional[int] = None  # trash-empty: only what was trashed that many days ago
    id: Optional[int] = None    # trash-restore: the trash entry
    place: bool = False         # trash-restore: then move it where its album belongs
    old: Optional[str] = None   # relocate: the folder the files used to be in
    new: Optional[str] = None   # relocate: the folder they are in now
    album: Optional[str] = None  # apply-album: the album's number at the source, or its page address
    only: Optional[str] = None   # komga-push / komga-show: `books` or `series`
    fields: list[str] = []       # komga-push / komga-show: only these fields
    with_review: bool = False    # komga-push: also the files whose match waits for a review
    all: bool = False            # update: read every file again, not only the changed ones
    check_formats: list[str] = []  # update: only `cbz` and / or `cbr` files
    not_read_for: str = ""       # update: skip the files read in the last `30m` / `10h` / `2d`
    series: Optional[int] = None  # author-read: read the page of this series (its number on the site) of the author's page, not the author's own
    person: Optional[int] = None  # author-read: the person (their number in the library) whose page on the site is read
    again: bool = False          # quality: measure the files that have a number too
    refresh: bool = False        # author-read: ask the site again, even if the page was read
    queue: bool = False          # another job runs: wait for it (status `queued`) instead of being refused


class SettingsChange(BaseModel):
    changes: dict[str, Any]     # {"write.pdf": "tag", "import.workers": 2}
    preview: bool = True


class MarksChange(BaseModel):
    q: str
    set: dict[str, str] = {}
    remove: list[str] = []
    albums: bool = False       # mark the albums the query finds, not the files
    preview: bool = False


class TrashDelete(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=5000)


class FileSpare(BaseModel):
    spare: bool = True


class SeriesComplete(BaseModel):
    complete: bool = True


class FileFavorite(BaseModel):
    favorite: bool = True


class FilesFavorite(BaseModel):
    file_ids: list[int] = Field(max_length=2000)  # (an empty list is refused by the handler, after the guard)
    favorite: bool = True


class FileTrash(BaseModel):
    reason: str = "moved to the trash from the web page"


class Login(BaseModel):
    username: str
    password: str
    remember: bool = True  # the login form's "remember me"; a script that does not say keeps the long session


class QuestionAnswer(BaseModel):
    question: int               # the id of the question being answered
    choice: Optional[int] = None
    choices: list[int] = []
    text: str = ""


class AlbumEdit(BaseModel):
    preview: bool = True        # a preview shows the changes and stores nothing
    fields: dict[str, Any]      # the album's fields as `bdnex edit` shows them: title, volume, credits {role: [names]}, ...
    kind: Optional[str] = None  # `oneshot`: the album leaves its series; `series`: a one-shot joins `fields.series` (kept across re-imports)
    restore: list[str] = []     # fields (the form's keys) to put back to what the site says: your edit of each is forgotten
    only_file: Optional[int] = None  # a file id: when other files share the album, this file gets an album of its own first, and only it changes


class BulkEdit(BaseModel):
    q: str                      # which albums, as in `bdnex ls`
    set: list[str]              # `publisher=Soleil`, `genres=Humour; Fantasy`, `credits.Writer=A; B` (as `bdnex edit --set`)
    preview: bool = True


class ReviewAnswer(BaseModel):
    action: str                 # keep | unlink | rematch | album
    album: Optional[str] = None  # `album`: the album's number at the source, or its page address
    interactive: bool = False    # `rematch`: let the task ask which album, on the page


GROWTH_LOGGED = 20 << 20  # bytes: a request after which the server holds this much more than at the last one is logged even if it is a picture
SLOW_REQUEST = 3.0  # seconds: a request slower than this is logged as a warning


def create_app(settings: Settings, token: Optional[str] = None, allow_changes: Optional[bool] = None,
               password: Optional[str] = None, username: Optional[str] = None):
    """The application for ``settings``; ``token`` (default ``api.token``) is required when set; ``allow_changes``
    (default ``api.allow_changes``) lets the page run jobs and answer reviews. ``password`` (default ``api.password``)
    with ``username`` (default ``api.username``) is a login for browsers: HTTP Basic."""
    try:
        from importlib.metadata import version
        __version__ = version("bdnex")
    except Exception:
        __version__ = "unknown"
    from bdnex.api import buildinfo
    build = buildinfo.describe(__version__)  # once: it may ask git

    token = settings.api.token if token is None else token
    allow_changes = settings.api.allow_changes if allow_changes is None else allow_changes
    password = settings.api.password if password is None else password
    username = settings.api.username if username is None else username
    jobs = JobManager(settings)
    history = History(Path(str(settings.library_path) + ".changes.jsonl"))
    watcher = Watcher(settings, jobs)
    app = FastAPI(
        title="bdnex", version=__version__, docs_url=None, redoc_url=None, openapi_url=None,  # served below, behind the login
        description="Read-only view of your bdnex library. The `q` parameter takes the same terms as "
                    "`bdnex ls` (`series:nains year:2010..2015 ^genre:humour`).")
    from bdnex.api import komga_api as _komga_api
    app.router.on_startup.append(lambda: _komga_api.warm(settings))  # the list of Komga's books is read before the first click (not for a test client)
    from bdnex.api import link_api as _link_api
    app.router.on_startup.append(lambda: _link_api.warm(settings))  # the album list is built in the background: the first "Match with an album…" is as quick as the next (not for a test client)
    app.router.on_startup.append(watcher.start)  # looks at the import sources when `watch.enabled` (not for a test client)
    app.router.on_shutdown.append(watcher.stop)
    keeper = BackupKeeper(settings)
    app.router.on_startup.append(keeper.start)  # copies of the library file now and then (`backup.*`; not for a test client)
    app.router.on_shutdown.append(keeper.stop)

    throttle, sessions = auth.Throttle(), auth.Sessions(settings.api.session_hours, path=Path(str(settings.library_path) + ".sessions.json") if password else None)  # beside the library (a volume in Docker): a restart keeps the logins

    def client(request: Request) -> str:
        """Who is asking, for the limit on wrong guesses. Behind a proxy that is the LAST address it forwarded (`api.behind_proxy`): a
        proxy appends the address it saw, so the first entries are whatever the client chose to send (a guess counted against a new
        address each time would never lock anybody); else every visitor would look like the proxy and one bad guesser would lock everybody out."""
        if settings.api.behind_proxy:
            forwarded = request.headers.get("x-forwarded-for", "").split(",")[-1].strip()
            if forwarded:
                return forwarded
        return request.client.host if request.client else "?"

    loopback_server = settings.api.host in ("127.0.0.1", "localhost", "::1")
    host_names = {bare_name(name) for name in settings.api.allowed_hosts} | (LOOPBACK_NAMES if loopback_server else set())

    def host_ok(request: Request) -> bool:
        """DNS rebinding: a page of another site whose name points at this machine sends `Host: its-name` and passes every same-origin
        check. A server listening only on this machine answers to its own names (and `api.allowed_hosts`); one reachable from elsewhere
        answers to any name unless `api.allowed_hosts` lists them."""
        if not host_names:
            return True
        return bare_name(request.headers.get("host", "")) in host_names

    def secure(request: Request) -> bool:
        scheme = request.headers.get("x-forwarded-proto", "") if settings.api.behind_proxy else ""
        return (scheme or request.url.scheme) == "https"

    def refuse(request: Request, tried: bool) -> HTTPException:
        """401 for a request without a valid login. The page's own requests get no Basic challenge (the browser's login
        box would come up over the page's login form); other clients (curl) do."""
        headers = {"X-Bdnex-Login": "password" if password else "token"}
        if not request.headers.get("x-bdnex-page"):
            headers["WWW-Authenticate"] = 'Basic realm="bdnex", charset="UTF-8"' if password else "Bearer"
        return HTTPException(401, "a login is required" if password else "a valid `Authorization: Bearer <token>` header is required",
                             headers=headers)

    def allowed(request: Request) -> None:
        if not token and not password:
            return
        who = client(request)
        wait = throttle.wait(who)
        if wait:
            raise HTTPException(429, f"too many wrong guesses: try again in {wait} s", headers={"Retry-After": str(wait)})
        scheme, _, value = request.headers.get("authorization", "").partition(" ")
        scheme = scheme.lower()
        if token and scheme == "bearer" and auth.same(value, token):
            return
        if password and scheme == "basic":
            name, secret = auth.basic_credentials(value)
            if auth.login_ok(name, secret, username, password):
                return
        if password and sessions.valid(request.cookies.get(auth.COOKIE)):
            return
        if scheme in ("basic", "bearer"):  # a login was offered and is wrong
            throttle.failed(who)
        raise refuse(request, bool(scheme))

    def can_change(request: Request) -> None:
        """A change needs: changes enabled, the token (if any), our own header, and no foreign origin."""
        allowed(request)
        request.state.change = True  # `protect` records it in the history once it went through
        if not allow_changes:
            raise HTTPException(403, "changes are disabled: set `api.allow_changes: true` in the configuration "
                                     "(or start the server with --allow-changes)")
        if request.headers.get("x-requested-with") != "bdnex":
            raise HTTPException(403, "missing the `X-Requested-With: bdnex` header")
        origin = request.headers.get("origin")
        if origin and origin.split("://", 1)[-1] != request.headers.get("host"):
            raise HTTPException(403, "this request comes from another site")

    def library():
        if not settings.library_path.exists():
            raise HTTPException(503, f"no library yet ({settings.library_path}): run `bdnex import` first")
        try:
            lib = Library.for_settings(settings, readonly=True)
        except Exception as err:
            raise HTTPException(503, str(err)) from err
        try:
            yield lib
        finally:
            lib.close()

    app.mount("/static", StaticFiles(directory=STATIC), name="static")  # the page's own files: nothing of the library
    guarded = [Depends(allowed)]
    changing = [Depends(can_change)]

    def terms(q: str) -> list[str]:
        try:
            return shlex.split(q)
        except ValueError as err:
            raise HTTPException(400, f"bad query: {err}") from err

    def page(rows: list[dict[str, Any]], limit: int, offset: int) -> dict[str, Any]:
        return {"count": len(rows), "offset": offset, "limit": limit, "items": rows[offset:offset + limit]}

    @app.get("/healthz", include_in_schema=False)
    def healthz():  # for a container's health check: no login, nothing of the library
        return {"status": "ok"}

    @app.get("/openapi.json", include_in_schema=False, dependencies=guarded)
    def openapi_json():  # the whole schema, every writing route included: behind the login like the rest
        return app.openapi()

    @app.get("/docs", response_class=HTMLResponse, include_in_schema=False, dependencies=guarded)
    def swagger_page():
        from fastapi.openapi.docs import get_swagger_ui_html

        return get_swagger_ui_html(openapi_url="/openapi.json", title="bdnex API")

    @app.get("/redoc", response_class=HTMLResponse, include_in_schema=False, dependencies=guarded)
    def redoc_page():
        from fastapi.openapi.docs import get_redoc_html

        return get_redoc_html(openapi_url="/openapi.json", title="bdnex API")

    def versioned_page() -> str:
        """index.html with a version on its script and style addresses: a browser keeping an old `app.css` beside a newer
        page (or the reverse) draws it broken, so a changed file is a new address."""
        page = (STATIC / "index.html").read_text(encoding="utf-8")
        for name in ("app.css", "app.js", "library.js", "dupes.js", "editions.js", "paths.js", "wishlist.js", "imports.js", "theme.js"):
            stamp = f"{(STATIC / name).stat().st_mtime_ns:x}"
            page = page.replace(f'/static/{name}"', f'/static/{name}?v={stamp}"')
        return page

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def home(request: Request):
        """The page. With a password and no valid login a browser gets the login form (status 401, so nothing caches it
        as the page); other clients get the plain 401 and its challenge."""
        if password:
            try:
                allowed(request)
            except HTTPException as err:
                if err.status_code == 401 and "text/html" in request.headers.get("accept", ""):
                    return HTMLResponse((STATIC / "login.html").read_text(encoding="utf-8"), status_code=401)
                raise
        return HTMLResponse(versioned_page(), headers={"Cache-Control": "no-cache"})

    @app.post("/api/login", include_in_schema=False)
    def login(body: Login, request: Request, response: Response):
        if not password:
            raise HTTPException(404, "this server has no password")
        who = client(request)
        wait = throttle.wait(who)
        if wait:
            raise HTTPException(429, f"too many wrong guesses: try again in {wait} s", headers={"Retry-After": str(wait)})
        if request.headers.get("x-requested-with") != "bdnex":
            raise HTTPException(403, "missing the `X-Requested-With: bdnex` header")
        if not auth.login_ok(body.username, body.password, username, password):
            throttle.failed(who)
            raise HTTPException(401, "wrong user name or password")
        throttle.succeeded(who)
        # "remember me": a cookie that lasts `api.session_hours`; without it a short one. Never a cookie "for the session": a phone's home-screen app
        # (Dashy's shortcut in Firefox) may drop those, and sends us back to the login. Lax, not strict: opening the page from another app is a
        # cross-site visit, and a strict cookie would not go with it (a change still needs the header and a same-site Origin)
        response.set_cookie(auth.COOKIE, sessions.start(body.remember), max_age=int(sessions.ttl if body.remember else min(sessions.ttl, auth.SHORT_SESSION_HOURS * 3600)),
                            httponly=True, samesite="lax", secure=secure(request), path="/")
        return {"ok": True}

    @app.post("/api/logout", include_in_schema=False)
    def logout(request: Request, response: Response):
        if request.headers.get("x-requested-with") != "bdnex":
            raise HTTPException(403, "missing the `X-Requested-With: bdnex` header")
        sessions.end(request.cookies.get(auth.COOKIE))
        response.delete_cookie(auth.COOKIE, path="/")
        return {"ok": True}

    @app.exception_handler(sqlite3.OperationalError)
    async def library_busy(request: Request, err: sqlite3.OperationalError):
        """The library is held by a long write (an import, a write of tags): say so and ask to try again, instead of a 500 with a traceback in the log."""
        if "locked" not in str(err) and "busy" not in str(err):
            raise err
        return JSONResponse({"detail": "the library is busy (a task is writing to it): try again in a moment"}, status_code=503, headers={"Retry-After": "5"})

    memory_seen = [process_bytes()]

    @app.middleware("http")
    async def protect(request: Request, call_next):
        """Small bodies only, and headers that keep the page from being framed, sniffed or fed from elsewhere."""
        if not host_ok(request):
            seen = bare_name(request.headers.get("host", ""))[:100]
            return Response(f"this name is not one the server answers to: `{seen}`. Add it to `api.allowed_hosts` (the name only, "
                            "without https:// or a path)", status_code=400, media_type="text/plain")
        length = request.headers.get("content-length") or "0"
        if not length.isdigit():
            return Response("a bad Content-Length", status_code=400)
        if int(length) > MAX_BODY:
            return Response("the request is too big", status_code=413)
        if "chunked" in request.headers.get("transfer-encoding", "").lower():  # no length to check: the body could be any size
            return Response("send the body with a Content-Length", status_code=411)
        began = time.monotonic()
        response = await call_next(request)
        took = time.monotonic() - began
        quiet = request.url.path.startswith(("/static", "/healthz")) or request.url.path.endswith(("/cover", "/thumb")) or "/page/" in request.url.path
        held = process_bytes()
        grew = held and held - memory_seen[0] >= GROWTH_LOGGED  # a picture or a page that made the server grow is worth a line too
        gain = f", +{mebibytes(held - memory_seen[0])}" if grew else ""
        memory_seen[0] = held or memory_seen[0]
        logging.getLogger("bdnex.api").log(logging.DEBUG if quiet and not grew else logging.INFO, "%s %s %s %.0f ms (server memory %s%s)",
                                           request.method, request.url.path, response.status_code, took * 1000, mebibytes(held) if held else "?", gain)
        if took >= SLOW_REQUEST:  # what `docker logs` shows when the page "does not answer": which request, how long
            logging.getLogger("bdnex.api").warning("slow request: %s %s took %.1f s (status %s, server memory %s)", request.method, request.url.path, took, response.status_code, process_memory() or "?")
        if getattr(request.state, "change", False) and response.status_code < 400:
            who = (username if password else "token" if token else "local") + "@" + client(request)
            history.record(who, request.method, request.url.path, response.status_code, getattr(request.state, "detail", None))
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if not request.url.path.startswith(("/docs", "/redoc", "/openapi.json")):  # the API docs page uses a CDN
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
                "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        return response

    @app.get("/api/history", dependencies=guarded, summary="What the page and the API changed: who, when, what (newest first)")
    def history_view(limit: int = Query(100, ge=1, le=MAX_LIMIT), offset: int = Query(0, ge=0)):
        total, items = history.recent(limit, offset)
        return {"count": total, "offset": offset, "limit": limit, "items": items}

    @app.get("/api/health", dependencies=guarded, summary="Is the server up, and which library does it read?")
    def health(lib: Library = Depends(library)):
        return {"status": "ok", "version": __version__, "schema": lib.schema_version, "token_required": bool(token), "login_required": bool(password)}

    @app.get("/api/stats", dependencies=guarded, summary="What the library holds, as `bdnex stats --json`")
    def stats(q: str = Query("", description="only these albums and files (`bdnex ls` terms)"), lib: Library = Depends(library)):
        from bdnex.ui import stats_cmd

        try:
            return stats_cmd.summary(lib, terms(q))
        except QueryError as err:
            raise HTTPException(400, f"bad query: {err}") from err

    @app.get("/api/fields", dependencies=guarded, summary="The fields a query can use, with their kind and help")
    def fields():
        from bdnex.ui import stats_cmd

        return {"items": stats_cmd.field_list()}

    @app.get("/api/albums", dependencies=guarded, summary="Albums matching a query")
    def albums(q: str = Query("", description="`bdnex ls` terms"), limit: int = Query(100, ge=1, le=MAX_LIMIT),
               offset: int = Query(0, ge=0), lib: Library = Depends(library)):
        try:
            total, rows = lib.page(terms(q), limit=limit, offset=offset)
        except QueryError as err:
            raise HTTPException(400, f"bad query: {err}") from err
        return {"count": total, "offset": offset, "limit": limit, "items": rows}

    @app.get("/api/albums/{album_id}", dependencies=guarded, summary="One album, with its files")
    def album(album_id: int, lib: Library = Depends(library)):
        found = lib.get_album(album_id)
        if found is None:
            raise HTTPException(404, f"no album {album_id}")
        found["files"] = lib.files_for_album(album_id)
        found["weighted"] = ratings.weighted(found.get("rating"), ratings.votes_of(found), ratings.library_mean(lib.conn))
        from bdnex.library.models import effective

        found["in_use"] = {key: effective(found, key) for key in ("collection", "cycle")}  # what the edit form shows: yours, else the site's
        from bdnex.library import manual

        found["site"] = manual.site_form(settings, lib, album_id) or {}  # what the site says, offline: the edit form's Restore buttons
        found["path_fields"] = sorted(tpl_module.form_fields_used(settings.paths))  # the fields the form colours: they decide where the file goes
        found["marks"] = lib.attrs_of("album", album_id)
        names = sorted({name for people in (found.get("credits") or {}).values() for name in people})
        found["people"] = {r["name"]: {"id": r["id"], "site": r["bedetheque_id"]} for r in lib.conn.execute(  # a credit opens its author's popup
            f"SELECT id, name, bedetheque_id FROM people WHERE name IN ({','.join('?' * len(names))})", names)} if names else {}
        from bdnex.library import editions as edition_list

        found["editions"] = [{"id": str(e["id"]), "name": edition_list.name(e), "text": edition_list.describe(e)} for e in edition_list.editions_of(lib, found)]
        for file in found["files"]:
            file["marks"] = lib.attrs_of("file", file["id"])
        return found

    def apply_edits(lib_edit: Library, changes: dict[int, dict[str, Any]], label: str = "Edit albums") -> None:
        with journal.record(lib_edit, label):  # one step for undo and redo
            for album_id, change in changes.items():
                lib_edit.edit_album(album_id, change)

    @app.post("/api/albums/{album_id}/edit", dependencies=guarded,
              summary="**Change (unless a preview):** edit an album's metadata by hand, as `bdnex edit` does")
    def album_edit(album_id: int, body: AlbumEdit, request: Request):
        from bdnex.ui import edit_cmd

        if not body.preview:
            can_change(request)
            if jobs.busy():
                raise HTTPException(409, "a task is running: wait for it to finish, or cancel it")
        lib = Library.for_settings(settings, readonly=body.preview)
        stack = contextlib.ExitStack()  # a real edit is one step for undo and redo (a preview writes nothing)
        step = stack.enter_context(journal.record(lib, f"Edit album {album_id}")) if not body.preview else None
        try:
            album = lib.get_album(album_id)
            if album is None:
                raise HTTPException(404, f"no album {album_id}")
            if step is not None:
                names = sorted({*body.fields, *(["kind"] if body.kind else []), *(["restore"] if body.restore else [])})
                step.label = f"Edit “{album.get('title') or album_id}”: {', '.join(names)[:80]}"
            problems: list[str] = []
            split = ""
            if body.only_file is not None:
                from bdnex.library import twins

                file = lib.file_by_id(body.only_file)
                if file is None or file.get("album_id") != album_id:
                    raise HTTPException(404, "that file is not linked to this album")
                others = [f for f in lib.files_for_album(album_id) if f["path"] != file["path"]]
                if others:
                    split = f"this file gets an album of its own (it shared this one with {len(others)} other file(s)): only it changes"
                    if not body.preview:
                        album_id = twins.own_album(lib, file["path"], album.get("volume"), album.get("alternate_number"))
                        album = lib.get_album(album_id)
            if body.kind not in (None, "", "oneshot", "series"):
                raise HTTPException(400, "`kind` is `oneshot` or `series` (or left out)")
            fields = {k: v for k, v in body.fields.items() if k not in body.restore}  # a restored field is not also an edit
            restore = list(dict.fromkeys(body.restore))
            if restore:
                from bdnex.library import manual

                known = {key for key, _, _ in manual.FIELDS} | {"genres"}
                if not set(restore) <= known:
                    raise HTTPException(400, f"cannot restore: {', '.join(sorted(set(restore) - known))}")
                site = manual.site_form(settings, lib, album_id)
                if site is None:
                    raise HTTPException(400, "this album is not from the site (or its page is not stored): there is nothing to go back to")
            leaves = body.kind == "oneshot" and album["kind"] == "series"
            joins = ""
            if body.kind == "oneshot" or (body.kind == "series" and album["kind"] != "series"):
                typed = fields.pop("series", None)  # not an edit: a one-shot has no series, and a series to join is not a rename
                if body.kind == "series":
                    joins = str(typed or "").strip()
                    if not joins:
                        raise HTTPException(400, "type the name of the series the album joins")
            change = edit_cmd.doc_changes(album, fields, problems)
            if problems:
                raise HTTPException(400, "; ".join(problems))
            lines = edit_cmd.describe_changes({album_id: album}, {album_id: change}) if change else []
            if split:
                lines.insert(0, split)
            if leaves:
                lines.append(f"series: {album.get('series')!r} -> (none): the album leaves its series and becomes a one-shot")
            if change and not body.preview:
                apply_edits(lib, {album_id: change})
            if joins:
                lines.append(f"series: (none) -> {joins!r}: the album joins that series")
            for key in restore:
                lines.append(f"{key}: back to what the site says ({(site.get(key) or '(nothing)')[:60]!r}); your edit of it is forgotten")
            if restore and not body.preview:
                manual.forget_edits(lib, album_id, restore)
            if leaves and not body.preview:
                lib.make_oneshot(album_id)
            if joins and not body.preview:
                lib.assign_series(album_id, joins)
            change = change or ({"split": True} if split and not body.preview else {})
            change = change or ({"kind": "oneshot"} if leaves else {"kind": "series"} if joins else {"restore": restore} if restore else {})
            return {"changed": bool(change), "stored": bool(change) and not body.preview, "changes": lines,
                    "album": lib.get_album(album_id) if not body.preview else album}
        except (ValueError, KeyError) as err:
            raise HTTPException(400, str(err)) from err
        finally:
            stack.close()  # (the step is kept here)
            lib.close()

    @app.post("/api/edit", dependencies=guarded,
              summary="**Change (unless a preview):** one change on every album a query finds, as `bdnex edit --set`")
    def bulk_edit(body: BulkEdit, request: Request):
        from bdnex.ui import edit_cmd

        if not body.q.strip():
            raise HTTPException(400, "give a query: this changes every album it finds")
        if not body.set:
            raise HTTPException(400, "nothing to set")
        if not body.preview:
            can_change(request)
            if jobs.busy():
                raise HTTPException(409, "a task is running: wait for it to finish, or cancel it")
        try:
            assignments = edit_cmd.parse_assignments(body.set)
        except ValueError as err:
            raise HTTPException(400, f"bad value: {err}") from err
        lib = Library.for_settings(settings, readonly=body.preview)
        try:
            try:
                rows = [r for r in lib.query(terms(body.q)) if r.get("id")]
            except QueryError as err:
                raise HTTPException(400, f"bad query: {err}") from err
            if len(rows) > MAX_BULK:
                raise HTTPException(400, f"{len(rows)} albums: narrow the query (at most {MAX_BULK} at once)")
            albums = {r["id"]: lib.get_album(r["id"]) for r in rows}
            changes, problems, skipped = {}, [], 0
            for album in albums.values():
                if "series" in assignments and album["kind"] != "series":
                    skipped += 1
                    continue
                change = edit_cmd.doc_changes(album, dict(assignments), problems)
                if change:
                    changes[album["id"]] = change
            if problems:
                raise HTTPException(400, "; ".join(problems[:5]))
            if not body.preview:
                apply_edits(lib, changes, f"Edit {len(changes)} album(s): {', '.join(sorted(a.split('=', 1)[0] for a in body.set))[:80]}")
            return {"matched": len(albums), "changed": len(changes), "skipped": skipped, "stored": not body.preview and bool(changes),
                    "changes": edit_cmd.describe_changes(albums, changes)[:400]}
        except (ValueError, KeyError) as err:
            raise HTTPException(400, str(err)) from err
        finally:
            lib.close()

    @app.get("/api/albums/{album_id}/cover", dependencies=guarded, summary="The album's cover image")
    def cover(album_id: int, lib: Library = Depends(library)):
        found = lib.get_album(album_id)
        if found is None:
            raise HTTPException(404, f"no album {album_id}")
        kept = found.get("cover_file")
        target = (settings.cover_path / kept) if kept else None
        # the stored name is relative to cover.dir; never serve anything that resolves outside of it
        if target is None or not target.is_file() or settings.cover_path.resolve() not in target.resolve().parents:
            raise HTTPException(404, "this album has no saved cover (`bdnex import --fetch` downloads it)")
        return FileResponse(target, headers={"Cache-Control": "private, max-age=600"})

    def file_change(request: Request, file_id: int, act, label: Optional[str] = None):
        """One change on one file of the library, under the same rules as every other change. With a ``label`` it is one step for undo and redo
        (only changes of the library's rows: a change that also moves a file on the disk, the trash, gives none)."""
        can_change(request)
        if jobs.busy():
            raise HTTPException(409, "a task is running: wait for it to finish, or cancel it")
        lib = Library.for_settings(settings)
        try:
            row = lib.file_by_id(file_id)
            if row is None:
                raise HTTPException(404, f"no file {file_id}")
            if label is None:
                return act(lib, row)
            with journal.record(lib, f"{label}: {row['path'].rsplit('/', 1)[-1]}"):
                return act(lib, row)
        finally:
            lib.close()

    @app.post("/api/files/{file_id}/spare", dependencies=guarded, summary="**Change:** mark a file as a spare version of its album (or not)")
    def file_spare(file_id: int, body: FileSpare, request: Request):
        def act(lib, row):
            if body.spare:  # a spare version needs a main file: the only file of an album is never an extra version of it
                if row.get("album_id") is None:
                    raise HTTPException(409, "this file has no album: link it to one first (a spare version is an extra file of an album)")
                if not [f for f in lib.files_for_album(row["album_id"]) if f["path"] != row["path"] and not f["spare"]]:
                    raise HTTPException(409, "this is the main file of its album and no other file holds it: make another file the main one first "
                                             "(a spare version needs a main file, or `move` would send the only copy to the spare versions folder)")
            lib.set_file_fields(row["path"], spare=int(body.spare))
            return {"spare": body.spare, "note": "`move` puts it in the spare versions folder" if body.spare else "`move` puts it with its album"}
        return file_change(request, file_id, act, "Spare version" if body.spare else "Not a spare version")

    @app.post("/api/files/{file_id}/favorite", dependencies=guarded,
              summary="**Change:** put the heart on a file, or take it off (the mark `favorite`: `attr:favorite`, and the Library's Favorites filter)")
    def file_favorite(file_id: int, body: FileFavorite, request: Request):
        def act(lib, row):
            if body.favorite:
                lib.set_attr("file", row["id"], "favorite", "yes")
            else:
                lib.remove_attr("file", row["id"], "favorite")
            return {"favorite": body.favorite}
        return file_change(request, file_id, act, "Favorite" if body.favorite else "Not a favorite")

    @app.post("/api/favorites", dependencies=guarded,
              summary="**Change:** put the heart on several files (or take it off), as one step for Undo")
    def files_favorite(body: FilesFavorite, request: Request):
        can_change(request)
        if not body.file_ids:
            raise HTTPException(400, "give at least one file")
        if jobs.busy():
            raise HTTPException(409, "a task is running: wait for it to finish, or cancel it")
        with Library.for_settings(settings) as lib, journal.record(lib, f"{'Favorite' if body.favorite else 'Not a favorite'}: {len(body.file_ids)} file(s)"):
            unknown = [file_id for file_id in dict.fromkeys(body.file_ids) if lib.file_by_id(file_id) is None]
            if unknown:  # checked first: one that does not exist must not leave the others changed
                raise HTTPException(404, f"no file {unknown[0]}")
            for file_id in dict.fromkeys(body.file_ids):
                if body.favorite:
                    lib.set_attr("file", file_id, "favorite", "yes")
                else:
                    lib.remove_attr("file", file_id, "favorite")
        request.state.detail = {"files": len(body.file_ids), "favorite": body.favorite}
        return {"files": len(set(body.file_ids)), "favorite": body.favorite}

    @app.post("/api/files/{file_id}/unlink", dependencies=guarded, summary="**Change:** forget which album a file belongs to")
    def file_unlink(file_id: int, request: Request):
        def act(lib, row):
            lib.set_file_album(row["path"], None)
            return {"unlinked": True, "note": "`bdnex import` matches it again whenever you like"}
        return file_change(request, file_id, act, "Unlink")

    @app.post("/api/files/{file_id}/trash", dependencies=guarded, summary="**Change:** move a file to the trash (it can be restored)")
    def file_trash(file_id: int, body: FileTrash, request: Request):
        from bdnex import trash

        def act(lib, row):
            source = settings.source_for(row["path"])
            if source is not None and source.mode == "copy":
                raise HTTPException(409, "this file is under a source that is only copied from: it is never changed")
            if not os.path.exists(row["path"]):
                raise HTTPException(409, "this file is not on the disk (any more)")
            try:
                entry = trash.move_to_trash(lib, settings, row["path"], body.reason[:200] or "moved to the trash from the web page", row=row)
            except OSError as err:
                raise HTTPException(500, f"could not move it: {err}") from err
            return {"trashed": True, "trash_id": entry}
        return file_change(request, file_id, act)

    from bdnex.api import edition_api

    edition_api.register(app, settings, guarded, library, can_change, jobs, file_change)

    @app.get("/api/files", dependencies=guarded, summary="Files matching a query")
    def files(q: str = Query("", description="`bdnex ls --files` terms"),
              limit: int = Query(100, ge=1, le=MAX_LIMIT), offset: int = Query(0, ge=0),
              lib: Library = Depends(library)):
        try:
            total, rows = lib.page(terms(q), files=True, limit=limit, offset=offset)
        except QueryError as err:
            raise HTTPException(400, f"bad query: {err}") from err
        return {"count": total, "offset": offset, "limit": limit, "items": rows}

    @app.get("/api/series", dependencies=guarded, summary="Series, what you own and what is missing")
    def series(name: str = Query("", description="words of the series name"), missing: bool = False,
               genre: str = Query("", max_length=100, description="a genre of the albums you have of it"),
               year: Optional[int] = Query(None, description="a year of the albums you have of it"),
               sort: str = Query("name", description="name, missing, owned, complete (share you have), year (latest) or rating (the average of its albums) or weighted (the same with few votes counting for less)"), desc: bool = False,
               without: str = Query("", description="`integrale`, `hs`, `other` (comma-separated): left out of the counts and of what is missing"),
               lib: Library = Depends(library)):
        try:
            return series_list.listing(lib, name.split(), missing, genre, year, sort, desc, [w for w in without.split(",") if w])
        except ValueError as err:
            raise HTTPException(400, str(err)) from err

    @app.post("/api/series/{series_id}/complete", dependencies=guarded,
              summary="**Change:** say a series is complete (nothing is missing from it, whatever the site lists), or not")
    def series_complete(series_id: int, body: SeriesComplete, request: Request):
        can_change(request)
        if jobs.busy():
            raise HTTPException(409, "a task is running: wait for it to finish, or cancel it")
        with Library.for_settings(settings) as lib, journal.record(lib, "Series complete" if body.complete else "Series not complete"):
            if not lib.set_series_complete(series_id, body.complete):
                raise HTTPException(404, f"no series {series_id}")
        request.state.detail = {"series_id": series_id, "complete": body.complete}
        return {"complete": body.complete}

    @app.get("/api/people", dependencies=guarded, summary="Authors: each credited name once, with the albums they have by role")
    def people(q: str = Query("", description="part of a name"), limit: int = Query(100, ge=1, le=MAX_LIMIT),
               offset: int = Query(0, ge=0), lib: Library = Depends(library)):
        return {**lib.people_summary(q, limit, offset), "offset": offset, "limit": limit}

    @app.get("/api/categories", dependencies=guarded, summary="The categories in use (Manga, Comics, BD...), each with its number of albums")
    def categories(lib: Library = Depends(library)):
        return {"categories": lib.category_counts()}

    @app.get("/api/series/{series_id}", dependencies=guarded, summary="One series: each volume, owned or missing")
    def series_detail(series_id: int, lib: Library = Depends(library)):
        row = lib.conn.execute("SELECT * FROM series WHERE id = ?", (series_id,)).fetchone()
        if row is None:
            raise HTTPException(404, f"no series {series_id}")
        import json as _json

        known = _json.loads(row["extra"]).get("albums")
        mine = {r["source_id"]: dict(r) for r in lib.conn.execute(
            "SELECT a.id, a.source_id, a.title, a.volume, a.alternate_number, a.cover_file, a.url, a.rating, json_extract(a.extra, '$.rating_votes') AS votes, "
            "(SELECT COUNT(*) FROM files f WHERE f.album_id = a.id) AS files FROM albums a WHERE a.series_id = ?", (series_id,))}
        wished = lib.wished_ids()
        mean = ratings.library_mean(lib.conn)
        volumes = []
        for entry in known if known is not None else []:
            have = mine.pop(str(entry["source_id"]), None)
            volumes.append({"volume": entry.get("volume"), "title": entry.get("title"), "url": entry.get("url"),
                            "special": sorted(series_list.special_kinds(entry.get("volume"), entry.get("title"))),
                            "album_id": have["id"] if have else None, "owned": bool(have and have["files"]),
                            "wanted": bool(have and have["id"] in wished), "has_cover": bool(have and have["cover_file"]),
                            "rating": ratings.rated(have["rating"]) if have else None, "votes": have["votes"] if have and isinstance(have["votes"], int) else None,
                            "weighted": ratings.weighted(have["rating"], have["votes"] if isinstance(have["votes"], int) else None, mean) if have else None})
        for have in mine.values():  # albums of the series the source's list does not show (or no list at all)
            volumes.append({"volume": have["volume"], "title": have["title"], "url": have["url"], "album_id": have["id"],
                            "special": sorted(series_list.special_kinds(have["volume"], have["alternate_number"])),
                            "owned": bool(have["files"]), "wanted": have["id"] in wished, "has_cover": bool(have["cover_file"]),
                            "rating": ratings.rated(have["rating"]), "votes": have["votes"] if isinstance(have["votes"], int) else None,
                            "weighted": ratings.weighted(have["rating"], have["votes"] if isinstance(have["votes"], int) else None, mean)})
        volumes.sort(key=lambda v: (v["volume"] is None, v["volume"] or 0, v["title"] or ""))
        return {"id": row["id"], "name": row["name"], "url": row["url"], "list_known": known is not None, "complete": bool(row["complete"]), "volumes": volumes}

    @app.post("/api/trash/delete", dependencies=guarded,
              summary="**Change:** delete for good the ticked entries of the trash (`ids`); a record that points outside the trash is only forgotten, a file that cannot be deleted keeps its record")
    def trash_delete(body: TrashDelete, request: Request):
        from bdnex import trash

        can_change(request)
        if jobs.busy():
            raise HTTPException(409, "a task is running: wait for it to finish, or cancel it")
        wanted, problems = set(body.ids), []
        with Library.for_settings(settings) as lib:
            count, freed = trash.empty(lib, [e for e in lib.trash_entries() if e["id"] in wanted], settings, problems)
        request.state.detail = {"deleted": count, "freed": freed}
        return {"deleted": count, "freed": freed, "problems": problems[:10]}

    @app.get("/api/trash", dependencies=guarded, summary="Files waiting in the trash")
    def trash(lib: Library = Depends(library)):
        rows = lib.trash_entries()
        for row in rows:  # a record made while another collection folder was set (or whose file was deleted by hand) points at nothing here
            row["in_trash"] = Path(row["trash_path"]).exists()
        return {"count": len(rows), "items": rows, "folder": str(settings.trash_path)}

    # ------------------------------------------------------------------ more to look at
    def to_check_count(lib):
        """Folders to check by hand (``None`` until they are worked out: that is done in the background, the first time)."""
        from bdnex.api import browse_api
        from bdnex.library import folders

        checks, _ = browse_api.CHECKS.get(settings, refresh=False)  # the last answer will do here: the Library tree asks for a fresh one
        if not browse_api.CHECKS.known:
            return None
        fine = folders.fine_folders(lib)
        return sum(1 for folder in checks if folder not in fine)

    @app.get("/api/backups", dependencies=guarded, summary="The copies of the library kept in `backups/` (newest first), and what `backup.*` says")
    def backups():
        from bdnex.library import backup as _backup

        folder = _backup.folder_of(settings)
        state = _backup.read_state(folder)
        kept = []
        for path in _backup.copies(folder):
            try:
                info = path.stat()
            except OSError:
                continue  # (pruned while we looked)
            kept.append({"name": path.name, "size": info.st_size, "at": info.st_mtime})
        return {"folder": str(folder), "enabled": settings.backup.enabled, "every_hours": settings.backup.every_hours,
                "keep_days": settings.backup.keep_days, "error": state.get("error"), "copies": kept}

    @app.get("/api/overview", dependencies=guarded, summary="Counts and the state of the library, for the front page")
    def overview(lib: Library = Depends(library)):
        from bdnex.api import browse_api

        def counted() -> dict[str, Any]:  # what only a change of the library changes: it reads every file, so it is kept until then
            count = lambda sql: lib.conn.execute(sql).fetchone()[0]  # noqa: E731
            return {
                **lib.stats(),
                "to_check": to_check_count(lib),
                "formats": {r[0]: r[1] for r in lib.conn.execute("SELECT format, COUNT(*) FROM files GROUP BY format ORDER BY 2 DESC")},
                "decades": {str(r[0]) + "s": r[1] for r in lib.conn.execute(
                    f"SELECT (year / 10) * 10 AS decade, COUNT(*) FROM albums WHERE year IS NOT NULL AND id NOT IN ({lib.WISHED}) GROUP BY decade ORDER BY decade")},
                "review": count(f"SELECT COUNT(*) FROM files f WHERE f.review IS NOT NULL AND NOT {browse.CONFIRMED_SQL}"),
                "partial": count(f"SELECT COUNT(*) FROM albums WHERE COALESCE(json_extract(extra, '$.partial'), 0) = 1 AND id NOT IN ({lib.WISHED})"),
                "with_cover": count(f"SELECT COUNT(*) FROM albums WHERE cover_file IS NOT NULL AND id NOT IN ({lib.WISHED})"),
                **journal.status(lib),
            }

        kept = browse_api.ANSWERS.get(settings, ("overview", browse_api.CHECKS.version, browse_api.CHECKS.known), counted)
        return {
            **kept,
            "collection": settings.collection_path,
            "album_list": int(lib.get_meta("sitemap_albums") or 0),  # albums in the downloaded list (`init`): 0 = not downloaded yet; read every time, a download does not change the library
            "sources": [{"name": src.alias, "path": src.folder, "mode": src.mode} for src in settings.import_.sources],
            "allow_changes": allow_changes, "busy": jobs.busy(None), "queued": jobs.queued(None), "running": [{"id": j.id, "label": j.label, "started": j.started, "last": next((ln.strip() for ln in reversed(j.lines) if ln.strip()), ""), "progress": progress_of(j), "asking": bool(j.question)} for j in jobs.jobs.values() if j.status == "running"][:3], "waiting": jobs.waiting(), "login_required": bool(password), "build": build,
            "watch": {"enabled": settings.watch.enabled, "every": settings.watch.interval, "last": watcher.last_job,
                      "sources": len(settings.import_.sources)},
        }

    @app.get("/api/update", dependencies=guarded, summary="A newer release than this bdnex, if GitHub knows one, and the last releases with their notes (api.check_updates)")
    def update_available():
        from bdnex.api import updates

        if not settings.api.check_updates:
            return {"enabled": False, "newer": None, "current": build["version"], "releases": []}
        return {"enabled": True, "newer": updates.newer(build["version"]), "current": build["version"], "releases": updates.releases(build["version"])}

    @app.get("/api/undo", dependencies=guarded, summary="The step Undo would take back and the one Redo would do again (the library's own edits)")
    def undo_status(lib: Library = Depends(library)):
        return journal.status(lib)

    def turn(request: Request, back: bool):
        can_change(request)
        if jobs.busy() or jobs.queued():
            raise HTTPException(409, "a task is running: wait for it to finish, or cancel it")
        with Library.for_settings(settings) as lib:
            try:
                done = journal.undo(lib) if back else journal.redo(lib)
            except LookupError as err:
                raise HTTPException(404, str(err)) from err
            except journal.Conflict as err:
                raise HTTPException(409, str(err)) from err
            request.state.detail = {"step": done["label"], "rows": done["rows"], "undone" if back else "redone": True}
            return {**done, **journal.status(lib)}

    @app.post("/api/undo", dependencies=guarded,
              summary="**Change:** take back the last edit of the library (never a comic file: `bdnex undo` takes back a write or a move). 409 when something else changed its rows since")
    def undo(request: Request):
        return turn(request, True)

    @app.post("/api/redo", dependencies=guarded, summary="**Change:** do again the edit that was taken back")
    def redo(request: Request):
        return turn(request, False)

    @app.get("/api/settings", dependencies=guarded, summary="Every option with its kind, default and help (no secrets)")
    def settings_list():
        path = user_config_path()
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        return {"path": str(path), "allow_changes": allow_changes, "sections": settings_api.describe(settings, text)}

    @app.post("/api/settings", dependencies=guarded,
              summary="**Change (unless a preview):** set options in your configuration file, checked as a whole before it is written")
    def settings_change(body: SettingsChange, request: Request):
        if not body.preview:
            can_change(request)
            if jobs.busy():
                raise HTTPException(409, "a task is running: wait for it to finish, or cancel it")
        path = user_config_path()
        if not path.exists():
            raise HTTPException(409, f"there is no configuration file yet ({path}): run `bdnex config --update`")
        try:
            return settings_api.change(settings, path, body.changes, apply=not body.preview)
        except ValueError as err:
            raise HTTPException(400, str(err)) from err

    @app.get("/api/config", dependencies=guarded, summary="The settings that matter to the page (no secrets)")
    def config():
        return {"collection_path": settings.collection_path, "library": str(settings.library_path),
                "cover_dir": str(settings.cover_path), "paths": {"series": settings.paths.series, "oneshot": settings.paths.oneshot,
                                                                 "rules": [r.model_dump() for r in settings.paths.rules]},
                "sources": [src.model_dump() for src in settings.import_.sources],
                "write": settings.write.model_dump(), "api": {"host": settings.api.host, "port": settings.api.port,
                                                              "token_required": bool(token), "login_required": bool(password),
                                                              "allow_changes": allow_changes}}

    @app.get("/api/files/{file_id}/cover", dependencies=guarded, summary="The first page of a file, as a small picture")
    def file_cover(file_id: int, width: int = Query(320, ge=60, le=800), lib: Library = Depends(library)):
        from bdnex.importer import covers
        from bdnex.ui import thumbnail

        from bdnex.library import filecovers

        row = lib.file_by_id(file_id)
        if row is None:
            raise HTTPException(404, f"no file {file_id}")

        @functools.lru_cache(maxsize=1)  # (one read of the archive per request, whatever path is taken below)
        def first_page():
            return covers.front_cover(row["path"], row["format"]) if Path(row["path"]).exists() else None
        if width <= filecovers.WIDTH:  # the usual sizes: the kept small picture (made once, from the file, when it is not there)
            kept = filecovers.get(settings, row, first_page)
            if kept:
                return Response(filecovers.scaled(kept, width), media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})
        image = first_page()
        small = thumbnail.small_png(image, width=width) if image else None
        if not small:
            raise HTTPException(404, "no first page could be read from this file")
        return Response(small[0], media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})

    @app.get("/api/files/{file_id}/page/{number}", dependencies=guarded,
             summary="One page of a file (1 is the first), as a picture at most `width` pixels wide: to read the credits of a doubtful match")
    def file_page(file_id: int, number: int, width: int = Query(900, ge=100, le=1600), lib: Library = Depends(library)):
        from bdnex.importer import covers
        from bdnex.ui import thumbnail

        row = lib.file_by_id(file_id)
        if row is None:
            raise HTTPException(404, f"no file {file_id}")
        if number < 1:
            raise HTTPException(400, "pages are numbered from 1")
        image, count = covers.page_image(row["path"], row["format"], number - 1) if Path(row["path"]).exists() else (None, 0)
        if number > count:  # (the reader clamps to the last page; a viewer asking past it is a mistake)
            raise HTTPException(404, f"this file has {count} page(s)")
        small = thumbnail.small_png(image, width=width) if image else None
        del image
        trim_heap()  # (the full-size page is freed: hand its memory back)
        if not small:
            raise HTTPException(404, "this page could not be read from the file")
        return Response(small[0], media_type="image/png", headers={"Cache-Control": "private, max-age=3600", "X-Page-Count": str(count)})

    from bdnex.api import komga_api

    komga_api.register(app, settings, guarded, library)

    from bdnex.api import paths_api

    paths_api.register(app, settings, guarded, library, can_change, jobs, allow_changes)

    from bdnex.api import people_api

    people_api.register(app, settings, guarded, can_change, jobs, library)

    from bdnex.api import link_api

    link_api.register(app, settings, guarded, library, can_change, jobs, allow_changes)

    from bdnex.api import imports_api

    imports_api.register(app, settings, guarded, can_change, jobs, watcher)

    from bdnex.api import wish_api

    wish_api.register(app, settings, guarded, can_change, jobs, allow_changes, link_api.source_of)

    from bdnex.api import bdgest_api

    bdgest_api.register(app, settings, guarded, can_change, link_api.source_of)

    @app.get("/api/review", dependencies=guarded, summary="Matches that wait for a look (a different cover, or what the album page says)")
    def review(lib: Library = Depends(library)):
        items = []
        confirmed = browse.checked_ids(lib)  # (a flag an older version left on a file you confirmed is not a match waiting for you)
        for row in lib.query(["review:true"], files=True):
            if row["file_id"] in confirmed:
                continue
            album = lib.get_album(row["id"]) if row["id"] is not None else None
            kept = album.get("cover_file") if album else None
            if album:
                album["series"] = row["series"]
            shown = details_of(row, album, bool(kept and (settings.cover_path / kept).exists()))
            items.append({"file_id": row["file_id"], "path": row["path"], "format": row["format"], "reason": row["review"],
                          "cover_score": row.get("cover_score"), "file": shown["file"],
                          "album": {"id": row["id"], "title": row["title"], "series": row["series"], "volume": row["volume"],
                                    "has_cover": bool(kept and (settings.cover_path / kept).exists()), **(shown["album"] or {})}})
        return {"count": len(items), "items": items}

    @app.get("/api/review/batch", dependencies=guarded,
             summary="The next files to check, as `bdnex review --batch` shows them (doubtful, and with `unmatched` / `all` more)")
    def review_batch_view(q: str = "", size: int = Query(50, ge=1, le=MAX_LIMIT), unmatched: bool = False,
                          all: bool = False, again: bool = False, lib: Library = Depends(library)):
        from bdnex.library import review_batch

        try:
            rows = review_batch.next_batch(lib, settings, size, terms(q), unmatched=unmatched, everything=all, again=again)
        except QueryError as err:
            raise HTTPException(400, f"bad query: {err}") from err
        items = [{"file_id": r.file_id, "path": r.path, "folder": r.folder, "kind": r.kind, "album": r.album,
                  "album_id": r.album_id, "album_url": r.album_url, "score": r.score, "cover": r.cover, "why": r.why,
                  "facts": r.facts, "previous": r.previous} for r in rows]
        return {"count": len(items), "total": rows.total, "items": items}

    @app.post("/api/review/{file_id}/decide", dependencies=changing,
              summary="**Change:** decide a file of a batch (`keep`, `unlink` or `leave`), flagged or not; it is marked checked")
    def decide_review(file_id: int, answer: ReviewAnswer, request: Request):
        from bdnex.library import review_batch

        if answer.action not in ("keep", "unlink", "leave"):
            raise HTTPException(400, "`action` is `keep`, `unlink` or `leave`")
        with Library.for_settings(settings) as lib:
            file = lib.file_by_id(file_id)
            if file is None:
                raise HTTPException(404, f"no file {file_id}")
            row = review_batch.Row(file["path"], "", None, None, None, None, file.get("cover_score"), "ok", [], file_id)
            review_batch.decide(lib, row, answer.action)
            request.state.detail = {"file": file["path"], "answer": answer.action}
            return {"ok": True, "status": row.status}

    @app.post("/api/review/{file_id}", dependencies=changing,
              summary="Answer a review: `keep`, `unlink`, `rematch` (a task that asks which album) or `album` (use that album)")
    def answer_review(file_id: int, answer: ReviewAnswer, request: Request):
        if answer.action not in ("keep", "unlink", "rematch", "album"):
            raise HTTPException(400, "`action` is `keep`, `unlink`, `rematch` or `album`")
        with Library.for_settings(settings) as lib:
            row = lib.file_by_id(file_id)
            if row is None or not row.get("review"):
                raise HTTPException(404, f"file {file_id} is not waiting for a review")
            if answer.action in ("keep", "unlink"):
                from bdnex.ui.review_cmd import settle

                settle(lib, row, answer.action)  # the same answers, the same effects as `bdnex review`
                request.state.detail = {"file": row["path"], "answer": answer.action}
                return {"ok": True}
        # rematch / album: the matching is a task (it reads a page, and may ask), started like any other
        options = {"preview": False, "paths": [row["path"]], "interactive": answer.interactive, "album": answer.album}
        try:
            job = jobs.start("rematch" if answer.action == "rematch" else "apply-album", options, allow_changes=allow_changes)
        except JobError as err:
            raise HTTPException(400, str(err)) from err
        except Busy as err:
            raise HTTPException(409, str(err)) from err
        request.state.detail = {"file": row["path"], "answer": answer.action, "album": answer.album, "job": job.id}
        return {"ok": True, "job": job.public()}

    @app.get("/api/duplicates", dependencies=guarded, summary="The same book in several files")
    def duplicates_view(lib: Library = Depends(library)):
        from bdnex.library.health import duplicates

        groups = duplicates(lib)
        return {"count": len(groups), "items": [
            {"why": g["why"], "files": [{"file_id": f["id"], "path": f["path"], "format": f["format"], "size": f["size"],
                                         "pages": f["page_count"], "spare": bool(f["spare"])} for f in g["files"]]}
            for g in groups]}

    @app.get("/api/check", dependencies=guarded, summary="Is the library consistent with itself and with the disk?")
    def check_view(matches: bool = Query(False, description="also weigh every match against its album page (`bdnex check --matches`)"),
                   lib: Library = Depends(library)):
        from bdnex.library.health import check

        found = check(lib, settings, matches=matches)
        def shown(f):
            entry = {"key": f.key, "problem": f.problem, "items": f.items, "advice": f.advice, "fixable": f.fixable}
            if f.key == "matches":  # its lines come in threes (path, album, why): give them as records too
                entry["matches"] = [{"path": f.items[i], "album": f.items[i + 1].strip(), "reason": f.items[i + 2].strip()}
                                    for i in range(0, len(f.items) - 2, 3)]
            return entry
        return {"count": len(found), "items": [shown(f) for f in found]}

    @app.get("/api/candidates", dependencies=guarded,
             summary="The albums each file could be, with where each score comes from (`bdnex candidates`)")
    def candidates(q: str = Query("", description="`bdnex ls --files` terms (files without album are included)"),
                   low: bool = Query(False, description="only the files whose match is in doubt"),
                   per_file: int = Query(5, ge=1, le=10, description="candidates per file"),
                   limit: int = Query(10, ge=1, le=50, description="files in this window"), offset: int = Query(0, ge=0),
                   cover: bool = Query(False, description="also compare covers (a request for each candidate whose cover is "
                                                          "not saved: keep `limit` small)"),
                   lib: Library = Depends(library)):
        from bdnex.importer import candidates, covers

        if cover and limit * per_file > 25:  # a GET that sends requests to the site: a few at a time
            raise HTTPException(400, "with `cover`, `limit` x `per_file` is at most 25 (each candidate whose cover is not "
                                     "saved is a request to the site)")
        try:
            items = candidates.build_report(settings, lib, terms(q), low=low, limit=per_file,
                                                cover=cover and covers.opencv_installed(), first=offset, files=limit)
        except candidates.NotReady as err:
            raise HTTPException(409, str(err)) from err
        except QueryError as err:
            raise HTTPException(400, f"bad query: {err}") from err
        return {"offset": offset, "limit": limit, "cover_compared": cover and covers.opencv_installed(), "items": items}

    @app.post("/api/marks", dependencies=guarded,
              summary="**Change (unless a preview):** put or remove your own marks on the files (or albums) a query finds, as `bdnex mark`")
    def marks(body: MarksChange, request: Request):
        from bdnex.ui import mark_cmd

        if not body.q.strip():
            raise HTTPException(400, "give a query: this changes every file it finds")
        if not body.set and not body.remove:
            raise HTTPException(400, "nothing to do: give `set` and/or `remove`")
        if not body.preview:
            can_change(request)
            if jobs.busy():
                raise HTTPException(409, "a task is running: wait for it to finish, or cancel it")
        puts = [(name.strip().lower(), str(value)) for name, value in body.set.items()]
        removes = [name.strip().lower() for name in body.remove]
        kind = "album" if body.albums else "file"
        with Library.for_settings(settings, readonly=body.preview) as lib:
            try:
                rows = lib.query(terms(body.q), files=not body.albums)
                ids = [r["id"] if body.albums else r["file_id"] for r in rows if (r["id"] if body.albums else r["file_id"])]
                if not body.preview:
                    mark_cmd.apply_marks(lib, kind, ids, puts, removes)
            except (QueryError, ValueError) as err:
                raise HTTPException(400, str(err)) from err
        request.state.detail = {"q": body.q, "kind": kind, "set": dict(puts), "remove": removes, "matched": len(ids)}
        return {"matched": len(ids), "changed": 0 if body.preview else len(ids), "kind": kind}

    from bdnex.api import browse_api

    browse_api.register(app, settings, guarded, library, MAX_LIMIT, can_change, jobs)
    from bdnex.api import dupes_api

    dupes_api.register(app, settings, guarded, library, can_change, jobs)

    # ------------------------------------------------------------------------- jobs
    @app.get("/api/jobs/available", dependencies=guarded, summary="The jobs that can be started")
    def available():
        return {"items": [{"command": name, "label": spec.label, "writes": spec.writes, "fields": list(spec.fields),
                           "preview": spec.preview, "asks": spec.asks} for name, spec in SPECS.items() if spec.listed],
                "allow_changes": allow_changes}

    @app.get("/api/jobs", dependencies=guarded, summary="The runs of tasks, newest first, a page at a time (`before`: the number the next page starts under)")
    def job_list(before: Optional[int] = Query(None, ge=1), limit: int = Query(50, ge=1, le=MAX_LIMIT)):
        runs, more = jobs.page(before, limit)
        return {"items": [{**job.public(after=10 ** 9), "lines": []} for job in runs], "more": more}

    @app.get("/api/jobs/{job_id}", dependencies=guarded, summary="One job, with its output from line `after`")
    def job_get(job_id: int, after: int = Query(0, ge=0)):
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(404, f"no job {job_id}")
        return job.public(after=after)

    @app.post("/api/jobs", dependencies=guarded, summary="Start a job (a preview changes nothing)")
    def job_start(request: Request, body: JobRequest):
        if not body.preview:  # the real run is a change: all the safeguards apply
            can_change(request)
        try:
            options = {"preview": body.preview, "query": body.query, "paths": body.paths, "copy": body.copy_files, "as_is": body.as_is,
                       "batch": body.batch,
                       "interactive": body.interactive, "steps": body.steps, "auto": body.auto, "files": body.files, "force": body.force,
                       "formats": body.formats, "older_than": body.older_than, "id": body.id, "place": body.place, "old": body.old, "new": body.new,
                       "album": body.album, "only": body.only, "fields": body.fields, "with_review": body.with_review,
                       "delete_originals": body.delete_originals, "all": body.all, "check_formats": body.check_formats, "not_read_for": body.not_read_for,
                       "backup": body.backup, "person": body.person, "refresh": body.refresh, "again": body.again, "series": body.series}
            job = jobs.start(body.command, options, allow_changes=allow_changes, queue=body.queue)
            request.state.detail = {"command": body.command, "arguments": job.argv, "preview": body.preview}
        except JobError as err:
            raise HTTPException(400, str(err)) from err
        except PermissionError as err:
            raise HTTPException(403, str(err)) from err
        except Busy as err:
            raise HTTPException(409, str(err)) from err
        return job.public()

    @app.get("/api/jobs/{job_id}/events", dependencies=guarded,
             summary="A task's output as server-sent events (`text/event-stream`): one `line` event per output line, then `end`")
    async def job_events(job_id: int, after: int = Query(0, ge=0)):
        import asyncio
        import json

        from fastapi.responses import StreamingResponse

        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(404, f"no job {job_id}")

        async def stream():
            position = after
            while True:
                state = job.public(position)
                for line in state["lines"]:
                    yield f"event: line\ndata: {json.dumps(line)}\n\n"
                position = state["next"]
                if state["question"]:
                    yield f"event: question\ndata: {json.dumps(state['question'])}\n\n"
                if state["status"] != "running":
                    yield f"event: end\ndata: {json.dumps({'status': state['status'], 'exit_code': state['exit_code'], 'next': position})}\n\n"
                    return
                await asyncio.sleep(0.5)

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    @app.get("/api/jobs/{job_id}/image", dependencies=guarded, summary="The picture shown with the question a task is waiting on")
    def job_image(job_id: int):
        job = jobs.get(job_id)
        image = job.question_image if job else None
        if not image:
            raise HTTPException(404, "no picture with this question")
        return Response(image, media_type="image/png", headers={"Cache-Control": "no-store"})

    @app.post("/api/jobs/{job_id}/answer", dependencies=changing, summary="**Change:** answer the question a job is waiting on")
    def job_answer(job_id: int, body: QuestionAnswer):
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(404, f"no job {job_id}")
        try:
            taken = jobs.answer(job_id, body.question, {"choice": body.choice, "choices": body.choices, "text": body.text})
        except JobError as err:
            raise HTTPException(400, str(err)) from err
        if not taken:
            raise HTTPException(409, "this question is not being asked (any more)")
        return {"answered": True}

    @app.post("/api/jobs/{job_id}/cancel", dependencies=changing, summary="Ask a running job to stop, or take a queued one out of the queue")
    def job_cancel(job_id: int):
        if not jobs.cancel(job_id):
            raise HTTPException(404, f"job {job_id} is not running")
        return {"ok": True}

    return app
