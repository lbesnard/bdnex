"""The page itself, the login and the API's own documentation."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel

from bdnex.api import auth
from bdnex.api.context import Context, STATIC


class Login(BaseModel):
    username: str
    password: str
    remember: bool = True  # the login form's "remember me"; a script that does not say keeps the long session


def router(ctx: Context) -> APIRouter:
    router = APIRouter()
    password, username, guarded, allowed, client, secure, throttle, sessions = ctx.password, ctx.username, ctx.guarded, ctx.allowed, ctx.client, ctx.secure, ctx.throttle, ctx.sessions

    @router.get("/healthz", include_in_schema=False)
    def healthz():  # for a container's health check: no login, nothing of the library
        return {"status": "ok"}

    @router.get("/openapi.json", include_in_schema=False, dependencies=guarded)
    def openapi_json(request: Request):  # the whole schema, every writing route included: behind the login like the rest
        return request.app.openapi()

    @router.get("/docs", response_class=HTMLResponse, include_in_schema=False, dependencies=guarded)
    def swagger_page():
        from fastapi.openapi.docs import get_swagger_ui_html

        return get_swagger_ui_html(openapi_url="/openapi.json", title="bdnex API")

    @router.get("/redoc", response_class=HTMLResponse, include_in_schema=False, dependencies=guarded)
    def redoc_page():
        from fastapi.openapi.docs import get_redoc_html

        return get_redoc_html(openapi_url="/openapi.json", title="bdnex API")

    def versioned_page() -> str:
        """index.html with a version on its script and style addresses: a browser keeping an old `app.css` beside a newer
        page (or the reverse) draws it broken, so a changed file is a new address."""
        page = (STATIC / "index.html").read_text(encoding="utf-8")
        for name in ("app.css", "app.js", "library.js", "dupes.js", "editions.js", "paths.js", "wishlist.js", "keys.js", "imports.js", "theme.js"):
            stamp = f"{(STATIC / name).stat().st_mtime_ns:x}"
            page = page.replace(f'/static/{name}"', f'/static/{name}?v={stamp}"')
        return page

    @router.get("/", response_class=HTMLResponse, include_in_schema=False)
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

    @router.post("/api/login", include_in_schema=False)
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

    @router.post("/api/logout", include_in_schema=False)
    def logout(request: Request, response: Response):
        if request.headers.get("x-requested-with") != "bdnex":
            raise HTTPException(403, "missing the `X-Requested-With: bdnex` header")
        sessions.end(request.cookies.get(auth.COOKIE))
        response.delete_cookie(auth.COOKIE, path="/")
        return {"ok": True}

    return router
