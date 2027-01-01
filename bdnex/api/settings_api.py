"""The settings page: every option with its kind, default and help, and a checked way to change one.

A change edits the user's own file line by line (comments stay), is validated as a whole before anything is written,
keeps the previous file as ``.bak`` and is applied to the running server at once (except the server's own options)."""

from __future__ import annotations

import typing
from pathlib import Path
from typing import Any

import yaml

from bdnex.config import SECRET_KEYS, ConfigError, Settings, build_settings, hide_userinfo, load_defaults, write_config_file
from bdnex.config_template import _help_of, packaged, set_value
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from bdnex.api.context import Context
from bdnex.importer import ai
from bdnex.ui.review_ai import Kept
from bdnex.config import user_config_path


class SettingsChange(BaseModel):
    changes: dict[str, Any]     # {"write.pdf": "tag", "import.workers": 2}
    preview: bool = True

HIDDEN = SECRET_KEYS  # secrets: never sent to the page
# a secret that can be typed on the page all the same: it goes in, and only "there is one" comes out. (The others open this server or are sent to an address you write: file only.)
WRITE_ONLY = {"ai.api_key"}
# where the volumes are, and where the Komga login is sent: set in the file, not from the page (a changed `komga.url` would send the key to another host)
FIXED = {"collection_path", "library", "komga.url"}


def _kind(annotation: Any) -> tuple[str, list, bool]:
    """``(kind, choices, nullable)``; kind is choice | bool | int | float | text | complex."""
    origin = typing.get_origin(annotation)
    args = typing.get_args(annotation)
    if origin is typing.Union:
        inner = [a for a in args if a is not type(None)]
        if len(inner) == 1:
            kind, choices, _ = _kind(inner[0])
            return kind, choices, True
        if all(a is bool or typing.get_origin(a) is typing.Literal for a in inner):  # true | false | auto
            return "choice", [c for a in inner for c in ([True, False] if a is bool else typing.get_args(a))], False
        return "complex", [], False
    if origin is typing.Literal:
        return "choice", list(args), False
    if annotation is bool:
        return "bool", [], False
    if annotation is int:
        return "int", [], False
    if annotation is float:
        return "float", [], False
    if annotation is str:
        return "text", [], False
    return "complex", [], False


def _limits(field) -> dict[str, Any]:
    found: dict[str, Any] = {}
    for item in field.metadata:
        for key, name in (("ge", "min"), ("gt", "min"), ("le", "max"), ("lt", "max")):
            if hasattr(item, key):
                found[name] = getattr(item, key)
    return found


def _value(settings: Settings, section: str, name: str) -> Any:
    holder = getattr(settings, "import_" if section == "import" else section) if section else settings
    return getattr(holder, "import_" if name == "import" else name)


def describe(settings: Settings, text: str) -> list[dict[str, Any]]:
    """The sections of the page, from the packaged defaults (their order and their help)."""
    mine = yaml.safe_load(text) or {}
    defaults = load_defaults()
    sections, general = [], []
    for item in packaged():
        if item.children:
            owner = Settings.model_fields["import_" if item.name == "import" else item.name].annotation
            options = [(item.name, name, line, owner.model_fields.get(name)) for name, line in item.children]
        else:
            options = [("", item.name, item.line, Settings.model_fields.get(item.name))]
        listed = []
        for section, name, line, field in options:
            key = f"{section}.{name}" if section else name
            if key in WRITE_ONLY:
                help_ = _help_of(line)
                listed.append({"key": key, "kind": "key", "choices": [], "nullable": True, "value": None, "default": None, "set": bool(_value(settings, section, name)),
                               "help": help_[0].lstrip("# ").strip() if help_ else "", "yours": name in (mine.get(section) or {}), "editable": True, "restart": False})
                continue
            if key in HIDDEN or field is None:
                continue
            kind, choices, nullable = _kind(field.annotation)
            default = (defaults.get(section) or {}).get(name) if section else defaults.get(name)
            help_ = _help_of(line)
            current = _value(settings, section, name)
            if key == "komga.url" and isinstance(current, str):
                current = hide_userinfo(current)  # http://user:password@host
            listed.append({
                "key": key, "kind": kind, "choices": choices, "nullable": nullable, **_limits(field), "long": any(hasattr(item, "max_length") for item in field.metadata),
                "value": current if kind != "complex" else None,
                "default": default if kind != "complex" else None,
                "help": help_[0].lstrip("# ").strip() if help_ else "",
                "yours": (name in (mine.get(section) or {})) if section else (name in mine),
                "editable": kind != "complex" and key not in FIXED,
                "restart": section == "api"})
        if listed and item.children:
            sections.append({"name": item.name, "options": listed})
        else:
            general += listed  # the options that are not in a section: library, source...
    return ([{"name": "general", "options": general}] if general else []) + sections


def _coerce(option: dict[str, Any], value: Any) -> Any:
    kind = option["kind"]
    if kind == "key":
        value = value.strip() if isinstance(value, str) else value
        if value is None or value == "":
            return None
        if not isinstance(value, str) or len(value) > 500 or not all("!" <= letter <= "~" for letter in value):
            raise ValueError(f"{option['key']}: this is not a key (letters, digits and signs, no space)")  # (never the value itself)
        return value
    if value is None or (isinstance(value, str) and value == "" and kind != "text"):
        if option["nullable"] or value is None:
            return None
        raise ValueError(f"{option['key']}: a value is needed")
    if kind == "choice":
        for choice in option["choices"]:
            if value == choice and type(value) is type(choice):
                return choice
        if isinstance(value, str) and value.lower() in ("true", "false") and True in option["choices"]:
            return value.lower() == "true"  # the page sends a choice as text
        return value if isinstance(value, str) else str(value)  # not one of them: reported by the caller
    if kind == "bool":
        if not isinstance(value, bool):
            raise ValueError(f"{option['key']}: true or false")
        return value
    if kind == "int":
        if isinstance(value, bool) or not isinstance(value, (int, float)) and not (isinstance(value, str) and value.strip().lstrip("-").isdigit()):
            raise ValueError(f"{option['key']}: a whole number")
        return int(value)
    if kind == "float":
        try:
            return float(value)
        except (TypeError, ValueError):
            raise ValueError(f"{option['key']}: a number") from None
    if isinstance(value, (dict, list)):
        raise ValueError(f"{option['key']}: text")
    return str(value)


def change(settings: Settings, path: Path, changes: dict[str, Any], apply: bool) -> dict[str, Any]:
    """Validate ``changes`` (``{"write.pdf": "tag"}``) against the file at ``path``; with ``apply`` write the file and update
    ``settings``. Raises ``ValueError`` (a bad option or value, with the reason) or ``ConfigError``."""
    text = path.read_text(encoding="utf-8")
    known = {option["key"]: option for section in describe(settings, text) for option in section["options"]}
    lines = []
    for key, raw in changes.items():
        option = known.get(key)
        if option is None:
            raise ValueError(f"{key}: not an option you can change here")
        if not option["editable"]:
            raise ValueError(f"{key}: change it in the configuration file")
        value = _coerce(option, raw)
        if option["kind"] == "choice" and value not in option["choices"]:
            raise ValueError(f"{key}: one of {', '.join(map(str, option['choices']))}")
        for bound, test in (("min", lambda v, b: v >= b), ("max", lambda v, b: v <= b)):
            if bound in option and value is not None and not test(value, option[bound]):
                raise ValueError(f"{key}: must be {'at least' if bound == 'min' else 'at most'} {option[bound]}")
        text = set_value(text, key, value)
        if option["kind"] == "key":
            lines.append(f"{key}: " + ("a new key" if value else "removed"))
            continue
        lines.append(f"{key}: {option['value']!r} -> {value!r}")  # (the page's value is already masked)
    try:
        new_settings, _, _ = build_settings(yaml.safe_load(text) or {})
    except ConfigError as err:
        raise ValueError(str(err)) from err
    restart = sorted({key for key in changes if key.startswith("api.")})
    if apply:
        write_config_file(path, text)  # atomic, keeps the mode (also of the .bak) and a symbolic link
        for name in type(settings).model_fields:  # the running server follows at once (its closures hold this object)
            setattr(settings, name, getattr(new_settings, name))
    return {"changes": lines, "restart": restart, "stored": apply}


def router(ctx: Context) -> APIRouter:
    router = APIRouter()
    settings, jobs, guarded, can_change = ctx.settings, ctx.jobs, ctx.guarded, ctx.can_change

    @router.get("/api/settings", dependencies=guarded, summary="Every option with its kind, default and help (no secrets)")
    def settings_list(request: Request):
        path = user_config_path()
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        prompts = ai.prompts(settings)
        return {"path": str(path), "allow_changes": ctx.may(request, "settings:write"), "sections": describe(settings, text),
                "ai": {"provider": settings.ai.provider, "key_place": ai.key_place(settings), "kept": len(Kept(settings).all), 
                       "actions": [{"key": f"ai.{key}", "what": what, "prompt": prompts[key]} for key, what in ai.ACTIONS]}}

    @router.post("/api/settings", dependencies=guarded,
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
            return change(settings, path, body.changes, apply=not body.preview)
        except ValueError as err:
            raise HTTPException(400, str(err)) from err

    return router
