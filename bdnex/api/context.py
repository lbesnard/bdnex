"""What the route modules share: the settings and the task queue, who is asking, and what they are allowed to do."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from fastapi import Depends, HTTPException, Request

from bdnex.api import auth
from bdnex.api.history import History
from bdnex.api.jobs import JobManager
from bdnex.api.watch import Watcher
from bdnex.config import Settings
from bdnex.library import Library, journal
from bdnex.library.query import split_terms

STATIC = Path(__file__).resolve().parent / "static"
MAX_LIMIT = 1000
MAX_BODY = 1_000_000  # bytes of a request body: the page sends a few lines of JSON
LOOPBACK_NAMES = {"localhost", "127.0.0.1", "::1"}  # what `Host` says when the server is reached on this machine


def bare_name(text: str) -> str:
    """The host name in a `Host` header or in `api.allowed_hosts`: lower case, without a scheme, a path or a port. A pasted address
    (`https://bdnex.example.org/`) is a mistake people make, and it should work rather than lock them out."""
    name = text.strip().lower().split("://", 1)[-1].split("/", 1)[0]
    if name.startswith("["):
        return name[1:name.index("]")] if "]" in name else name
    return name.rsplit(":", 1)[0] if name.count(":") == 1 else name


def terms(q: str) -> list[str]:
    """The words of a query given in a request."""
    try:
        return split_terms(q)
    except ValueError as err:
        raise HTTPException(400, f"bad query: {err}") from err


@dataclass
class Context:
    """One per application. ``guarded`` / ``changing``: the dependencies of a route that needs the login, or the right to change."""

    settings: Settings
    jobs: JobManager
    watcher: Watcher
    history: History
    token: Optional[str]
    password: Optional[str]
    username: str
    allow_changes: bool
    version: str
    build: dict[str, Any]
    guarded: list = field(init=False)
    changing: list = field(init=False)
    waiting: dict[str, int] = field(init=False, default_factory=dict)  # "what:key" -> the queued job that will do it (see run_or_queue)

    def __post_init__(self) -> None:
        sessions_file = Path(str(self.settings.library_path) + ".sessions.json") if self.password else None  # beside the library (a volume in Docker): a restart keeps the logins
        self.keys = auth.Keys(Path(str(self.settings.library_path) + ".api-keys.json"))
        self.throttle = auth.Throttle()
        self.sessions = auth.Sessions(self.settings.api.session_hours, path=sessions_file)
        loopback_server = self.settings.api.host in ("127.0.0.1", "localhost", "::1")
        self.host_names = {bare_name(name) for name in self.settings.api.allowed_hosts} | (LOOPBACK_NAMES if loopback_server else set())
        self.guarded = [Depends(self.allowed)]
        self.changing = [Depends(self.can_change)]

    def client(self, request: Request) -> str:
        """Who is asking, for the limit on wrong guesses. Behind a proxy that is the LAST address it forwarded (`api.behind_proxy`): a
        proxy appends the address it saw, so the first entries are whatever the client chose to send (a guess counted against a new
        address each time would never lock anybody); else every visitor would look like the proxy and one bad guesser would lock everybody out."""
        if self.settings.api.behind_proxy:
            forwarded = request.headers.get("x-forwarded-for", "").split(",")[-1].strip()
            if forwarded:
                return forwarded
        return request.client.host if request.client else "?"

    def host_ok(self, request: Request) -> bool:
        """DNS rebinding: a page of another site whose name points at this machine sends `Host: its-name` and passes every same-origin
        check. A server listening only on this machine answers to its own names (and `api.allowed_hosts`); one reachable from elsewhere
        answers to any name unless `api.allowed_hosts` lists them."""
        if not self.host_names:
            return True
        return bare_name(request.headers.get("host", "")) in self.host_names

    def secure(self, request: Request) -> bool:
        scheme = request.headers.get("x-forwarded-proto", "") if self.settings.api.behind_proxy else ""
        return (scheme or request.url.scheme) == "https"

    def refuse(self, request: Request, tried: bool) -> HTTPException:
        """401 for a request without a valid login. The page's own requests get no Basic challenge (the browser's login
        box would come up over the page's login form); other clients (curl) do."""
        headers = {"X-Bdnex-Login": "password" if self.password else "token"}
        if not request.headers.get("x-bdnex-page"):
            basic = self.password or (self.keys and request.url.path.startswith("/opds"))  # (a reading app sends its API key as a password, once it is asked for one)
            headers["WWW-Authenticate"] = 'Basic realm="bdnex", charset="UTF-8"' if basic else "Bearer"
        return HTTPException(401, "a login is required" if self.password else "a valid `Authorization: Bearer <token>` header is required",
                             headers=headers)

    def allowed(self, request: Request) -> None:
        """Lets the request in, or raises. Notes on the request what it may do (`state.rights`) and, for the history, who it is (`state.who`)."""
        request.state.rights, request.state.who = frozenset(auth.RIGHTS), self.username if self.password else "token" if self.token else "local"
        if not self.token and not self.password:
            return
        who = self.client(request)
        wait = self.throttle.wait(who)
        if wait:
            raise HTTPException(429, f"too many wrong guesses: try again in {wait} s", headers={"Retry-After": str(wait)})
        scheme, _, value = request.headers.get("authorization", "").partition(" ")
        scheme = scheme.lower()
        if self.token and scheme == "bearer" and auth.same(value, self.token):
            return
        name, secret = auth.basic_credentials(value) if scheme == "basic" else ("", value)
        if self.password and scheme == "basic" and auth.login_ok(name, secret, self.username, self.password):
            return
        key = self.keys.find(secret)  # before the cookie: what a key may not do, it may not do from a browser that is logged in either
        if key is not None:
            request.state.rights, request.state.who = frozenset(key["rights"]), f"key {key['name']}"
            if not auth.may_read(request.state.rights, request.scope["route"].path):
                self.needs(request, f"{auth.area_of(request.scope['route'].path)}:read")
            return
        if self.password and self.sessions.valid(request.cookies.get(auth.COOKIE)):
            return
        # a login was offered and is wrong. A revoked or ended key is not a guess (nobody guesses one): the script that still sends it must not lock out
        # the people who share its address
        if scheme in ("basic", "bearer") and not auth.KEY_SHAPE.fullmatch(secret):
            self.throttle.failed(who)
        raise self.refuse(request, bool(scheme))

    def may(self, request: Request, right: str) -> bool:
        """For what the page shows: would :meth:`can_change` let who asks do it?"""
        return self.allow_changes and right in request.state.rights

    def needs(self, request: Request, right: str) -> None:
        """403 for an API key that has not this right."""
        if right not in request.state.rights:
            raise HTTPException(403, f"this API key may not do this: it needs `{right}`, or a login")

    def can_change(self, request: Request, forever: bool = False) -> None:
        """A change needs: changes enabled, the login or a key that may write in the area of this route (if any login is set), our own header, and no foreign
        origin. ``forever``: it cannot be taken back (from the trash or by Undo), so a key needs that right as well."""
        self.allowed(request)
        self.needs(request, f"{auth.area_of(request.scope['route'].path)}:write")
        if forever:
            self.needs(request, "delete:write")
        request.state.change = True  # `protect` records it in the history once it went through
        if not self.allow_changes:
            raise HTTPException(403, "changes are disabled: set `api.allow_changes: true` in the configuration "
                                     "(or start the server with --allow-changes)")
        if request.headers.get("x-requested-with") != "bdnex":
            raise HTTPException(403, "missing the `X-Requested-With: bdnex` header")
        origin = request.headers.get("origin")
        if origin and origin.split("://", 1)[-1] != request.headers.get("host"):
            raise HTTPException(403, "this request comes from another site")

    def library(self):
        if not self.settings.library_path.exists():
            raise HTTPException(503, f"no library yet ({self.settings.library_path}): run `bdnex import` first")
        try:
            lib = Library.for_settings(self.settings, readonly=True)
        except Exception as err:
            raise HTTPException(503, str(err)) from err
        try:
            yield lib
        finally:
            lib.close()

    def run_or_queue(self, request: Request, label: str, work, key: str = "", forever: bool = False):
        """Do a change now, or, while a task runs, queue it behind the running one (as linking, confirming and the duplicates do): it is done when its turn
        comes, in order, and the page follows the job. ``work()`` returns ``(answer, detail)``; a refusal that comes only at its turn fails the job and says why
        there. ``key``: the same change asked again while it waits queues nothing more (answers ``already``). Every change of the library that a task could
        be working on goes through here: a bare refusal ("a task is running") is for what cannot wait (see ``test_queue_is_not_forgotten``)."""
        self.can_change(request, forever)
        if self.jobs.busy() or self.jobs.queued():
            held = self.jobs.get(self.waiting[key]) if key and key in self.waiting else None
            if held is not None and held.status in ("queued", "running"):
                request.state.detail = {"queued": True, "job": held.id, "again": True}
                return {"queued": held.id, "already": True}  # (the same change is waiting its turn: a second one would be done twice, or fail)

            def later(log):
                try:
                    return work()[0]
                except HTTPException as err:
                    raise RuntimeError(str(err.detail)) from err
                finally:
                    self.waiting.pop(key, None)
            job = self.jobs.submit(label, later)
            if key:
                self.waiting[key] = job.id
            request.state.detail = {"queued": True, "job": job.id}
            return {"queued": job.id}
        answer, detail = work()
        request.state.detail = detail
        return answer

    def file_change(self, request: Request, file_id: int, act, label: Optional[str] = None):
        """One change on one file of the library, under the same rules as every other change (it waits its turn behind a running task, see
        :meth:`run_or_queue`). With a ``label`` it is one step for undo and redo (only changes of the library's rows: a change that also moves a file on the
        disk, the trash, gives none)."""
        def work():
            lib = Library.for_settings(self.settings)
            try:
                row = lib.file_by_id(file_id)
                if row is None:
                    raise HTTPException(404, f"no file {file_id}")
                if label is None:
                    answer = act(lib, row)
                else:
                    with journal.record(lib, f"{label}: {row['path'].rsplit('/', 1)[-1]}"):
                        answer = act(lib, row)
                return answer, getattr(request.state, "detail", None) or {"file_id": file_id}  # (an act may say more than that)
            finally:
                lib.close()
        return self.run_or_queue(request, f"{label or 'Change'}: file {file_id}", work)
