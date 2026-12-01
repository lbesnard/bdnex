"""Which bdnex this is: its version, and the commit when the code is not exactly a release.

A release (a pip install, the Docker image of a release) is its version number. A checkout that is ahead of its last tag (a clone you
run with ``uv run``, an image built by hand) also says which commit, so a report of a bug can be tied to the code."""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any, Optional


def _git_describe(root: Path) -> Optional[str]:
    # only bdnex's own checkout: a package installed in a virtualenv that sits inside someone else's repository must not report that repository
    if not (root / ".git").exists() or not (root / "pyproject.toml").is_file():
        return None
    try:
        done = subprocess.run(["git", "-C", str(root), "describe", "--tags", "--always", "--long", "--dirty"],
                              capture_output=True, text=True, timeout=3, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def parse(described: str) -> dict[str, Any]:
    """``v0.21.0-44-g496697c-dirty`` -> ``{"ahead": 44, "commit": "496697c", "dirty": True}``; a bare hash (no tag) has no ``ahead``."""
    dirty = described.endswith("-dirty")
    text = described[: -len("-dirty")] if dirty else described
    match = re.fullmatch(r".*-(\d+)-g([0-9a-f]{4,40})", text)
    if match:
        return {"ahead": int(match.group(1)), "commit": match.group(2), "dirty": dirty}
    return {"ahead": None, "commit": text if re.fullmatch(r"[0-9a-f]{4,40}", text) else None, "dirty": dirty}


def describe(version: str, root: Optional[Path] = None, environ=os.environ) -> dict[str, Any]:
    """``{"version", "commit", "ahead", "dirty", "label"}``; ``commit`` is None on a release. ``BDNEX_COMMIT`` (set when an image is built
    from a checkout, which has no ``.git`` inside) wins over asking git."""
    info: dict[str, Any] = {"version": version, "commit": None, "ahead": None, "dirty": False}
    given = (environ.get("BDNEX_COMMIT") or "").strip()
    if given:
        info.update(commit=given[:12], ahead=1)
    else:
        found = _git_describe(root or Path(__file__).resolve().parents[2])
        if found:
            parsed = parse(found)
            if parsed["commit"] and (parsed["ahead"] or parsed["dirty"] or parsed["ahead"] is None):
                info.update(parsed)
    label = f"v{version}"
    if info["commit"]:
        label += f" · {info['commit']}" + ("+" if info["dirty"] else "")
    info["label"] = label
    return info
