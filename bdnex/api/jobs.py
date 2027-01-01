"""Jobs for the web page: the commands of the command line, run in a background thread.

A job is one of a short list of commands, with options that are checked and then given to the command by name (see
`bdnex.ui.invoke`): paths must be inside the collection or a source, queries are plain terms. The command writes to a buffer that the page reads while
it runs. Only one job runs at a time, because two writers on one library and one set of files would not end well.
"""

from __future__ import annotations

import collections
import contextlib
import importlib
import io
import itertools
import logging
import os
import re
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

MAX_LINES = 5000


class JobError(ValueError):
    """The job asked for is not allowed or its options are wrong."""


class Busy(RuntimeError):
    """Another job is running."""


from bdnex import stopping
from bdnex.api import memtrace  # noqa: E402
from bdnex.formatting import give_back_memory, malloc_in_big_blocks, mebibytes, process_memory  # noqa: E402
from bdnex.importer import textmodel  # noqa: E402  (light: the model's packages are imported only when it is loaded)
from bdnex.library.task_history import ACTIVE, TaskHistory  # noqa: E402

logger = logging.getLogger("bdnex.api.jobs")
task_logger = logging.getLogger("bdnex.task")


@dataclass
class Spec:
    label: str
    writes: bool            # changes files or the library (needs `api.allow_changes`)
    build: Callable[..., tuple[Callable, list[str]]]  # (options, settings) -> (function(out), the command line it stands for, to show)
    fields: tuple = ()      # what the page asks for: query, paths, import (its three choices), formats, older_than, update (all, check_formats, not_read_for)
    preview: bool = True    # has a preview (`-n`); else only "Run for real"
    asks: bool = False      # a real run needs the page to ask for a confirmation (it can not go ahead unasked)
    listed: bool = True     # a card on the Tasks page (else started from another view, such as the trash)
    lane: str = "library"   # which queue it waits in: "site" for what reaches the site through the page fetcher (the album list, the pages an import, a rematch or the
                            # wishlist read), "covers" for what only downloads covers, "library" for the rest (what only updates the library, and what changes the files)
    exclusive: Any = False  # acts on what the library holds (writes or moves the files, pushes to Komga, empties the library...): it must see the database in its final
                            # shape, so it waits until EVERY queue is done, those queued before it included, and nothing starts beside it. A function of
                            # the options (an import is exclusive unless it is `--database-only`)
    forever: bool = False   # cannot be taken back (deletes for good, replaces the library): an API key needs `delete:write` too for the real run


def _terms(options: dict) -> list[str]:
    terms = options.get("query") or []
    if not isinstance(terms, list) or not all(isinstance(t, str) for t in terms) or any(t.startswith("-") for t in terms):
        raise JobError("`query` must be a list of search terms")
    return terms


def _ai_kinds(options: dict) -> list[str]:
    kinds = options.get("kinds") or []
    if not set(kinds) <= {"none", "red", "orange", "cyan"}:
        raise JobError("`kinds`: none, red, orange or cyan")
    return list(kinds)


def _paths(options: dict, settings) -> list[str]:
    """Folders and files given by the page: only inside the collection or a source."""
    allowed = [str(settings.collection_path and os.path.abspath(os.path.expanduser(settings.collection_path)))]
    allowed += [source.folder for source in settings.import_.sources]
    allowed = [os.path.realpath(root) for root in allowed if root]  # through symbolic links: `collection/link -> /` leads nowhere allowed
    chosen = []
    for path in options.get("paths") or []:
        if not isinstance(path, str):
            raise JobError("`paths` must be a list of paths")
        absolute = os.path.abspath(os.path.expanduser(path))
        real = os.path.realpath(absolute)
        if not any(real == root or real.startswith(root.rstrip("/") + os.sep) for root in allowed):
            raise JobError(f"{path} is outside your collection and your import sources")
        chosen.append(absolute)
    return chosen


def _call(module: str, values: dict, command: Optional[str] = None, **given) -> tuple[Callable, list[str]]:
    """One command of ``bdnex.ui`` with its options by name: ``(run(out), what is shown)``."""
    from bdnex.ui.invoke import invocation

    return invocation(importlib.import_module(f"bdnex.ui.{module}"), values, command, **given)


def _write_command(command: str):
    def build(options: dict, settings):
        preview = bool(options.get("preview", True))
        values: dict = {"query": _terms(options), "pretend": preview}
        if not preview and not options.get("interactive"):
            values["force"] = True  # nobody to ask: the page did not offer to ask
            if command in ("write", "move", "convert") and options.get("delete_originals"):
                values["delete_originals"] = True  # the converted original goes to the trash, as the page said
        if options.get("erase_originals"):  # (also in a preview: its disk estimate then counts the originals as gone)
            values["erase_originals"] = True
        if command == "move":
            values.update(copy=bool(options.get("copy")), as_is=bool(options.get("as_is")))
        if command == "convert":
            formats = options.get("formats") or []
            if not isinstance(formats, list) or any(fmt not in ("pdf", "cbr") for fmt in formats):
                raise JobError("`formats` is a list of `pdf` and `cbr`")
            values["formats"] = formats
        return _call("write_cmd", values, command)
    return build


def _import_command(options: dict, settings):
    """`bdnex import`: the steps, how much to ask, whether files may move, and folders inside the collection or a source."""
    preview = bool(options.get("preview", True))
    steps = options.get("steps") or []
    if not isinstance(steps, list) or any(step not in ("match", "fetch") for step in steps):
        raise JobError("`steps` is a list of `match` and `fetch`")
    auto = options.get("auto") or ""
    if auto not in ("", "strong", "all"):
        raise JobError("`auto` is `strong` or `all`")
    unattended = bool(options.get("unattended"))  # the confident matches are applied, the others wait for you: nothing is asked
    if not unattended and not preview and not options.get("interactive"):
        auto = "all"  # nobody to ask: never ask
    if options.get("sources") and not settings.import_.sources:
        raise JobError("there is no import source in the configuration (`import.sources`)")
    where = options.get("files") or ""
    if where not in ("", "database_only", "no_move"):
        raise JobError("`files` is `database_only` or `no_move`")
    settled = options.get("settled") or 0
    if isinstance(settled, bool) or not isinstance(settled, (int, float)) or not 0 <= settled <= 86400:
        raise JobError("`settled` is a number of seconds, 0 to 86400")
    values = {"pretend": preview, "match": "match" in steps, "fetch": "fetch" in steps, "unattended": unattended, "auto": auto or None,
              "sources": bool(options.get("sources")),  # what is new in the configured sources, each in its own mode
              "skipped": bool(options.get("skipped")),  # only the files skipped at an earlier import, asked about again
              "database_only": where == "database_only", "no_move": where == "no_move",
              "force": bool(options.get("force")),  # redo the steps for files that are already done: a rematch
              "settled": float(settled),  # the files still being copied wait for the next run
              "paths": _paths(options, settings)}
    return _call("import_cmd", values)


def _match_again(options: dict, settings):
    """`bdnex import --force --database-only --auto=all` for the files chosen on the page: matched afresh, the unsure ones decided by their covers.
    A file you confirmed, or whose album you chose, is left out (``--force`` would match it again all the same)."""
    query = [term for term in options.get("query") or [] if isinstance(term, str) and term.strip()]
    if not query:
        raise JobError("`query` says which files (e.g. `fileid:3,7`): this never runs on the whole library")
    values = {"force": True, "database_only": True, "auto": "all", "verbose": 1}

    def run(out):
        from bdnex.library import Library, browse

        with Library.for_settings(settings, readonly=True) as lib:
            ids = [row["file_id"] for row in lib.query(query, files=True, light=True)]
            kept = browse.settled_by_you(lib, ids, settings.match.strong_threshold)
        todo = [i for i in ids if i not in kept]
        if kept:
            out.write(f"{len(kept)} file(s) left as they are: you confirmed them, or chose their album yourself.\n")
        if not todo:
            out.write("Nothing to match again.\n")
            return 0
        return _call("import_cmd", {**values, "select": ["fileid:" + ",".join(map(str, todo))]})[0](out)
    return run, _call("import_cmd", {**values, "select": query})[1]


def _simple(module: str, values: Callable[[dict, Any], dict]):
    def build(options: dict, settings):
        return _call(module, values(options, settings))
    return build


def _backup_name(options: dict) -> str:
    name = options.get("backup")
    if not isinstance(name, str) or not re.fullmatch(r"bdnex-\d{8}-\d{6}\.sqlite\.gz", name):
        raise JobError("`backup` is the name of a copy, as `GET /api/backups` lists it")
    return name


def _days(options: dict) -> Optional[int]:
    days = options.get("older_than")
    if days in (None, ""):
        return None
    if isinstance(days, bool) or not isinstance(days, int) or not 0 <= days <= 36500:
        raise JobError("`older_than` is a number of days")
    return days


def _trash_id(options: dict) -> int:
    entry = options.get("id")
    if isinstance(entry, bool) or not isinstance(entry, int) or entry < 1:
        raise JobError("`id` is the number of a trash entry")
    return entry


def _two_folders(options: dict) -> list[str]:
    """`old` and `new`: folders as text (nothing is read or moved on the disk: only the stored paths change)."""
    found = []
    for key in ("old", "new"):
        value = options.get(key)
        if not isinstance(value, str) or not value.strip() or value.startswith("-") or "\n" in value:
            raise JobError(f"`{key}` is a folder")
        found.append(value.strip())
    return found


def _batch(options: dict) -> str:
    batch = str(options.get("batch") or "last")
    if not batch[:1].isalnum() or not all(c.isalnum() or c in "-_" for c in batch):  # not a flag: `--yes`, `-n`...
        raise JobError("`batch` is a run name from `bdnex undo`, or `last`")
    return batch


def _update_values(options: dict) -> dict:
    """`bdnex update`: ``all`` reads every file (not only the changed ones: the way to check that archives are whole), ``check_formats`` limits it
    to CBZ and / or CBR (a comma is *or* in a query, and each side keeps the chosen files), ``not_read_for`` skips what was read lately
    (`2d`: a long run that was stopped goes on where it was)."""
    age = options.get("not_read_for") or ""
    if age and (not isinstance(age, str) or not re.fullmatch(r"\d{1,4}[mhd]", age)):
        raise JobError("`not_read_for` is a number and m, h or d: `30m`, `10h`, `2d`")
    terms, kinds = _terms(options), options.get("check_formats") or []
    if not isinstance(kinds, list) or any(kind not in ("cbz", "cbr") for kind in kinds):
        raise JobError("`check_formats` is a list of `cbz` and `cbr`")
    query: list[str] = []
    for index, kind in enumerate(dict.fromkeys(kinds)):
        query += ([","] if index else []) + [*terms, f"format:{kind}"]
    return {"pretend": _preview(options), "all": bool(options.get("all") or options.get("force")), "not_read_for": age or None,
            "query": query if kinds else terms}


def _preview(options: dict) -> bool:
    return bool(options.get("preview", True))


SITE_ADDRESS = re.compile(r"^https?://(?:www\.|m\.)?(?:bedetheque|bdtheque)\.com/", re.I)


def _person_id(options: dict) -> int:
    """The person an `author-read` task reads the page of: their number in the library."""
    person = options.get("person")
    if isinstance(person, bool) or not isinstance(person, int) or person < 1:
        raise JobError("`person` is the number of the person in the library (a whole number)")
    return person


def _site_id(options: dict) -> int:
    """The series of an author's page an `author-read` task reads: its number on the site."""
    series = options.get("series")
    if isinstance(series, bool) or not isinstance(series, int) or series < 1:
        raise JobError("`series` is the number of the series on the site (a whole number)")
    return series


def _album_ref(options: dict) -> str:
    """The album an `apply-album` task uses: its number at the source, or its page address."""
    album = str(options.get("album") or "").strip()
    if not album or album.startswith("-") or "\n" in album or not (album.isdigit() or SITE_ADDRESS.match(album)):
        raise JobError("`album` is the album's number or the address of its page on bedetheque.com or bdtheque.com")
    return album  # (any other address would make the server fetch it for whoever is logged in)


def _one_path(options: dict, settings) -> str:
    paths = _paths(options, settings)
    if len(paths) != 1:
        raise JobError("give exactly one path")
    return paths[0]


def _wish_covers(options: dict, settings):
    """The covers of the wished albums: a task of its own (its own queue) that goes on beside the one reading their pages, and follows it."""
    pending = options.get("_pending")
    reading = (lambda: pending("wish-fetch")) if pending else None
    return _call("wish_cmd", {"action": "covers"}, still_reading=reading)


def _komga_command(action: str):
    def build(options: dict, settings):
        values: dict = {"action": action, "query": _terms(options)}
        if action == "push":
            preview = _preview(options)
            values.update(pretend=preview, yes=not preview and not options.get("interactive"),  # nobody to ask: the page did not offer to ask
                          with_review=bool(options.get("with_review")))
        if options.get("only") not in (None, ""):
            if options["only"] not in ("books", "series"):
                raise JobError("`only` is `books` or `series`")
            values["only"] = options["only"]
        fields = options.get("fields")
        if fields:
            if not isinstance(fields, list) or not all(isinstance(f, str) and f.replace("_", "").isalnum() for f in fields):
                raise JobError("`fields` is a list of field names")
            values["fields"] = ",".join(fields)
        return _call("komga_cmd", values)
    return build


SPECS: dict[str, Spec] = {
    "check": Spec("Check the library", False, _simple("check_cmd", lambda o, s: {})),
    # `check` alone changes nothing: it is the preview of `check --fix` (the command has no -n)
    "check-fix": Spec("Check the library, removing empty series and dead records", True,
                      _simple("check_cmd", lambda o, s: {"fix": not _preview(o)})),
    # a copy of the library file (SQLite's online backup: one consistent state, checked before it is kept; nothing of the library changes): the page's menu offers it
    "backup": Spec("Back up the library now", True, _simple("backup_cmd", lambda o, s: {}), preview=False),
    # back to one of those copies: alone (every queue done, nothing beside it). The page asks before it starts the task, so the command does not (--force)
    "restore": Spec("Restore a backup of the library", True, _simple("backup_cmd", lambda o, s: {"restore": _backup_name(o), "force": True}),
                    preview=False, listed=False, exclusive=True, forever=True),
    # every match weighed against its album's page (offline): the preview lists the doubtful ones, a real run flags them for review (and settles
    # what `check --fix` settles)
    "matches": Spec("Check the matches against their album pages", True,
                    _simple("check_cmd", lambda o, s: {"matches": True, "fix": not _preview(o), "query": _terms(o)}), fields=("query",)),
    # a language model looks at the files nobody confirmed, within the switches of the `ai` section: what it links is cyan (it reads the page of an album it links)
    "review-ai": Spec("Let the AI review the matches", True,
                      _simple("review_cmd", lambda o, s: {"ai": True, "pretend": _preview(o), "dry_run": bool(o.get("dry_run")) and not _preview(o), "apply": bool(o.get("apply")), "only": _ai_kinds(o), "again": bool(o.get("again")), "query": _terms(o)}),
                      fields=("query", "again", "dry_run"), lane="site"),
    "quality": Spec("Measure how sharp the files are (dpi)", True,
                    _simple("check_cmd", lambda o, s: {"quality": True, "again": bool(o.get("again")), "query": _terms(o)}),
                    fields=("query", "again"), preview=False),
    "duplicates": Spec("Find duplicates", False, _simple("duplicates_cmd", lambda o, s: {})),
    "duplicates-covers": Spec("Compare the first pages of every file (for the duplicates page)", True,
                              _simple("duplicates_cmd", lambda o, s: {"covers": True}), preview=False, listed=False),
    # it asks and keeps the answers; what they say is done by the page, from the list you confirm (`POST /api/dupes/ai/apply`)
    "duplicates-ai": Spec("Ask the AI about the duplicates", True, _simple("duplicates_cmd", lambda o, s: {"ai": True, "again": bool(o.get("again"))}),
                          preview=False, listed=False, lane="site"),
    "init": Spec("Download the album list (init)", True, _simple("init_cmd", lambda o, s: {}), preview=False, lane="site"),
    # a file made by `bdnex export`, put next to the library under this one name (the page never names a path of the server)
    "bootstrap": Spec("Start from bootstrap.tar.gz (init --from)", True,
                      _simple("init_cmd", lambda o, s: {"from_file": str(s.library_path.parent / "bootstrap.tar.gz")}), preview=False, listed=False, exclusive=True),
    "record": Spec("Record files as they are", True,
                   _simple("import_cmd", lambda o, s: {"as_is": True, "pretend": _preview(o), "paths": _paths(o, s)}), fields=("paths",)),
    "park": Spec("Put files in the holding folder (no matching)", True,
                 _simple("import_cmd", lambda o, s: {"park": True, "pretend": _preview(o), "paths": _paths(o, s)}), fields=("paths",), exclusive=True),  # (moves or copies files)
    "clear-sources": Spec("Clear the import folders of what was copied (to the trash)", True,
                          _simple("import_cmd", lambda o, s: {"clear_sources": True, "pretend": _preview(o)}), exclusive=True),  # (the one thing that removes anything from a `copy` source)
    "import": Spec("Match and read new files (import)", True, _import_command, fields=("paths", "import"), lane="site",
                   exclusive=lambda o: (o.get("files") or "") != "database_only"),  # `--database-only` changes no comic file; any other import may move or write them
    "watch": Spec("Watch the import sources (automatic import)", True, _import_command, listed=False, lane="site", exclusive=True),  # (copies or moves what arrives)
    "reparse": Spec("Update albums from the stored pages (reparse)", True,
                    _simple("import_reparse", lambda o, s: {"pretend": _preview(o), "query": _terms(o)}), fields=("query",)),
    "series-summaries": Spec("Fill in the missing series summaries and statuses (once)", True,
                             _simple("import_reparse", lambda o, s: {"pretend": _preview(o), "summaries": True}), listed=False, exclusive=True),  # (started by the server, see `repairs`)
    "write": Spec("Write tags into the files", True, _write_command("write"), fields=("query",), exclusive=True),
    "move": Spec("Write tags and move the files into the collection", True, _write_command("move"), fields=("query",), exclusive=True),
    "convert": Spec("Convert PDFs (or CBRs) to CBZ", True, _write_command("convert"), fields=("query", "formats"), exclusive=True),
    "repair": Spec("Repair damaged archives", True, _write_command("repair"), fields=("query",), exclusive=True),
    "relocate": Spec("Tell the library your comics moved (relocate)", True,
                     _simple("relocate_cmd", lambda o, s: {"pretend": _preview(o), "folders": _two_folders(o)}), fields=("relocate",), exclusive=True),
    "undo": Spec("Take back the files a move run renamed", True,
                 _simple("undo_cmd", lambda o, s: {"batch": _batch(o), "pretend": _preview(o)}), exclusive=True),
    "relink": Spec("Find files that were moved by hand", True,
                   _simple("relocate_find", lambda o, s: {"pretend": _preview(o), "folders": _paths(o, s)}), fields=("paths",), exclusive=True),
    "trash-empty": Spec("Empty the trash (delete for good)", True,
                        _simple("trash_cmd", lambda o, s: {"empty": True, "older_than": _days(o), "pretend": _preview(o),
                                                            "yes": not _preview(o) and not o.get("interactive")}),
                        fields=("older_than",), exclusive=True, forever=True),
    "trash-restore": Spec("Restore a file from the trash", True,
                          _simple("trash_cmd", lambda o, s: {"restore": _trash_id(o), "place": bool(o.get("place")), "pretend": _preview(o)}), listed=False, exclusive=True),
    # the edition of each file by its cover (`check --editions`): the preview lists what it would choose, a real run downloads the covers of the editions that
    # are not on the disk (plain requests, so the covers queue) and records the clear ones. A file that already has an edition is never changed.
    "editions": Spec("Choose the edition of each file by its cover", True,
                     _simple("check_cmd", lambda o, s: {"editions": True, "fix": not _preview(o), "fetch": not _preview(o), "query": _terms(o)}),
                     fields=("query",), lane="covers"),
    "editions-recheck": Spec("Recheck the edition of each file by its cover", True,
                             _simple("check_cmd", lambda o, s: {"editions": True, "recheck": True, "fix": not _preview(o), "fetch": not _preview(o), "query": _terms(o)}),
                             fields=("query",), lane="covers"),
    "update": Spec("Read again the files on the disk, and check their archives (update)", True,
                   _simple("update_cmd", lambda o, s: _update_values(o)),
                   fields=("query", "update")),
    "rematch": Spec("Match one file again (rematch)", True,
                    lambda o, s: _call("import_cmd", {"match": True, "force": True, "database_only": True, "pretend": _preview(o),
                                                    "auto": None if o.get("interactive") else "strong", "paths": [_one_path(o, s)]}),
                    listed=False, lane="site"),
    "match-again": Spec("Match the chosen files again", True, _match_again, fields=("query",), preview=False, listed=False, lane="site"),
    "apply-album": Spec("Use this album for one file (import --album)", True,
                        lambda o, s: _call("import_cmd", {"album": _album_ref(o), "database_only": True, "pretend": _preview(o), "paths": [_one_path(o, s)]}),
                        listed=False, lane="site"),
    # an author's page on the site (what you lack of one author): one page, read once and kept; the author popup starts it and follows it
    "author-read": Spec("Read an author's page on the site", True, _simple("author_cmd", lambda o, s: {"id": _person_id(o), "read": True, "refresh": bool(o.get("refresh")),
                                                                                   "series": None if o.get("series") is None else _site_id(o)}),
                        preview=False, listed=False, lane="site"),
    "wish-fetch": Spec("Read the pages of the wanted albums (wish fetch)", True, _simple("wish_cmd", lambda o, s: {"action": "fetch", "no_covers": True}),
                       preview=False, listed=False, lane="site"),
    "wish-covers": Spec("Download the covers of the wanted albums (wish covers)", True, _wish_covers, preview=False, listed=False, lane="covers"),
    "komga-show": Spec("Compare the library with Komga (read only)", False, _komga_command("show"), fields=("query",)),
    "komga-push": Spec("Send the library's metadata to Komga", True, _komga_command("push"), fields=("query",), exclusive=True),
    "reset": Spec("Forget the whole library (reset)", True,
                  _simple("reset_cmd", lambda o, s: {"pretend": _preview(o)}), asks=True, exclusive=True, forever=True),
}


@dataclass
class Job:
    id: int
    command: str
    label: str
    argv: list[str]
    status: str = "running"          # queued | running | done | failed | cancelled | interrupted
    started: float = field(default_factory=time.time)
    finished: Optional[float] = None
    exit_code: Optional[int] = None
    lines: list[str] = field(default_factory=list)
    dropped: int = 0                 # lines forgotten once MAX_LINES were kept
    files: list[dict] = field(default_factory=list)  # what the command says of each file it dealt with, as data (`_Log.record_files`; an import's outcomes): the page reads this, never the text above
    thread_id: Optional[int] = None
    finishing: bool = False          # the run is over and its thread is putting things away: a cancel can no longer be let in
    interactive: bool = False        # questions are asked on the page (else the run never asks)
    lane: str = "library"            # the queue it waits in (see `Spec.lane`)
    exclusive: bool = False          # runs alone (see `Spec.exclusive`)
    question: Optional[dict] = None  # the question waiting for an answer: {id, kind, message, choices...}
    question_image: Optional[bytes] = field(default=None, repr=False)  # the picture shown with it (a PNG)
    result: Optional[dict] = None    # what an operation (see `JobManager.submit`) returned, for the page that queued it
    _answer: Optional[dict] = field(default=None, repr=False)
    _answered: threading.Event = field(default_factory=threading.Event, repr=False)
    _question_ids: Any = field(default_factory=lambda: itertools.count(1), repr=False)

    def ask(self, question: dict, image: Optional[bytes] = None) -> dict:
        """Called by the job's own thread: put ``question`` on the job and wait until the page answers it.
        Cancelling the job raises ``KeyboardInterrupt`` here (the wait wakes up twice a second to let it in)."""
        self._answered.clear()
        self._answer = None
        self.question_image = image
        self.question = {"id": next(self._question_ids), "image": bool(image), **question}
        try:
            while not self._answered.wait(0.5):
                if stopping.asked():  # cancelled while a file waits for an answer: no answer will come
                    raise KeyboardInterrupt
            return self._answer or {}
        finally:
            self.question = None
            self.question_image = None

    def answer(self, question_id: int, answer: dict) -> bool:
        """The page's answer to the question with this id; ``False`` when it is not the question being asked."""
        current = self.question
        if current is None or current["id"] != question_id or self._answered.is_set():
            return False
        count = len(current.get("choices") or [])
        picked = answer.get("choices") or []
        if current["kind"] == "select" and not (answer.get("choice") is not None and 0 <= answer["choice"] < count):
            raise JobError("pick one of the answers offered")
        if current["kind"] == "search" and answer.get("choice") is not None and not 0 <= answer["choice"] < count:
            raise JobError("pick one of the answers offered")
        if current["kind"] == "checkbox" and not all(0 <= i < count for i in picked):
            raise JobError("pick among the answers offered")
        if len(answer.get("text") or "") > 2000:
            raise JobError("the text is too long")
        self._answer = answer
        self._answered.set()
        return True

    def public(self, after: int = 0) -> dict[str, Any]:
        return {"id": self.id, "command": self.command, "label": self.label, "status": self.status,
                "started": self.started, "finished": self.finished, "exit_code": self.exit_code,
                "arguments": self.argv, "lines": self.lines[max(0, after - self.dropped):],
                "next": self.dropped + len(self.lines), "interactive": self.interactive, "question": self.question, "result": self.result}


class _Log(io.TextIOBase):
    """What the command writes becomes lines of the job (a carriage return, as a progress bar draws, replaces the line)."""

    def __init__(self, job: Job, lock: threading.Lock):
        self.job, self.lock, self._partial = job, lock, ""


    def isatty(self) -> bool:
        return False

    def record_files(self, items: list[dict]) -> None:
        """A command that knows what became of each file says it here, as data (``name``, ``outcome``, ``score``, ``why``, ``album``): the page's list of a run
        reads these, not the lines the command printed for a person."""
        with self.lock:
            self.job.files = list(items)

    def write(self, text: str) -> int:
        with self.lock:
            buffer = self._partial + text
            *complete, self._partial = buffer.replace("\r\n", "\n").split("\n")
            for line in complete:
                self._add(line.split("\r")[-1])
        return len(text)

    def flush(self) -> None:
        with self.lock:
            if self._partial:
                self._add(self._partial.split("\r")[-1])
                self._partial = ""

    def _add(self, line: str) -> None:
        if line.strip():
            task_logger.info("#%s %s", self.job.id, line)  # `docker logs` shows what each task says, as the page's Tasks card does
        self.job.lines.append(line)
        if len(self.job.lines) > MAX_LINES:
            del self.job.lines[0]
            self.job.dropped += 1


LANES = ("site", "covers", "library")  # three queues that run side by side, one job at a time in each: what reaches the site through the page fetcher, what only
                                       # downloads covers (a plain request: it uses no endpoint), and the rest (what updates the library, what changes the files).
                                       # A job that may change comic files is exclusive: it waits until every lane is idle, and nothing starts beside it
KEEP_FINISHED = 60   # finished runs also kept in memory (each holds up to MAX_LINES lines of output); older ones are read from the task history
CLEAN_EVERY = 24 * 3600  # how often runs older than `api.keep_tasks_days` are removed from the history


class JobManager:
    def __init__(self, settings, store: Optional[Path] = None):
        self.settings = settings
        self.after: dict[str, Callable[[Job], None]] = {}  # command -> what to do when one of its runs is over (not when it was cancelled)
        self.jobs: dict[int, Job] = {}
        self._lock = threading.Lock()      # protects the logs and the table of jobs
        self._running = {lane: threading.Lock() for lane in LANES}   # one job at a time in each lane (two queues that do not wait for each other)
        self._queues: dict[str, collections.deque] = {lane: collections.deque() for lane in LANES}  # (job, function) waiting for the lane's slot, first in first out
        self._qlock = threading.Lock()
        self._path = store or Path(str(settings.library_path) + ".tasks.sqlite")  # beside the library (a volume in Docker)
        self._cleaned = 0.0
        self.history: Optional[TaskHistory] = None
        self._load()
        self._ids = itertools.count(self._last_id + 1)

    def _load(self) -> None:
        """The earlier runs, so that the list survives a restart. A run that was going when the server stopped did not
        finish: it says so (what it did stays done; run it again to continue)."""
        self._last_id = 0
        try:
            self.history = TaskHistory(self._path)
            self._clean_if_due()
            for record in self.history.unfinished():
                job = self._job_of(record)
                if job.status == "running":
                    job.status, job.finished = "interrupted", job.finished or time.time()
                    job.lines.append("(the server stopped while this was running: run it again to continue)")
                else:  # its turn never came: nothing of it was done
                    job.status, job.finished = "cancelled", time.time()
                    job.lines.append("(the server stopped before this started: ask again)")
                self._save(job)
            for record in reversed(self.history.page(limit=KEEP_FINISHED)):
                self.jobs[record["id"]] = self._job_of(self.history.get(record["id"]))
            self._last_id = self.history.last_id()
        except (sqlite3.Error, OSError, ValueError) as err:
            logger.warning("the task history %s cannot be used (%s): this run's tasks are only kept until the server stops", self._path, err)
            self.history = None

    @staticmethod
    def _job_of(record: dict) -> Job:
        return Job(record["id"], record["command"], record["label"], record["argv"], status=record["status"],
                   started=record["started"], finished=record["finished"], exit_code=record["exit_code"], lines=record["lines"], files=record.get("files") or [])

    def _save(self, job: Job) -> None:
        if self.history is None:
            return
        try:
            with self._lock:
                record = {"id": job.id, "command": job.command, "label": job.label, "argv": job.argv, "status": job.status,
                          "started": job.started, "finished": job.finished, "exit_code": job.exit_code, "lines": list(job.lines), "files": list(job.files)}
            self.history.save(record)
        except (sqlite3.Error, OSError):
            pass  # the history is a convenience: never a reason for a job to fail

    def _clean_if_due(self) -> None:
        """Remove the runs older than ``api.keep_tasks_days``: at the start of the server, then once a day."""
        now = time.time()
        if self.history is None or now - self._cleaned < CLEAN_EVERY:
            return
        self._cleaned = now
        before = now - self.settings.api.keep_tasks_days * 86400
        try:
            self.history.forget_before(before)
        except (sqlite3.Error, OSError):
            return
        with self._lock:
            for job in [j for j in self.jobs.values() if j.status not in ACTIVE and (j.finished or now) < before]:
                del self.jobs[job.id]

    def page(self, before: Optional[int] = None, limit: int = 50) -> tuple[list[Job], bool]:
        """The list of runs, newest first, a page at a time: ``(jobs, whether older ones are left)``. The first page
        (``before`` is ``None``) also holds every run that is going or waiting."""
        self._clean_if_due()
        with self._lock:
            memory = dict(self.jobs)
        finished = {j.id: j for j in memory.values() if j.status not in ACTIVE and (before is None or j.id < before)}
        if self.history is not None:
            try:
                for record in self.history.page(before, limit + 1):
                    finished.setdefault(record["id"], self._job_of(record))
            except (sqlite3.Error, OSError, ValueError):
                pass  # what is in memory is still listed
        ordered = sorted(finished.values(), key=lambda j: -j.id)
        active = [j for j in memory.values() if j.status in ACTIVE] if before is None else []
        return sorted([*active, *ordered[:limit]], key=lambda j: -j.id), len(ordered) > limit

    def waiting(self) -> Optional[dict]:
        """The job that waits for an answer, with its question, or ``None``."""
        for job in self.jobs.values():
            question = job.question
            if job.status == "running" and question:
                return {"job": job.id, "question": question["id"], "message": question["message"]}
        return None

    def start(self, command: str, options: Optional[dict] = None, allow_changes: bool = False, queue: bool = False) -> Job:
        """Start a job. When another one runs: ``Busy`` is raised, or with ``queue=True`` the job waits its turn (status ``queued``) and
        starts by itself when the ones before it are over."""
        spec = SPECS.get(command)
        if spec is None:
            raise JobError(f"unknown job {command!r}; the jobs are: {', '.join(SPECS)}")
        options = options or {}
        preview = bool(options.get("preview", True))
        if preview and not spec.preview:
            raise JobError(f"{command!r} has no preview: run it for real")
        if not preview and spec.asks and not options.get("interactive"):
            raise JobError(f"{command!r} asks you to confirm: it must be run where it can ask you (the page does; it never runs unasked)")
        if spec.writes and not preview and not allow_changes:
            raise PermissionError("changes are disabled: set `api.allow_changes: true` in the configuration")
        function, argv = spec.build({**options, "_pending": self.pending}, self.settings)  # (`_pending`: for a task that follows another, see `wish-covers`)
        interactive = bool(options.get("interactive")) and not preview and spec.writes
        exclusive = bool(spec.exclusive(options) if callable(spec.exclusive) else spec.exclusive) and not preview  # a preview changes nothing
        if queue:
            return self._enqueue(Job(0, command, spec.label, argv, interactive=interactive, lane=spec.lane, exclusive=exclusive), function)
        job = Job(0, command, spec.label, argv, interactive=interactive, lane=spec.lane, exclusive=exclusive)
        with self._qlock:
            if not self._can_start(job) or not self._running[job.lane].acquire(blocking=False):
                raise Busy("another job is running: wait for it to finish, or cancel it")
            with self._lock:
                job.id = next(self._ids)
                job.status, job.started = "running", time.time()
                self.jobs[job.id] = job
        self._save(job)
        threading.Thread(target=self._run, args=(job, function), daemon=True, name=f"bdnex-job-{job.id}").start()
        return job

    def submit(self, label: str, work: Callable[[Any], Optional[dict]]) -> Job:
        """Queue a piece of work that is not a command (linking the files you chose, confirming the ticked ones): it runs in a job's slot, after
        the ones before it, so it never meets a task that writes the library. ``work(log)`` may return a dict: it becomes ``job.result``."""
        job = Job(0, "operation", label, [])

        def function(log):
            job.result = work(log)
            return 0
        return self._enqueue(job, function)

    def _enqueue(self, job: Job, function: Callable) -> Job:
        with self._lock:
            job.id = next(self._ids)
            job.status = "queued"
            self.jobs[job.id] = job
        with self._qlock:
            self._queues[job.lane].append((job, function))
        self._save(job)
        self._dispatch()
        return job

    def _can_start(self, job: Job) -> bool:
        """Whether the job may start now (called with the queue lock held). A job that acts on what the library holds (``exclusive``) starts only when no
        other lane runs anything and nothing was queued in another lane before it: the database is then as the earlier work left it. And nothing starts
        beside it, nor ahead of it when it was queued first (so a stream of other jobs cannot put it off for ever)."""
        mine = job.id or float("inf")  # (a job started directly has no number yet: it is the newest)
        others = [other for other in self.jobs.values() if other.lane != job.lane]
        if any(other.status == "running" and (job.exclusive or other.exclusive) for other in others):
            return False
        if job.exclusive and any(other.status == "queued" and other.id < mine for other in others):
            return False  # work queued before it in another lane goes first
        return not any(other.status == "queued" and other.exclusive and other.id < mine for other in others)

    def _dispatch(self, lane: Optional[str] = None) -> None:
        """Start the first job of each queue whose slot is free and that may start (called when something is queued and whenever a job ends: a job that
        ends can free the other lanes too)."""
        with self._qlock:
            for queue in self._queues.values():
                while queue and queue[0][0].status != "queued":  # cancelled while it waited
                    queue.popleft()
            for name, queue in self._queues.items():
                if not queue:
                    continue
                job, function = queue[0]
                if not self._can_start(job) or not self._running[name].acquire(blocking=False):
                    continue
                queue.popleft()
                job.status, job.started = "running", time.time()
                self._save(job)  # (so a restart knows it had started: what it did stays done)
                threading.Thread(target=self._run, args=(job, function), daemon=True, name=f"bdnex-job-{job.id}").start()

    def pending(self, command: str) -> bool:
        """Whether a job of this command is queued or running."""
        return any(job.command == command and job.status in ("queued", "running") for job in self.jobs.values())

    def queued(self, lane: Optional[str] = "library") -> int:
        """Jobs a change of the library has to wait behind: those queued in the library lane, and those that run alone; ``lane=None``: every queued job."""
        return sum(1 for job in self.jobs.values() if job.status == "queued" and (lane is None or job.lane == lane or job.exclusive))

    def _run(self, job: Job, function: Callable) -> None:
        log = _Log(job, self._lock)
        job.thread_id = threading.get_ident()
        logger.warning("task started: #%s %s (server memory %s)", job.id, job.label, process_memory() or "?")  # a warning only so that `docker logs` shows it by default: a hang is often a long task
        status = "failed"
        try:
            from bdnex.ui import prompts

            if job.interactive:
                from bdnex.api.webprompter import WebPrompter

                factory = lambda **kw: WebPrompter(job.ask, **kw)  # noqa: E731
            else:
                factory = None
            with contextlib.redirect_stderr(log), contextlib.redirect_stdout(log), prompts.use_prompter(factory):
                try:
                    code = function(log)
                except SystemExit as stop:  # argparse said no
                    code = stop.code if isinstance(stop.code, int) else 2
            job.exit_code = code or 0
            status = "done" if not job.exit_code else "failed"
            if job.command in self.after:  # (what it queues waits for this job's end: they share a lane)
                try:
                    self.after[job.command](job)
                except Exception:  # the job itself went well
                    logger.exception("what follows the task #%s could not be started", job.id)
        except KeyboardInterrupt:
            status = "cancelled"
        except Exception as err:  # the job failed; the page shows why
            log.write(f"error: {err}\n")
        finally:
            self._finish(job, log, status)

    def _forget_old(self) -> None:
        """Keep the last :data:`KEEP_FINISHED` finished runs: a server up for days held the output of every task it ever ran (5,000 lines for a chatty one)."""
        with self._lock:
            finished = sorted((j for j in self.jobs.values() if j.status not in ("running", "queued")), key=lambda j: j.id)
            for old in finished[:-KEEP_FINISHED]:
                del self.jobs[old.id]

    def _release_the_model(self) -> None:
        """The language model of the matcher goes when the last task is over, whether it worked or not. Not while another one runs or waits: it may
        be using it, and would read it again at its next file."""
        if not any(job.status in ("running", "queued") for job in list(self.jobs.values())) and textmodel.release():
            logger.info("the language model was let go (the next import reads it again)")

    def _finish(self, job: Job, log, status: str) -> None:
        """Put away a run that is over. A cancel injects ``KeyboardInterrupt`` into the job's thread at any moment: one sent just as the
        run ended could land in here and leave the slot taken (every later job "busy") or the status at "running" for ever. So no
        cancel is let in from now on, and one already on its way is swallowed and the work redone (each step can be done twice)."""
        with self._lock:
            job.finishing = True
        released = False
        for _ in range(3):
            try:
                log.flush()
                job.finished = job.finished or time.time()
                if not released:
                    released = True
                    # The slot is freed *before* the status says the job is over: whoever sees "done" can start the next job at
                    # once (the other order made that request fail with "another job is running" on a slow machine).
                    with contextlib.suppress(RuntimeError):  # already released by a first try that was cut short
                        self._running[job.lane].release()
                job.status = status
                before = process_memory() or "?"
                self._release_the_model()  # (before the memory is handed back to the system: it is most of what a task leaves)
                kept, in_use, blocks = give_back_memory()
                big, big_blocks = malloc_in_big_blocks()
                logger.warning("task %s: #%s %s (%.0f s, server memory %s, %s after giving back what is free, %s malloc in use, %s of it in %s big blocks, %s Python blocks)",
                               status, job.id, job.label, (job.finished or time.time()) - (job.started or job.finished or time.time()), before,
                               mebibytes(kept) if kept else "?", mebibytes(in_use) if in_use else "?", mebibytes(big) if in_use else "?", f"{big_blocks:,}", f"{blocks:,}")
                memtrace.report(f"task #{job.id}")
                self._save(job)
                self._forget_old()
                self._clean_if_due()
                self._dispatch()  # the next ones in the queues start now
                return
            except KeyboardInterrupt:
                continue

    def get(self, job_id: int) -> Optional[Job]:
        job = self.jobs.get(job_id)
        if job is not None or self.history is None:
            return job
        try:
            record = self.history.get(job_id)
        except (sqlite3.Error, OSError, ValueError):
            return None
        return None if record is None else self._job_of(record)

    def all(self) -> list[Job]:
        """The runs in memory (those going or waiting, and the latest finished ones), newest first. See :meth:`page` for all."""
        return sorted(self.jobs.values(), key=lambda job: -job.id)

    def answer(self, job_id: int, question_id: int, answer: dict) -> bool:
        job = self.jobs.get(job_id)
        return bool(job and job.answer(question_id, answer))

    def cancel(self, job_id: int) -> bool:
        """Ask a running job to stop, as Ctrl-C would. What it already did stays done."""
        job = self.jobs.get(job_id)
        if job is not None and job.status == "queued":  # not started: leave the queue
            with self._qlock:
                if job.status == "queued":
                    job.status, job.finished = "cancelled", time.time()
                    job.lines.append("(cancelled before it started)")
                    self._save(job)
                    return True
        if job is None or job.status != "running" or job.thread_id is None:
            return False
        with self._lock:  # not once the run is over: the exception would land in its clean-up
            if job.finishing:
                return False
            job.lines.append("(cancel asked: a file that is half done is finished first)")
            stopping.interrupt(job.thread_id)
        return True

    def busy(self, lane: Optional[str] = "library") -> bool:
        """A job runs that a change of the library must not meet: one of the library lane, or one that runs alone. A task that only reads pages from the
        site does not count (the change and the read go on side by side). ``lane=None``: any job."""
        return any(job.status == "running" and (lane is None or job.lane == lane or job.exclusive) for job in self.jobs.values())


def progress_of(job) -> str:
    """``12/38``: how far a task is, from the lines it wrote ("" when it counts nothing): ``[12/38] name`` when a file is done (in file
    order) and ``… 14 of 38 file(s) done`` (the real count, when files are worked on side by side). The page shows it as a bar."""
    seen = []
    for line in job.lines:
        found = re.match(r"\s*(?:\[(\d+)/(\d+)\]|\u2026 (\d+) of (\d+) file\(s\) done)", line)
        if found:
            seen.append((int(found.group(1) or found.group(3)), int(found.group(2) or found.group(4))))
    if not seen:
        return ""
    total = seen[-1][1]  # the count of the last line, and the furthest any line of that count got (the two kinds come in either order)
    return f"{max(n for n, t in seen if t == total)}/{total}"
