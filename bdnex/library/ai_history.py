"""What the AI decided on each file, and why (``bdnex review --ai``), in a small database of its own beside the library (``<library>.ai-history.sqlite``).

It is there to improve the search: :func:`export` puts beside each decision what **you** made of the file since (confirmed, given another album, unlinked), so
your review is the answer key and there is nothing to fill in. Like the history of the tasks it is not in the library: it needs no upgrade of it, writing it never gets
in the way of the library file, and it can be deleted at any time. No picture, no path of the disk and no key is in it: names of files (with their folder's name) and of albums are.
"""

from __future__ import annotations

import contextlib
import json
import logging
import sqlite3
import time
import zlib
from pathlib import Path
from typing import Any, Iterator, Optional

logger = logging.getLogger(__name__)

ALBUMS = 10  # albums kept of those that were looked at, the likeliest first
WRONG, MISSED, RIGHT, NONE, WAITING, GONE = "wrong", "missed", "right", "no album", "not reviewed", "gone"
VERDICTS = {  # in the order of the export: what there is to learn from comes first
    WRONG: "you gave the file another album than the AI's, or took it away (or confirmed one it doubted)",
    MISSED: "the AI found nothing, and you found the album",
    RIGHT: "you confirmed the album the AI found (or changed one it doubted)",
    NONE: "the AI found nothing, and you left the file without an album",
    WAITING: "you did not look at the file yet",
    GONE: "the file is not in the library any more",
}


def path_for(settings) -> Path:
    return Path(str(settings.library_path) + ".ai-history.sqlite")


class AiHistory:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        with self._open() as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS decisions (id INTEGER PRIMARY KEY, at REAL NOT NULL, file_id INTEGER, name TEXT NOT NULL, run TEXT NOT NULL, "
                         "outcome TEXT NOT NULL, answer BLOB NOT NULL)")

    @contextlib.contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=10)
        try:
            with conn:  # commit, or roll back on an error
                yield conn
        finally:
            conn.close()

    def add(self, file_id: Optional[int], name: str, run: str, outcome: str, answer: dict[str, Any]) -> None:
        """``run``: ``dry``, ``real`` or ``apply``. ``file_id``: the file's number in the library, which stays when it is moved or renamed."""
        with self._open() as conn:
            conn.execute("INSERT INTO decisions (at, file_id, name, run, outcome, answer) VALUES (?, ?, ?, ?, ?, ?)",
                         (time.time(), file_id, name, run, outcome, zlib.compress(json.dumps(answer, ensure_ascii=False).encode("utf-8"))))

    def last(self) -> list[dict[str, Any]]:
        """The last decision on each file, the oldest first."""
        with self._open() as conn:
            rows = conn.execute("SELECT at, file_id, name, run, outcome, answer FROM decisions WHERE id IN "
                                "(SELECT MAX(id) FROM decisions GROUP BY COALESCE(CAST(file_id AS TEXT), name)) ORDER BY id").fetchall()
        return [{"at": at, "file_id": file_id, "name": name, "run": run, "outcome": outcome, **json.loads(zlib.decompress(answer).decode("utf-8"))}
                for at, file_id, name, run, outcome, answer in rows]


def note(settings, *decision) -> None:
    """:meth:`AiHistory.add`, as a help: a history that cannot be written never stops a run that is being paid for."""
    try:
        AiHistory(path_for(settings)).add(*decision)
    except (sqlite3.Error, OSError) as err:
        logger.warning(f"The decision of the AI is not noted ({err}).")


def verdict(library, source: str, decision: dict[str, Any]) -> tuple[str, Optional[dict[str, Any]]]:
    """What you made of the file since the AI looked at it, and the album you gave it when it is not the AI's."""
    row = library.file_by_id(decision["file_id"]) if decision["file_id"] is not None else None
    if row is None or row["added"] != decision.get("added"):  # (the number of a file that was removed may be given to a new one)
        return GONE, None
    mark = library.attrs_of("file", row["id"]).get("checked")
    album = library.get_album(row["album_id"]) if row.get("album_id") is not None else None
    now = album["source_id"] if album and album["source"] == source else None
    chosen = (decision.get("choice") or {}).get("id")
    yours = {"id": now, "title": album.get("title"), "series": album.get("series"), "volume": album.get("volume"), "url": album.get("url")} if album else None
    if "wrong" in decision:  # it was only asked whether the (cyan) album is the file's
        if mark in (None, "unlink") and now == decision["before"]:
            return WAITING, None
        same = now == decision["before"]
        return (RIGHT if same != decision["wrong"] else WRONG), None if same else yours
    if chosen is None:
        if mark in (None, "unlink"):
            return WAITING, None
        return (MISSED, yours) if album else (NONE, None)
    if album is not None and now == chosen:
        return (RIGHT if mark not in (None, "unlink") else WAITING), None
    linked = decision["run"] != "dry" and decision["outcome"] in ("linked", "kept")  # (it had the AI's album, and has it no more: somebody changed it)
    return (WRONG, yours) if linked or mark is not None else (WAITING, None)


def bdnex_version() -> str:
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("bdnex")
    except PackageNotFoundError:
        return "unknown"


def export(settings) -> dict[str, Any]:
    """Everything a later session needs to improve the search, in one object. Only reads the library."""
    from bdnex.importer import ai
    from bdnex.library import Library

    path, files = path_for(settings), []
    decisions = AiHistory(path).last() if path.exists() else []  # (looking must not make the file)
    if decisions:
        with Library.for_settings(settings, readonly=True) as library:
            for decision in decisions:
                said, yours = verdict(library, settings.source, decision)
                shown = {album["id"] for album in decision.get("albums") or []}
                files.append({**decision, "verdict": said, **({"your_album": yours, "it_was_shown": yours["id"] in shown} if yours else {})})
    order = list(VERDICTS)
    files.sort(key=lambda f: order.index(f["verdict"]))
    return {"holds": "names of files (with their folder's name) and of albums, what the AI answered and what you made of it; no path, no picture, no key",
            "bdnex": bdnex_version(), "verdicts": VERDICTS, "count": {name: sum(f["verdict"] == name for f in files) for name in order},
            "settings": {"allowed": [key for key, _ in ai.ACTIONS if getattr(settings.ai, key)], "hints": settings.ai.hints,
                         "strong_threshold": settings.match.strong_threshold, "medium_threshold": settings.match.medium_threshold,
                         "cover_vote_import_min": settings.match.cover_vote_import_min},
            "files": files}
