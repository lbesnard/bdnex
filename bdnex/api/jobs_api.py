"""The tasks: start one, follow it, answer it, stop it."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel

from bdnex.api.context import Context, MAX_LIMIT
from bdnex.api.jobs import Busy, JobError, SPECS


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
    erase_originals: bool = False   # write / move / convert / repair: the converted original is deleted at once, not trashed (cannot be undone)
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
    dry_run: bool = False        # review-ai: the AI is asked (it costs) and its answers shown, no match is changed. It spends money, so it is a real run and not a preview
    apply: bool = False          # review-ai: only do what the dry runs said; the AI is not asked
    kinds: list[str] = []        # review-ai: only `none` (no album), `red`, `orange` and / or `cyan` files
    refresh: bool = False        # author-read: ask the site again, even if the page was read
    queue: bool = False          # another job runs: wait for it (status `queued`) instead of being refused


class QuestionAnswer(BaseModel):
    question: int               # the id of the question being answered
    choice: Optional[int] = None
    choices: list[int] = []
    text: str = ""


def router(ctx: Context) -> APIRouter:
    router = APIRouter()
    jobs, allow_changes, guarded, changing, can_change = ctx.jobs, ctx.allow_changes, ctx.guarded, ctx.changing, ctx.can_change

    # ------------------------------------------------------------------------- jobs
    @router.get("/api/jobs/available", dependencies=guarded, summary="The jobs that can be started")
    def available(request: Request):
        return {"items": [{"command": name, "label": spec.label, "writes": spec.writes, "fields": list(spec.fields),
                           "preview": spec.preview, "asks": spec.asks, "forever": spec.forever} for name, spec in SPECS.items() if spec.listed],
                "allow_changes": ctx.may(request, "tasks:write"), "allow_forever": ctx.may(request, "delete:write")}

    @router.get("/api/jobs", dependencies=guarded, summary="The runs of tasks, newest first, a page at a time (`before`: the number the next page starts under)")
    def job_list(before: Optional[int] = Query(None, ge=1), limit: int = Query(50, ge=1, le=MAX_LIMIT)):
        runs, more = jobs.page(before, limit)
        return {"items": [{**job.public(after=10 ** 9), "lines": []} for job in runs], "more": more}

    @router.get("/api/jobs/{job_id}", dependencies=guarded, summary="One job, with its output from line `after`")
    def job_get(job_id: int, after: int = Query(0, ge=0)):
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(404, f"no job {job_id}")
        return job.public(after=after)

    @router.post("/api/jobs", dependencies=guarded, summary="Start a job (a preview changes nothing)")
    def job_start(request: Request, body: JobRequest):
        if not body.preview:  # the real run is a change: all the safeguards apply
            spec = SPECS.get(body.command)
            can_change(request, forever=body.erase_originals or (spec is not None and spec.forever))
        try:
            options = {"preview": body.preview, "query": body.query, "paths": body.paths, "copy": body.copy_files, "as_is": body.as_is,
                       "batch": body.batch,
                       "interactive": body.interactive, "steps": body.steps, "auto": body.auto, "files": body.files, "force": body.force,
                       "formats": body.formats, "older_than": body.older_than, "id": body.id, "place": body.place, "old": body.old, "new": body.new,
                       "album": body.album, "only": body.only, "fields": body.fields, "with_review": body.with_review,
                       "delete_originals": body.delete_originals, "erase_originals": body.erase_originals, "all": body.all, "check_formats": body.check_formats, "not_read_for": body.not_read_for,
                       "backup": body.backup, "person": body.person, "refresh": body.refresh, "again": body.again, "dry_run": body.dry_run, "apply": body.apply, "kinds": body.kinds, "series": body.series}
            job = jobs.start(body.command, options, allow_changes=allow_changes, queue=body.queue)
            request.state.detail = {"command": body.command, "arguments": job.argv, "preview": body.preview}
        except JobError as err:
            raise HTTPException(400, str(err)) from err
        except PermissionError as err:
            raise HTTPException(403, str(err)) from err
        except Busy as err:
            raise HTTPException(409, str(err)) from err
        return job.public()

    @router.get("/api/jobs/{job_id}/events", dependencies=guarded,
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

    @router.get("/api/jobs/{job_id}/image", dependencies=guarded, summary="The picture shown with the question a task is waiting on")
    def job_image(job_id: int):
        job = jobs.get(job_id)
        image = job.question_image if job else None
        if not image:
            raise HTTPException(404, "no picture with this question")
        return Response(image, media_type="image/png", headers={"Cache-Control": "no-store"})

    @router.post("/api/jobs/{job_id}/answer", dependencies=changing, summary="**Change:** answer the question a job is waiting on")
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

    @router.post("/api/jobs/{job_id}/cancel", dependencies=changing, summary="Ask a running job to stop, or take a queued one out of the queue")
    def job_cancel(job_id: int):
        if not jobs.cancel(job_id):
            raise HTTPException(404, f"job {job_id} is not running")
        return {"ok": True}

    return router
