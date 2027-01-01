"""The FastAPI application.

Reading: the database is opened read-only for every request. Changing (jobs, review answers) is off unless
``api.allow_changes`` is true, and then needs the login whenever one is set (the token as a bearer header, or the
user name and password as HTTP Basic, which a browser asks for and then remembers), a header a web page of another site
cannot send, and a request from the page's own address. The guards are in :mod:`bdnex.api.context`.

The routes are by topic, one module each, all of the same shape: ``router(ctx) -> APIRouter``.
"""

from __future__ import annotations

import inspect
import logging
import sqlite3
import time
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles

from bdnex.api import ai_api, albums_api, bdgest_api, browse_api, dupes_api, edition_api, files_api, imports_api, jobs_api, keys_api, komga_api, link_api, suggest_api, opds_api, paths_api, people_api, review_api, series_api, session_api, settings_api, status_api, wish_api
from bdnex.api.backup_keeper import BackupKeeper
from bdnex.api.context import MAX_BODY, STATIC, Context, bare_name
from bdnex.api.history import History
from bdnex.api.jobs import JobManager
from bdnex.api.plan_keeper import PlanKeeper
from bdnex.api.repairs import queue_repairs
from bdnex.api.watch import Watcher, ai_after_import
from bdnex.config import Settings
from bdnex.formatting import mebibytes, process_bytes, process_memory

GROWTH_LOGGED = 20 << 20  # bytes: a request after which the server holds this much more than at the last one is logged even if it is a picture
SLOW_REQUEST = 3.0  # seconds: a request slower than this is logged as a warning
ROUTES = (session_api, status_api, settings_api, keys_api, ai_api, albums_api, files_api, edition_api, series_api, people_api, komga_api, paths_api, link_api, imports_api, wish_api, bdgest_api, review_api, browse_api, dupes_api, opds_api, jobs_api, suggest_api)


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
    jobs.after["watch"] = lambda job: ai_after_import(settings, jobs, job)
    app = FastAPI(
        title="bdnex", version=__version__, docs_url=None, redoc_url=None, openapi_url=None,  # served below, behind the login
        description="Read-only view of your bdnex library. The `q` parameter takes the same terms as "
                    "`bdnex ls` (`series:nains year:2010..2015 ^genre:humour`).")
    app.router.on_startup.append(lambda: komga_api.warm(settings))  # the list of Komga's books is read before the first click (not for a test client)
    app.router.on_startup.append(lambda: link_api.warm(settings))  # the album list is built in the background: the first "Match with an album…" is as quick as the next (not for a test client)
    app.router.on_startup.append(lambda: suggest_api.warm(settings))  # the names of the search box's drop-down are read in the background (not for a test client)
    if allow_changes:
        app.router.on_startup.append(lambda: queue_repairs(settings, jobs))  # before the watch: an import waits for it (not for a test client)
    app.router.on_startup.append(watcher.start)  # looks at the import sources when `watch.enabled` (not for a test client)
    app.router.on_shutdown.append(watcher.stop)
    keeper = BackupKeeper(settings)
    app.router.on_startup.append(keeper.start)  # copies of the library file now and then (`backup.*`; not for a test client)
    app.router.on_shutdown.append(keeper.stop)
    planner = PlanKeeper(settings, jobs)
    app.router.on_startup.append(planner.start)  # the virtual library is ready before it is opened (not for a test client)
    app.router.on_shutdown.append(planner.stop)

    ctx = Context(settings=settings, jobs=jobs, watcher=watcher, history=history, token=token, password=password, username=username,
                  allow_changes=allow_changes, version=__version__, build=build)
    app.mount("/static", StaticFiles(directory=STATIC), name="static")  # the page's own files: nothing of the library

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
        if not ctx.host_ok(request):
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
            history.record(f"{request.state.who}@{ctx.client(request)}", request.method, request.url.path, response.status_code, getattr(request.state, "detail", None))
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if not request.url.path.startswith(("/docs", "/redoc", "/openapi.json")):  # the API docs page uses a CDN
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
                "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        return response

    for module in ROUTES:
        app.include_router(module.router(ctx))
    # Compress what the page asks for (the folder tree of a big library is 1.7 MB of JSON, 10 times smaller compressed): on a busy network or a NAS behind a
    # proxy a big answer is slow, and one that is cut half way fails with "Content-Length exceeds the body". Pictures (jpeg, png...) and the event stream of a
    # task are left as they are (the middleware's own default). Added last, so it is the outermost layer.
    # The comic files themselves (a download, an OPDS reader) are already compressed and a reader wants their size: never touched.
    options: dict = {"minimum_size": 1000, "compresslevel": 5}
    if "exclude_content_types" in inspect.signature(GZipMiddleware.__init__).parameters:  # (an older Starlette has no list: it leaves pictures and the event stream alone by itself)
        from starlette.middleware.gzip import DEFAULT_EXCLUDED_CONTENT_TYPES

        options["exclude_content_types"] = (*DEFAULT_EXCLUDED_CONTENT_TYPES, "application/octet-stream", "application/pdf", "application/vnd.comicbook+zip", "application/vnd.comicbook-rar")
    app.add_middleware(GZipMiddleware, **options)
    return app
