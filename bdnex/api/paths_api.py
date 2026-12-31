"""The Paths page: where ``bdnex move`` puts files, edited with the result shown on your own library before anything is saved.

The templates are checked by the same code the configuration uses; the preview is the plan ``bdnex move -n`` makes (offline, read only, nothing
is written or moved); saving edits the same configuration file as the Settings page (checked as a whole, the previous file kept as ``.bak``).
"""

from __future__ import annotations

import os
import time
from typing import Any

import yaml
from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel, Field, ValidationError

from bdnex.config import ConfigError, PathRule, _check_template, build_settings, user_config_path, write_config_file
from bdnex.config_template import set_rules, set_value
from bdnex.library import Library
from bdnex.organizer import template as tpl
from fastapi import APIRouter
from bdnex.api.context import Context

MAX_FILES = 30000      # a library bigger than this is looked at by sample (the page says so)
EXAMPLES = 3           # examples shown for each top folder
TOP_FOLDERS = 40
UNPLACED = 8


class RuleBody(BaseModel):
    match: list[str] = Field(default_factory=list)
    template: str = ""


class PathsBody(BaseModel):
    series: str
    oneshot: str
    rules: list[RuleBody] = Field(default_factory=list)


def problems_of(body: PathsBody) -> list[dict[str, str]]:
    """What is wrong with the templates and rules, each with where (``series``, ``oneshot``, ``rule 2``): the same checks as the configuration."""
    found: list[dict[str, str]] = []
    for where, value in (("series", body.series), ("oneshot", body.oneshot)):
        if not value.strip():
            found.append({"where": where, "message": "a template is needed"})
            continue
        try:
            _check_template(value)
        except ValueError as err:
            found.append({"where": where, "message": str(err)})
    for number, rule in enumerate(body.rules, 1):
        try:
            PathRule(match=rule.match, template=rule.template)
        except (ValidationError, ValueError) as err:
            found.append({"where": f"rule {number}", "message": _first_message(err)})
    return found


def _first_message(err: Exception) -> str:
    if isinstance(err, ValidationError):
        item = err.errors()[0]
        where = ".".join(str(p) for p in item["loc"])
        return f"{where}: {item['msg'].removeprefix('Value error, ')}" if where else item["msg"]
    return str(err)


def with_paths(settings, body: PathsBody):
    """A copy of ``settings`` whose templates and rules are the page's (not validated here: :func:`problems_of` did)."""
    paths = settings.paths.model_copy(update={"series": body.series, "oneshot": body.oneshot,
                                               "rules": [PathRule(match=r.match, template=r.template) for r in body.rules]})
    return settings.model_copy(update={"paths": paths})


def preview(settings, lib: Library, body: PathsBody) -> dict[str, Any]:
    """Where every file would go with these templates, summed up: how many move, by top folder with examples, and what cannot be placed."""
    from bdnex.organizer.organizer import Deferred, FileResult, Organizer, _Deferring

    candidate = with_paths(settings, body)
    organizer = Organizer(lib, candidate, prompter=_Deferring(), pretend=True)
    root = str(candidate.require_collection())
    rows = lib.conn.execute(
        "SELECT f.id, f.path, f.format, f.album_id, f.spare, a.category FROM files f JOIN albums a ON a.id = f.album_id ORDER BY f.id").fetchall()
    total, sampled = len(rows), False
    if total > MAX_FILES:  # every n-th file: the shape of the answer is the same, and it stays quick
        step = -(-total // MAX_FILES)
        rows, sampled = rows[::step], True
    uses_category = any("category" in tpl.template_fields(t) or "category" in t
                        for t in [body.series, body.oneshot, *(r.template for r in body.rules)])
    folders: dict[str, dict[str, Any]] = {}
    unplaced: list[dict[str, str]] = []
    moves = stays = unplaced_count = no_category = 0
    for row in rows:
        if not row["category"]:
            no_category += 1
        current = lib._resolve(row["path"])
        name = os.path.basename(current)
        try:
            dest = organizer._destination(current, row["format"] or "cbz", row["album_id"], "move", bool(row["spare"]))
            why = ""
        except Deferred:
            dest, why = None, "a field its template needs is empty (paths.missing_field asks for it)"
        except Exception as err:  # a template that cannot be filled for this album
            dest, why = None, str(err)[:160]
        if isinstance(dest, FileResult):
            dest, why = None, dest.note or dest.outcome
        if not isinstance(dest, str):
            unplaced_count += 1
            if len(unplaced) < UNPLACED:
                unplaced.append({"name": name, "why": why or "no destination"})
            continue
        new = os.path.relpath(dest, root) if dest.startswith(root) else dest
        old = os.path.relpath(current, root) if current.startswith(root) else current
        top = new.split("/", 1)[0] if "/" in new else "(the collection itself)"
        entry = folders.setdefault(top, {"folder": top, "files": 0, "moves": 0, "examples": []})
        entry["files"] += 1
        if new != old:
            moves += 1
            entry["moves"] += 1
            if len(entry["examples"]) < EXAMPLES:
                entry["examples"].append({"name": name, "from": old, "to": new})
        else:
            stays += 1
    shown = sorted(folders.values(), key=lambda e: -e["files"])
    return {"ok": True, "errors": [], "files": len(rows), "of": total, "sampled": sampled, "moves": moves, "stays": stays,
            "unplaced": unplaced_count, "unplaced_examples": unplaced, "folders": shown[:TOP_FOLDERS], "more_folders": max(0, len(shown) - TOP_FOLDERS),
            "uses_category": uses_category, "no_category": no_category}


def save(settings, path, body: PathsBody) -> dict[str, Any]:
    """Write the templates and rules into the configuration file (checked as a whole first, the old file kept as ``.bak``) and apply them to the
    running server. Raises ``ValueError`` with the reason."""
    text = path.read_text(encoding="utf-8")
    text = set_value(text, "paths.series", body.series)
    text = set_value(text, "paths.oneshot", body.oneshot)
    text = set_rules(text, [{"match": r.match, "template": r.template} for r in body.rules])
    try:
        new_settings, _, _ = build_settings(yaml.safe_load(text) or {})
    except ConfigError as err:
        raise ValueError(str(err)) from err
    write_config_file(path, text)
    settings.paths = new_settings.paths  # the running server follows at once (its closures hold this object)
    return {"stored": True, "path": str(path)}


def router(ctx: Context) -> APIRouter:
    router = APIRouter()
    settings, guarded, library, can_change, jobs = ctx.settings, ctx.guarded, ctx.library, ctx.can_change, ctx.jobs

    @router.get("/api/paths", dependencies=guarded, summary="The path templates and rules now in use, and what a template may use")
    def paths_get(request: Request):
        p = settings.paths
        return {"series": p.series, "oneshot": p.oneshot, "rules": [{"match": list(r.match), "template": r.template} for r in p.rules],
                "missing_field": p.missing_field, "placeholder": p.placeholder, "variables": list(tpl.FIELD_NAMES), "functions": list(tpl.FUNCTIONS),
                "allow_changes": ctx.may(request, "settings:write"), "collection": str(settings.collection_path or "")}

    @router.post("/api/paths/preview", dependencies=guarded,
              summary="Check templates and rules and show where every file of the library would go with them (offline: nothing is written or moved)")
    def paths_preview(body: PathsBody, lib: Library = Depends(library)):
        errors = problems_of(body)
        if errors:
            return {"ok": False, "errors": errors}
        began = time.monotonic()
        try:
            out = preview(settings, lib, body)
        except Exception as err:  # e.g. no collection folder set: said, not a crash
            raise HTTPException(409, str(err)) from err
        out["seconds"] = round(time.monotonic() - began, 2)
        return out

    @router.post("/api/paths", dependencies=guarded,
              summary="**Change:** save the templates and rules into your configuration file (checked first; no file is moved: `bdnex move` does that)")
    def paths_save(body: PathsBody, request: Request):
        can_change(request)
        if jobs.busy():
            raise HTTPException(409, "a task is running: wait for it to finish, or cancel it")
        errors = problems_of(body)
        if errors:
            raise HTTPException(400, "; ".join(f"{e['where']}: {e['message']}" for e in errors))
        path = user_config_path()
        if not path.exists():
            raise HTTPException(409, f"there is no configuration file yet ({path}): run `bdnex config --update`")
        try:
            out = save(settings, path, body)
        except ValueError as err:
            raise HTTPException(400, str(err)) from err
        request.state.detail = {"series": body.series, "oneshot": body.oneshot, "rules": len(body.rules)}
        return out

    return router
