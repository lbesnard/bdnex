"""The Imports page: what the folder watch does and what waits in the import folders (``bdnex/importer/arrivals.py``).

What was imported is a view of the library (the filter ``Added`` of the Library page); this page adds what the library cannot show: the files that
have not been imported yet, whether the watch is on, when it looks next, and its latest runs. ``Import now`` starts the same task the watch starts."""

from __future__ import annotations

import os
import time
from typing import Any

from fastapi import HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from bdnex.importer import arrivals
from bdnex.library import Library
from fastapi import APIRouter
from bdnex.api.context import Context

RUNS = 8  # the watch's latest runs shown


class Paths(BaseModel):
    paths: list[str] = Field(min_length=1, max_length=2000)


LOOK_KEPT = 20  # seconds the folders' state is kept (a file that was just copied in shows at the next look: the watch settles files for longer than that)


def router(ctx: Context) -> APIRouter:
    router = APIRouter()
    settings, guarded, can_change, jobs, watcher = ctx.settings, ctx.guarded, ctx.can_change, ctx.jobs, ctx.watcher

    kept: dict[str, Any] = {"key": None, "at": 0.0, "found": None}

    @router.get("/api/imports", dependencies=guarded,
             summary="The folder watch (on or off, when it looks next, its latest runs) and what waits in the import folders: new, still being copied, skipped")
    def imports_state() -> dict[str, Any]:
        found: dict[str, Any] = {"sources": [], "counts": {"imported": 0, "skipped": 0, "changing": 0, "new": 0, "clearable": 0, "corrupted": 0, "duplicate": 0, "failed": 0}, "files": {"skipped": [], "changing": [], "new": [], "corrupted": [], "duplicate": [], "failed": []}, "max": arrivals.LIST_MAX}
        runs = [job for job in jobs.all() if job.command == "watch"][:RUNS]
        if settings.library_path.exists() and settings.import_.sources:
            # Looking walks every import folder (on a network mount, one round trip per file): the answer is kept for a few seconds, and until a run starts or ends
            # (the page asks again every 15 s, and the Library list beside it asks for its own things).
            key = (tuple((job.id, job.status) for job in jobs.all()[:3]), settings.watch.settle)
            if kept["key"] != key or time.time() - kept["at"] > LOOK_KEPT:
                with Library.for_settings(settings, readonly=True) as lib:
                    kept.update(key=key, at=time.time(), found=arrivals.look(lib, settings, settings.watch.settle))
            found = kept["found"]
        summaries = _summaries(settings, runs)
        return {**found,
                "watch": {"enabled": settings.watch.enabled, "interval": settings.watch.interval, "settle": settings.watch.settle, "stage": settings.watch.stage,
                          "last_at": watcher.last_at, "next_at": watcher.next_at if settings.watch.enabled else None, "now": time.time()},
                "runs": [{"id": job.id, "status": job.status, "started": job.started, "finished": job.finished,
                          "tail": [line for line in job.lines if line.strip()][-3:], "progress": _progress(job), "seconds": round((job.finished or time.time()) - job.started) if job.started else None, "outcomes": summaries.get(job.id, {})} for job in runs],
                "unsorted": _unsorted(settings)}

    @router.get("/api/imports/run/{job_id}", dependencies=guarded,
             summary="What one run of the watch did, file by file: imported (with its album), skipped, failed, duplicate")
    def run_files(job_id: int) -> dict[str, Any]:
        job = jobs.get(job_id)
        if job is None or job.command not in ("watch", "import"):
            raise HTTPException(404, f"no import run {job_id}")
        items = _run_items(settings, job)
        return {"id": job_id, "items": items, "problems": _unexplained(_problems(job), items)}

    def inbox_file(path: str) -> str:
        """A comic file under an import folder (the comparison reads files: never one outside them)."""
        from bdnex.library.scan import COMIC_EXTENSIONS

        full = os.path.abspath(path)
        if settings.source_for(full) is None or not full.lower().endswith(COMIC_EXTENSIONS) or not os.path.isfile(full):
            raise HTTPException(404, "not a comic file of an import folder")
        return full

    @router.get("/api/imports/compare", dependencies=guarded,
             summary="A file of an import folder next to the library files it may duplicate (the identical bytes, its album, the closest names): format, size, pages, sharpness and which is better. Reads the whole file: it takes a moment")
    def compare_file(path: str = Query(...)) -> dict[str, Any]:
        full = inbox_file(path)
        with Library.for_settings(settings, readonly=True) as lib:
            return _compare(lib, settings, full)

    @router.get("/api/imports/cover", dependencies=guarded, summary="The first page of a file of an import folder, as a small picture")
    def inbox_cover(path: str = Query(...), width: int = Query(320, ge=60, le=800)) -> Response:
        from bdnex.importer import covers
        from bdnex.library.scan import detect_format
        from bdnex import pictures

        full = inbox_file(path)
        image = covers.front_cover(full, detect_format(full) or "")
        small = pictures.small_png(image, width=width) if image else None
        if not small:
            raise HTTPException(404, "no first page could be read from this file")
        return Response(small[0], media_type="image/png", headers={"Cache-Control": "private, max-age=600"})

    @router.get("/api/imports/history", dependencies=guarded,
             summary="What the imports did with files, newest first: look a file up by a part of its name (outcome, score, album, the reason). The import log, not only the runs still in memory")
    def history(q: str = Query("", description="part of a file name"), limit: int = Query(60, ge=1, le=300)) -> dict[str, Any]:
        if not settings.library_path.exists():
            return {"items": []}
        like = "%" + q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        with Library.for_settings(settings, readonly=True) as lib:
            rows = lib.conn.execute(
                "SELECT l.path, l.outcome, l.score, l.at, l.note, a.title, a.volume, s.name AS series FROM import_log l "
                "LEFT JOIN albums a ON a.id = l.album_id LEFT JOIN series s ON s.id = a.series_id "
                "WHERE l.path LIKE ? ESCAPE '\\' ORDER BY l.id DESC LIMIT ?", (like, limit)).fetchall()
        return {"items": [{"name": os.path.basename(r["path"]), "outcome": OUTCOMES.get(r["outcome"], r["outcome"]), "score": r["score"], "at": r["at"], "why": r["note"] or "",
                           "album": " ".join(x for x in (r["series"], f"T{r['volume']}" if r["volume"] else None, r["title"]) if x) or None} for r in rows]}

    @router.post("/api/imports/trash", dependencies=guarded,
              summary="**Change:** move to the trash the ticked files of the import folders that an import found in the library already (restorable from the Trash page); a copy-only source is left alone. While a task runs it waits its turn behind it (`queued`: the job)")
    def trash_duplicates(body: Paths, request: Request) -> dict[str, Any]:
        can_change(request)
        paths = list(dict.fromkeys(body.paths))

        def move_all(log=None) -> dict[str, Any]:  # (checked when it runs: a file may have changed or gone while it waited)
            from bdnex import trash
            from bdnex.importer import unsorted

            moved, left = 0, []
            with Library.for_settings(settings) as lib:
                for path in paths:
                    name, source = os.path.basename(path), settings.source_for(path)
                    last = lib.last_import(path) if source is not None else None
                    if source is None:
                        left.append(f"{name}: not in an import folder")
                    elif source.mode == "copy":
                        left.append(f"{name}: in a source that is only copied from, it is never changed (`Clear the imported originals` is the way)")
                    elif not os.path.isfile(path):
                        left.append(f"{name}: not there any more")
                    elif not last or last["outcome"] != "duplicate" or lib.get_file(path) is not None:
                        left.append(f"{name}: not a file an import found in the library already")  # (only these: this is not a way to delete any file of a folder)
                    else:
                        try:
                            trash.move_to_trash(lib, settings, path, "already in the library: trashed from the Imports page")
                            unsorted.prune(os.path.dirname(path), source.folder)
                            moved += 1
                        except OSError as err:
                            left.append(f"{name}: could not be moved ({err})")
            kept["key"] = None  # (the folders changed: the next look reads them again)
            return {"trashed": moved, "left": left[:20], "left_count": len(left)}

        if jobs.busy() or jobs.queued():  # a task is running: this waits its turn behind it (it may be reading these very files), like a confirm or an edit
            job = jobs.submit(f"Trash {len(paths)} inbox file(s)", move_all)
            request.state.detail = {"queued": True, "job": job.id, "files": len(paths)}
            return {"trashed": 0, "left": [], "left_count": 0, "queued": job.id}
        done = move_all()
        request.state.detail = {"files": done["trashed"], "left": done["left_count"]}
        return done

    @router.post("/api/imports/look", dependencies=guarded,
              summary="**Change:** look at the import folders now (the task the watch starts; it waits behind a running task)")
    def look_now(request: Request) -> dict[str, Any]:
        can_change(request)
        started = watcher.look(now=True)
        request.state.detail = {"started": started}
        return {"started": started, "job": watcher.last_job if started else None, "reason": watcher.reason}

    return router


def _unsorted(settings) -> dict[str, Any]:
    """The holding folder (``import.unsorted``): its name, and how many files of the library are in it (they are listed by the Library, on that folder)."""
    name = (settings.import_.unsorted or "").strip().strip("/")
    from bdnex.importer import unsorted

    if not name or unsorted.folder(settings) is None:
        return {"folder": None, "count": 0}
    count = 0
    if settings.library_path.exists():
        with Library.for_settings(settings, readonly=True) as lib:
            count = lib.conn.execute("SELECT COUNT(*) FROM files WHERE substr(path, 1, ?) = ?", (len(name) + 1, name + "/")).fetchone()[0]
    return {"folder": name, "count": count}


def _closest(lib, name: str, limit: int = 3) -> list[dict[str, Any]]:
    """The library files whose album reads most like a file name (series, volume, title), best first: the same book under another scan."""
    from rapidfuzz import fuzz, process

    from bdnex.importer.confirm import fold

    rows = lib.conn.execute("SELECT f.id AS id, s.name AS series, a.volume AS volume, a.title AS title FROM files f JOIN albums a ON a.id = f.album_id "
                            "LEFT JOIN series s ON s.id = a.series_id WHERE f.spare = 0").fetchall()
    if not rows:
        return []
    wanted = fold(os.path.splitext(name)[0])
    names = [fold(" ".join(x for x in (r["series"], str(r["volume"] or ""), r["title"]) if x)) for r in rows]
    found = process.extract(wanted, names, scorer=fuzz.token_set_ratio, limit=limit, score_cutoff=70)
    return [lib.file_by_id(rows[index]["id"]) for _, _, index in found]


def _compare(lib, settings, path: str) -> dict[str, Any]:
    from bdnex import versions
    from bdnex.importer import unsorted
    from bdnex.library import dupes

    new = versions.facts_of(lib, path)
    seen: dict[int, str] = {}
    last = lib.last_import(path)
    rows: list[tuple[dict, str]] = [(r, "the identical file") for r in lib.files_with_md5(new.md5) if r["path"] != path] if new.md5 else []
    if last and last.get("album_id") is not None:
        rows += [(r, "its album") for r in lib.files_for_album(last["album_id"])]
    rows += [(r, "closest name in the library") for r in _closest(lib, os.path.basename(path)) if r]
    if any(how == "the identical file" for _, how in rows):
        rows = [(r, how) for r, how in rows if how == "the identical file"]  # (the very same bytes: nothing else is worth comparing it with)
    shown = []
    for row, how in rows:
        if row["id"] in seen or not os.path.exists(row["path"]):
            continue
        seen[row["id"]] = how
        facts = dupes.facts_of(row)
        verdict = versions.compare([facts], new, settings.duplicates.prefer)
        shown.append({"file_id": row["id"], "name": os.path.basename(row["path"]), "path": os.path.relpath(row["path"], str(settings.collection_path)) if str(row["path"]).startswith(str(settings.collection_path)) else row["path"],
                      "how": how, **_facts_json(facts), "relation": verdict.relation, "suggestion": "inbox" if verdict.suggestion == versions.KEEP_NEW else "library", "reason": verdict.reason})
    notice = None
    named = unsorted.identical_file((last or {}).get("note"))
    if named and not any(how == "the identical file" for how in seen.values()):
        notice = f"The last import found a byte-identical file ({os.path.basename(named)}), but it is not in the library any more: these are the closest files instead, none of them the same bytes."
    return {"file": {"name": os.path.basename(path), "path": path, **_facts_json(new)}, "others": shown[:5], "notice": notice}


def _facts_json(facts) -> dict[str, Any]:
    from bdnex import versions

    return {"format": facts.format, "size": facts.size, "pages": facts.pages, "damaged": facts.corrupted, "quality": versions.quality_text(facts)}


OUTCOMES = {"tagged": "imported", "partial": "partial", "skipped": "skipped", "duplicate": "duplicate", "failed": "failed", "rejected": "rejected"}  # the import log's words, in the page's


def _window(job) -> tuple[float, float]:
    """The seconds a run lasted, a little wider each side (the log stamps whole seconds, in UTC)."""
    return job.started - 2, (job.finished or time.time()) + 2


def _summaries(settings, runs) -> dict[int, dict[str, int]]:
    """``{run id: {outcome: files}}`` for each run: the files its own output names (all of them), else what its import wrote in the import log while it ran."""
    out: dict[int, dict[str, int]] = {}
    rest = []
    for job in runs:
        items = [i for i in _from_output([_plain(line) for line in getattr(job, "lines", [])]) if i["outcome"] != "already"]
        if items:
            count: dict[str, int] = {}
            for item in items:
                count[item["outcome"]] = count.get(item["outcome"], 0) + 1
            out[job.id] = count
        else:
            rest.append(job)
    if not rest or not settings.library_path.exists():
        return out
    with Library.for_settings(settings, readonly=True) as lib:
        for job in rest:
            start, end = _window(job)
            rows = lib.conn.execute("SELECT outcome, COUNT(*) FROM import_log WHERE at >= datetime(?, 'unixepoch') AND at <= datetime(?, 'unixepoch') GROUP BY outcome", (start, end))
            out[job.id] = {OUTCOMES.get(o, o): n for o, n in rows}
    return out


def _run_items(settings, job, limit: int = 5000) -> list[dict[str, Any]]:
    """Every file a run looked at: its name, what became of it, the album it was linked to. The run's own output names them all (the import log only holds what was
    decided in that run: a file skipped or found in the library at an earlier run is remembered, not logged again), so it is read first; the log is the fallback."""
    text = [_plain(line) for line in job.lines]
    items = _from_output(text)
    if items:
        return items[:limit]
    if not settings.library_path.exists():
        return []
    start, end = _window(job)
    with Library.for_settings(settings, readonly=True) as lib:
        rows = lib.conn.execute(
            "SELECT l.path, l.outcome, l.score, l.at, a.title, a.volume, s.name AS series FROM import_log l "
            "LEFT JOIN albums a ON a.id = l.album_id LEFT JOIN series s ON s.id = a.series_id "
            "WHERE l.at >= datetime(?, 'unixepoch') AND l.at <= datetime(?, 'unixepoch') ORDER BY l.id LIMIT ?", (start, end, limit)).fetchall()
        return [{"name": os.path.basename(r["path"]), "outcome": OUTCOMES.get(r["outcome"], r["outcome"]), "score": r["score"], "why": _why(text, os.path.basename(r["path"])),
                 "album": " ".join(x for x in (r["series"], f"T{r['volume']}" if r["volume"] else None, r["title"]) if x) or None} for r in rows]


_HEAD = __import__("re").compile(r"^●\s+(complete|matched|skipped|duplicate|failed|already|pretend)\s+(\d+) file\(s\)(?: - (.*))?$")
_SCORE = __import__("re").compile(r"^(.*) \((\d+)%\)$")
_REJECTED = ("not a cbz", "damaged (", "unreadable archive", "can not be opened")  # what an unattended run says of a file it refused (it is "rejected" on the page, not a failure to retry)
_WORDS = {"complete": "imported", "matched": "partial", "skipped": "skipped", "duplicate": "duplicate", "failed": "failed", "already": "already", "pretend": "pretend"}


def _from_output(text: list[str]) -> list[dict[str, Any]]:
    """The files of an import's ``Result`` blocks: ``● failed  6 file(s) - the reason`` then one line a file (``name`` or ``name (96%)``), its ``-> album`` and its own ``· note``."""
    items: list[dict[str, Any]] = []
    word, shared = None, ""
    for line in (t.strip() for t in text):
        head = _HEAD.match(line)
        if head:
            word, shared = head.group(1), head.group(3) or ""
            continue
        if word is None:
            continue
        if not line or line.startswith(("See ", "bdnex ", "(`")) or line[0].isdigit() and "file(s)" in line:
            word = None  # (the closing lines are no file)
        elif line.startswith("->") and items:
            items[-1]["album"] = line[2:].strip()
        elif line.startswith("· ") and items:
            items[-1]["why"] = line[2:][:200]
            if items[-1]["outcome"] == "failed" and items[-1]["why"].lower().startswith(_REJECTED):
                items[-1]["outcome"] = "rejected"
        else:
            scored = _SCORE.match(line)
            name, score = (scored.group(1), float(scored.group(2))) if scored else (line, None)
            items.append({"name": os.path.basename(name), "outcome": _WORDS[word], "score": score, "why": shared[:200], "album": None})
            if word == "failed" and shared.lower().startswith(_REJECTED):
                items[-1]["outcome"] = "rejected"
    return items


_ANSI = __import__("re").compile(r"\x1b\[[0-9;]*m")


def _plain(line: str) -> str:
    return _ANSI.sub("", line).strip()


def _why(text: list[str], name: str) -> str:
    """What the run's own output said about a file (its reason for skipping or failing): the first line that names it and says more than its name."""
    for line in text:
        if name in line:
            rest = line.split(name, 1)[1].strip(" :-—·→()")
            if len(rest) > 3:
                return rest[:200]
    return ""


_COUNT = __import__("re").compile(r"\[(\d+)/(\d+)\]\s*(\d+%)?")


def _progress(job) -> str:
    """How far a run that has not ended is: its last ``[12/51] 23%`` line (the import's own progress), else nothing."""
    if job.status not in ("running", "queued"):
        return ""
    for line in reversed(job.lines):
        got = _COUNT.search(_plain(line))
        if got:
            return f"{got.group(1)} of {got.group(2)} file(s)" + (f" ({got.group(3)})" if got.group(3) else "")
    return ""


def _unexplained(problems: list[str], items: list[dict[str, Any]]) -> list[str]:
    """A file's own ``failed: name - reason`` line is in its list already: only what no file explains is a problem of the run."""
    names = [item["name"] for item in items]
    return [line for line in problems if not any(name in line for name in names)]


def _problems(job) -> list[str]:
    """What went wrong in a run, in its own words: the lines that say so (not the closing advice about the command line)."""
    bad = [_plain(line) for line in job.lines if any(w in line.lower() for w in ("error", "failed", "traceback", "cannot", "can not", "refused"))]
    return [line for line in bad if line and "bdnex " not in line][:6]
