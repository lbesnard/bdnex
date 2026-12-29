"""Write library metadata into files, convert them to CBZ and organise them on disk.

Modes (like ``beet import`` / ``beet move``):

* ``write``: update ``ComicInfo.xml`` where the file is (CBR/PDF become a CBZ next to the original),
* ``move``:  write, then rename into the library tree from the ``paths`` templates,
* ``copy``:  as ``move`` but the source is left untouched; the *copy* is what the database tracks.

Every new archive is built in a temporary file, verified (page count and bytes), and only then
put in place; the checksum stored in the database is refreshed.
"""

from __future__ import annotations

import datetime
import errno
import logging
import multiprocessing
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional, Protocol

from bdnex import stopping
from bdnex import fileops, trash
from bdnex.organizer import space
from bdnex.config import Settings
from bdnex.fileops import free_space
from bdnex.formatting import human_size
from bdnex.library import Library, editions
from bdnex.library.database import analyse_file
from bdnex.organizer import archive, comicinfo, families, template
from bdnex.versions import compare, facts_of

logger = logging.getLogger(__name__)

WRITE, MOVE, COPY = "write", "move", "copy"
WRITTEN, MOVED, COPIED, UNCHANGED, SKIPPED, FAILED, PRETEND, REPAIRED = (
    "written", "moved", "copied", "unchanged", "skipped", "failed", "pretend", "repaired")
ROOM_FACTOR = 1.25  # the new archive is expected to take at most this much of the original's size
MIN_SIZE_CHANGE = 1024 * 1024  # a difference under 1 MiB is never worth a question (tags on a tiny file)

# template fields that can be saved back to the database when typed at a prompt
ALBUM_COLUMNS = {"title", "year", "language", "isbn", "publisher"}
CREDIT_ROLES = {"authors": "Writer", "writer": "Writer", "penciller": "Penciller", "colorist": "Colorist"}


class Prompter(Protocol):
    def conflict(self, path: str, diff_lines: list[str]) -> str:
        """The file's ComicInfo.xml differs from the database: ``database``, ``database_all`` (this one and every
        later one of the run), ``file``, ``fields`` or ``skip``."""

    def confirm(self, message: str) -> bool: ...

    def ask_value(self, field: str, label: str) -> Optional[str]:
        """Value for an empty template field (None/empty = skip the file)."""

    def collision(self, dest: str) -> str:
        """The destination exists: ``skip``, ``keep_both`` or ``replace``."""

    def corrupted_action(self, path: str, problems: list[str], can_move: bool) -> str:
        """A damaged archive could not be repaired: ``leave`` it as it is, or ``move`` it as is."""

    def resolve_fields(self, path: str, changes: list, file_fields: dict[str, str],
                       db_fields: dict[str, str]) -> Optional[dict[str, str]]:
        """Decide field by field: ``{field: final value}`` for the differing fields, ``None`` to skip the file."""

    def size_action(self, path: str, before: int, after: int, tolerance: float, drawn: int = 0) -> str:
        """The new archive is much bigger or smaller than the original: ``accept`` it or ``refuse`` it.
        ``drawn`` is how many PDF pages had to be drawn (they are not exact copies of the PDF's pictures)."""


class WriteAborted(RuntimeError):
    """The user chose to stop the run: what is done stays done, the remaining files are not touched."""


class SizeChanged(archive.ArchiveError):
    """The new archive does not have about the size of the original."""

    def __init__(self, before: int, after: int, drawn: int = 0):
        super().__init__(f"{human_size(before)} became {human_size(after)}")
        self.before, self.after, self.drawn = before, after, drawn


@dataclass
class FileResult:
    path: str
    outcome: str
    dest: Optional[str] = None
    note: str = ""
    seconds: float = 0.0  # how long the file took
    cost: Optional[space.Cost] = None  # a preview: the disk room it would take (see ``bdnex.organizer.space``)
    damaged: bool = False  # the file failed because its archive is damaged: the library is told (``files.corrupted``)


NUMBERED = re.compile(r"(?: \(\d+\))+$")  # what `trash.unique` adds to a name that is taken


def album_id_of(row: dict[str, Any]) -> Optional[int]:
    """Album id of a file row. ``ls --files`` rows carry it as ``id`` (the file is ``file_id``);
    ``Library.get_file`` rows carry it as ``album_id`` (and ``id`` is the file)."""
    return row["id"] if "file_id" in row else row.get("album_id")


class Deferred(Exception):
    """A decision is needed from the user: the file is done in the main process, where the questions are asked."""


class _Deferring:
    """Stands in for the prompter in a worker process: any question means "ask in the main process"."""

    def __getattr__(self, name):
        def ask(*args, **kwargs):
            raise Deferred(name)
        return ask


_WORKER: Optional["Organizer"] = None  # the organizer of this worker process (see :func:`_init_worker`)
_STATE = None  # shared memory, one byte per file: 0 waiting, 1 being worked on, 2 done (set before the workers are forked)


def _init_worker(settings, force: bool, batch: str) -> None:
    global _WORKER
    try:
        os.nice(WORKER_NICE)  # (its subprocesses, `unrar` among them, inherit it)
    except OSError:
        pass
    library = Library.for_settings(settings)  # its own connection: a connection is not shared with a forked process
    _WORKER = Organizer(library, settings, prompter=None if force else _Deferring(), force=force)
    _WORKER.batch = batch


def _failure(row, err, repair: bool = False) -> "FileResult":
    """A failed file's result. A damaged archive is expected: say so in one line, no traceback over the bar."""
    note = str(err)
    if isinstance(err, (archive.ArchiveError, OSError)):
        logger.debug(f"{row['path']} failed", exc_info=True)
        if isinstance(err, archive.ArchiveError) and not repair:
            note += " (`bdnex repair` rebuilds a file from its readable pages)"
    else:
        logger.exception(f"{row['path']} failed")
    return FileResult(row["path"], FAILED, note=note, damaged=isinstance(err, archive.ArchiveDamaged))


def _work(task):
    """One file in a worker: its result, or ``None`` when the main process has to do it (a question, an abort)."""
    index, row, mode, repair = task
    _STATE[index] = 1
    try:
        return _WORKER.repair(row) if repair else _WORKER.process(row, mode)
    except (Deferred, WriteAborted):
        return None
    except Exception as err:
        return _failure(row, err, repair)
    finally:
        _STATE[index] = 2


ARCHIVE_COPIES = 3  # an archive is read whole, a RAR is unpacked beside it, and the new one is built: about this many times its size in memory per worker
WORKER_NICE = 10    # workers run below your other programs: converting a big archive is all CPU and disk, and must not freeze the machine


def auto_workers(rows: Optional[list[dict[str, Any]]] = None) -> int:
    """How many files are worked on at once when nothing says: the cores less one, at most 4, and no more than the free memory allows when ``rows`` are
    given (a file is held whole in memory: four workers on 350 MB archives are over a GB each with the unpacking, and a machine that swaps is a machine
    that does not answer). A number you set (``write.workers``, ``--workers``) is used as it is."""
    workers = max(1, min(4, (os.cpu_count() or 2) - 1))
    biggest = max((row.get("size") or 0 for row in rows or ()), default=0)
    if workers > 1 and biggest:
        from bdnex.parallel import workers_for

        workers = max(1, min(workers, workers_for(0, biggest, ARCHIVE_COPIES)))
    return workers


class Organizer:
    def __init__(self, library: Library, settings: Settings, prompter: Optional[Prompter] = None,
                 pretend: bool = False, force: bool = False, as_is: bool = False, erase_originals: bool = False):
        self.library = library
        self.settings = settings
        self.prompter = prompter
        self.aborted_at: Optional[str] = None  # the file being handled when the user aborted
        self.pretend = pretend
        self.force = force
        self.as_is = as_is  # `move --as-is`: files are only put in place, byte for byte: no tags, no conversion, nothing rebuilt
        # the original of a converted file (and the copy kept of a damaged file repaired in place) is deleted as soon as the new file has been checked,
        # not sent to the trash: the disk never holds both for more than one file at a time. There is no taking it back.
        self.erase_originals = erase_originals
        self.batch = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")  # what `bdnex undo` takes back together
        self.on_stage: Optional[Callable[[str, str], None]] = None  # (file, what is happening), for a live display
        self._current = ""
        self._database_wins = False  # "database wins for the rest of the queue" was answered

    # ------------------------------------------------------------------ run
    def run(self, rows: list[dict[str, Any]], mode: str, progress=None, on_result=None, workers: int = 1,
            on_busy=None, repair: bool = False, on_count=None) -> list[FileResult]:
        """Process the files in order. ``progress(text)`` is told which file starts, ``on_result(number, total, result)``
        gets each result as soon as it is known (so a long run shows what it does, not only at the end).

        With ``workers`` > 1 files that need no answer from you are worked on in several processes at once, and
        ``on_busy(names)`` is told, about twice a second, which ones are being worked on. A file that needs a decision
        (a conflict, a name clash, a missing value, a size change) is done here, in order, with the real questions.
        ``on_count(done, total)`` is told as often how many the workers have finished (the results come in order, so a slow first
        file hides the others that are done: this is the real count, for a progress bar)."""
        if mode != WRITE and not repair and not self.pretend:
            rows = self._settle_spares(rows)
        if workers > 1 and len(rows) > 1 and not self.pretend and "fork" in multiprocessing.get_all_start_methods():
            return self._run_parallel(rows, mode, progress, on_result, workers, on_busy, repair, on_count)
        results = []
        for number, row in enumerate(rows, start=1):
            if progress:
                progress(f"[{number}/{len(rows)}] {os.path.basename(row['path'])}")
            with stopping.finish_first():  # a cancel waits for this file: its archive, the library and the trash change together
                try:
                    result = self.repair(row) if repair else self.process(row, mode)
                except WriteAborted:
                    self.aborted_at = row["path"]
                    break
                except Exception as err:  # one file must not stop the batch
                    result = _failure(row, err, repair)
                self._record(number, rows, result, results, on_result)
        return results

    def _record(self, number: int, rows, result: FileResult, results: list[FileResult], on_result) -> None:
        results.append(result)
        self._note_written(rows[number - 1], result)
        if on_result:
            on_result(number, len(rows), result)

    def _settle_spares(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Before files are moved: an album whose files are all marked spare gets its main file back (``Library.settle_spare``), so that one of them
        goes to the album's place and stops being called a spare version. Returns the rows as the library now has them."""
        with self.library.conn:
            promoted = {path for album in {album_id_of(row) for row in rows} if (path := self.library.settle_spare(album))}
        return [{**row, "spare": 0} if row["path"] in promoted else row for row in rows]

    def _note_written(self, row: dict[str, Any], result: FileResult) -> None:
        """The file's tags are now what the library says: remembered (``files.written_at``), so the Library can list the files whose album changed since.
        Only a file that really has its tags (written, or found already up to date), never a preview (its outcome is another), a copy or a file
        moved as it is. A file that failed because its archive is damaged is marked so (a file read before the check that reads every page back
        was never marked: the Library, the Duplicates and the health check would not say it)."""
        if result.damaged and not self.pretend:
            try:
                self.library.mark_corrupted(row["path"])
            except Exception as err:  # (a help: the failure is reported either way)
                logger.debug("could not mark %s as damaged: %s", result.path, err)
            return
        tagged = result.outcome == WRITTEN or (result.outcome == MOVED and "no tags written" not in result.note) \
            or (result.outcome == UNCHANGED and "already up to date" in result.note)
        if not tagged:
            return
        try:
            self.library.mark_written([row["file_id"] if "file_id" in row else row["id"]])
        except Exception as err:  # (a help for the filters, never a reason for a write to fail)
            logger.debug("could not note that %s is written: %s", result.path, err)

    def _independent(self, rows: list[dict[str, Any]], mode: str, repair: bool = False) -> tuple[set[int], set[int]]:
        """``(side by side, unplanned)``: the positions of the files that can be worked on without looking at each other, and of those whose
        destination can not be known without a question (they are done when no worker is busy any more).

        A taken name is not the end of it: the file gets a number, or goes to the spare versions folder. So two files are independent only when
        none of those other names could be the same either (see :meth:`_name_family`): two workers that pick one free name at the same moment
        would write over each other."""
        probe = Organizer(self.library, self.settings, prompter=_Deferring(), force=self.force)
        planned: dict[int, str] = {}
        unplanned: set[int] = set()
        for index, row in enumerate(rows):
            if not os.path.exists(row["path"]) or (not repair and (album_id_of(row) is None or row.get("corrupted"))):
                continue  # the main process explains these (and writes nothing for the first two)
            if repair:  # a repaired file is written beside (CBZ) or replaced by a CBZ of the same name
                planned[index] = row["path"] if row["format"] == "cbz" else os.path.splitext(row["path"])[0] + ".cbz"
                continue
            try:
                dest = probe._destination(row["path"], row["format"], album_id_of(row), mode, bool(row.get("spare")))
            except Exception:  # a question, or a template problem: the main process deals with it
                unplanned.add(index)
                continue
            planned[index] = dest if isinstance(dest, str) else row["path"]
        unplanned.update(i for i, row in enumerate(rows) if row.get("corrupted") and not repair and album_id_of(row) is not None)

        taken: dict[str, int] = {}
        for dest in planned.values():
            family = self._name_family(dest)
            taken[family] = taken.get(family, 0) + 1
        leaving = {self._name_family(row["path"]): index for index, row in enumerate(rows)}
        return ({index for index, dest in planned.items()
                 if taken[self._name_family(dest)] == 1 and leaving.get(self._name_family(dest), index) == index}, unplanned)

    def _name_family(self, path: str) -> str:
        """What a file's name has in common with every other name it could be given when it is taken: the same folder (the spare versions folder
        set aside), the same name without its number or extension. Case is ignored: `A.cbz` and `a.cbz` are one file on some disks."""
        folder, name = os.path.split(os.path.abspath(path))
        parts = [part for part in folder.split(os.sep) if part != self.settings.duplicates.versions_dir]
        return os.sep.join([*parts, NUMBERED.sub("", os.path.splitext(name)[0])]).casefold()

    def _run_parallel(self, rows, mode, progress, on_result, workers, on_busy, repair=False, on_count=None) -> list[FileResult]:
        from concurrent.futures import ProcessPoolExecutor, wait
        from concurrent.futures import TimeoutError as Waiting
        from concurrent.futures.process import BrokenProcessPool

        global _STATE
        parallel, unplanned = self._independent(rows, mode, repair)
        results: list[FileResult] = []
        context = multiprocessing.get_context("fork")
        _STATE = context.Array("b", len(rows), lock=False)  # which files are being worked on, as the workers see it
        executor = ProcessPoolExecutor(max_workers=workers, mp_context=context,
                                       initializer=_init_worker, initargs=(self.settings, self.force, self.batch))
        futures = {index: executor.submit(_work, (index, rows[index], mode, repair)) for index in sorted(parallel)}
        pool_broke = False
        recorded: set[int] = set()
        try:
            for index, row in enumerate(rows):
                number = index + 1
                if progress:
                    progress(f"[{number}/{len(rows)}] {os.path.basename(row['path'])}")
                result = None
                try:
                    if index in futures:
                        while True:
                            try:
                                result = futures[index].result(timeout=0.5)
                                if on_count:  # (also when nobody had to wait: files that come back quickly are counted too)
                                    on_count(sum(1 for i in futures if _STATE[i] == 2), len(rows))
                                break
                            except Waiting:
                                if on_busy:
                                    on_busy([os.path.basename(rows[i]["path"]) for i in futures if _STATE[i] == 1])
                                if on_count:
                                    on_count(sum(1 for i in futures if _STATE[i] == 2), len(rows))
                            except BrokenProcessPool:
                                # a worker was killed (usually out of memory on a huge file) and the pool took every file after it
                                # down too: the first is reported as the one that failed, the others are done here, in order
                                if not pool_broke and _STATE[index] == 1:
                                    pool_broke = True
                                    result = FileResult(row["path"], FAILED, note="the worker process died (out of memory? "
                                                        "lower write.workers): the file was not changed")
                                break
                    if result is None:  # not independent, or a question to ask: here, in order
                        if index in unplanned:  # where it goes is not known yet: no worker may be writing meanwhile
                            wait(futures.values())
                        with stopping.finish_first():
                            result = self.repair(row) if repair else self.process(row, mode)
                            recorded.add(index)
                            self._record(number, rows, result, results, on_result)
                        continue
                except WriteAborted:
                    self.aborted_at = row["path"]
                    break
                except Exception as err:
                    result = _failure(row, err, repair)
                with stopping.finish_first():
                    recorded.add(index)
                    self._record(number, rows, result, results, on_result)
        finally:
            with stopping.finish_first():
                executor.shutdown(wait=True, cancel_futures=True)  # the files already started finish; the rest are not begun
                # after a cancel (or an abort) the loop above is gone, but the files that were in progress have finished: they are recorded too
                for index, future in futures.items():
                    if index in recorded or future.cancelled() or future.exception() is not None or future.result() is None:
                        continue
                    self._record(index + 1, rows, future.result(), results, on_result)
        return results

    def _stage(self, text: str) -> None:
        """What is being done to the current file now: logged (``-v``) and shown by a live display."""
        logger.info(f"{os.path.basename(self._current)}: {text}")
        if self.on_stage:
            self.on_stage(self._current, text)

    # ------------------------------------------------------------- one file
    def _read_only(self, path: str, mode: str) -> Optional[FileResult]:
        """A file in a source that is only ever copied is never changed, moved or deleted: ``None`` if the operation
        is allowed, else the result that says why not."""
        source = self.settings.source_for(path)
        if source is None or source.mode != "copy" or mode == COPY:
            return None
        return FileResult(path, SKIPPED, note=f"in the read-only source {source.alias!r} (import.sources, mode copy): bdnex "
                                              "never changes it. `bdnex move --copy` copies it into the collection")

    def process(self, row: dict[str, Any], mode: str) -> FileResult:
        """One file, start to end (see :meth:`_process`); the result says how long it took."""
        started = time.monotonic()
        self._current = row["path"]
        result = self._process(row, mode)
        result.seconds = time.monotonic() - started
        return result

    def _process(self, row: dict[str, Any], mode: str) -> FileResult:
        path, fmt = row["path"], row["format"]
        refused = self._read_only(path, mode)
        if refused:
            return refused
        album_id = album_id_of(row)
        if album_id is None:
            return FileResult(path, SKIPPED, note="not matched to an album: run `bdnex import`")
        if not os.path.exists(path):
            return FileResult(path, FAILED, note="file not found")
        spare = bool(row.get("spare"))
        if self.as_is:  # asked for this run: only the place changes (a `write` has nothing to do then)
            return self._move_as_is(path, fmt, album_id, mode, spare, "as it is (--as-is)", "moved as it is (--as-is): no tags written, nothing converted")
        left_as_is = self._left_as_is(fmt)
        if self._tags_in_place(fmt):
            return self._tag_pdf(row, mode, album_id, spare)
        if left_as_is:  # no tags can be written, but `move` can still put the file where it belongs
            return self._move_as_is(path, fmt, album_id, mode, spare, left_as_is)

        recovered = None
        if row.get("corrupted"):  # try to repair first; ask what to do if that fails
            recovered = archive.read_entries_lenient(path, fmt)
            if not recovered.ok:
                return self._unrepairable(row, album_id, fmt, mode, recovered)
        repaired_pages = recovered.repaired if recovered else []

        dest = self._destination(path, fmt, album_id, mode, spare)
        if isinstance(dest, FileResult):
            return dest
        # a CBZ is first looked at without reading its pictures (as a preview does): when its tags are already what they should be, a `move`
        # only has to put it in place, not read it whole and write it again
        light = fmt == "cbz" and recovered is None and not self.pretend and mode != WRITE
        if light:
            entries = None
            existing, pages = archive.peek(path, fmt)
        else:
            if not self.pretend:
                self._stage("reading the archive" + (" (a PDF: page by page)" if fmt == "pdf" else ""))
            entries, existing, pages = self._read(path, fmt, recovered)
        self._existing_xml = existing  # `bdnex undo` puts it back
        album = editions.album_for_file(self.library, row, self.library.get_album(album_id))  # reload (a prompt may have completed it), as its edition
        xml = self._resolve_xml(path, existing, comicinfo.album_to_fields(album, pages or 0), album_id,
                                comicinfo.album_to_fields(album, pages or 0, legacy=True))
        if isinstance(xml, FileResult):
            return xml

        converted = fmt != "cbz"
        same_place = os.path.abspath(dest) == os.path.abspath(path)
        if same_place and not converted and xml == existing and not repaired_pages:
            return FileResult(path, UNCHANGED, dest, "ComicInfo.xml already up to date")
        if light and xml == existing:
            return self._move_as_is(path, fmt, album_id, mode, spare, "ComicInfo.xml already up to date",
                                    "ComicInfo.xml already up to date: moved as it is, the archive was not rebuilt", dest=dest)
        if light:  # the tags change: now the pictures are read
            self._stage("reading the archive")
            entries, _, _ = self._read(path, fmt, recovered)

        steps = self._plan(fmt, entries, xml != existing, repaired_pages, dest, mode, same_place)
        if self.pretend:
            where = "; stays where it is" if same_place else (
                "; the destination already exists (you would be asked what to do)" if os.path.exists(dest) else "")
            cost = self._cost(path, dest, mode, rebuilt=converted or xml != existing or bool(repaired_pages), converted=converted,
                              backup=bool(repaired_pages) and same_place and not converted)
            return FileResult(path, PRETEND, dest, "would: " + "; ".join(steps) + where, cost=cost)
        backup = self._keep_damaged(path, row) if repaired_pages and same_place and not converted else None
        try:
            result = self._carry_out(row, mode, dest, entries, xml, steps, converted, same_place, spare)
        except Exception:
            self._drop_backup(backup)
            raise
        if result.outcome in (FAILED, SKIPPED) or self.erase_originals:
            self._drop_backup(backup)  # the original was left as it was; or it was rebuilt and checked, and the copy is not wanted
        return result

    def _left_as_is(self, fmt: str) -> Optional[str]:
        """Why a file of this format gets no tags (``None``: it is tagged)."""
        write = self.settings.write
        if self._tags_in_place(fmt):
            return None
        if fmt != "cbz" and write.format_preferred == "none":
            return f"{fmt} left as it is (write.format_preferred: none): only a CBZ can be tagged without converting it"
        if fmt == "cbr" and write.cbr == "skip":
            return "cbr skipped (write.cbr: skip)"
        if fmt == "pdf" and write.pdf == "skip":
            return "pdf skipped (write.pdf: skip)"
        return None

    def _tags_in_place(self, fmt: str) -> bool:
        """A PDF that keeps being a PDF: its tags are written into it (``write.pdf: tag``)."""
        return fmt == "pdf" and self.settings.write.pdf == "tag"

    def _tag_pdf(self, row: dict[str, Any], mode: str, album_id: int, spare: bool) -> FileResult:
        """Tag a PDF without converting it: Info dictionary, XMP and ComicInfo.xml attached, its pages untouched."""
        path = row["path"]
        dest = self._destination(path, "pdf", album_id, mode, spare)
        if isinstance(dest, FileResult):
            return dest
        try:
            existing, pages = archive.pdf_comicinfo(path)
        except archive.ArchiveError as err:
            return self._move_as_is(path, "pdf", album_id, mode, spare, f"this PDF can not be tagged ({err})")
        album = editions.album_for_file(self.library, row, self.library.get_album(album_id))
        fields = comicinfo.album_to_fields(album, pages or 0)
        xml = self._resolve_xml(path, existing, fields, album_id, comicinfo.album_to_fields(album, pages or 0, legacy=True))
        if isinstance(xml, FileResult):
            return xml
        same_place = os.path.abspath(dest) == os.path.abspath(path)
        if same_place and xml == existing:
            return FileResult(path, UNCHANGED, dest, "ComicInfo.xml already up to date")
        steps = ["tag the PDF in place (Info, XMP, ComicInfo.xml attached; its pages are not touched)"
                 if xml != existing else "keep the tags"]
        if not same_place:
            steps.append(f"{'copy' if mode == COPY else 'move'} to {dest}")
        if self.pretend:
            return FileResult(path, PRETEND, dest, "would: " + "; ".join(steps) + (
                "; stays where it is" if same_place else
                "; the destination already exists (you would be asked what to do)" if os.path.exists(dest) else ""),
                cost=self._cost(path, dest, mode, rebuilt=xml != existing))
        return self._carry_out(row, mode, dest, None, xml, steps, False, same_place, spare, pdf_fields=fields)

    def _build_pdf(self, path: str, dest: str, xml: bytes, fields: dict, replace: bool) -> None:
        """``dest`` is a tagged copy of ``path``, made beside it and put in place only when it checks out."""
        def write(tmp: str) -> None:
            self._stage("copying the PDF to tag it (its pages are not touched)")
            fileops.copy_content(path, tmp)
            self._stage("writing the tags into the PDF")
            archive.tag_pdf(tmp, xml, fields)
            self._stage("checking the tagged PDF against the original")
            archive.verify_tagged_pdf(tmp, path, xml)

        fileops.build(dest, write, settings=self.settings, replace=replace, like=path, stage=self._stage)

    def _read(self, path: str, fmt: str, recovered):
        """``(entries, existing ComicInfo.xml, page count)``. A preview does not read the pictures (that is what
        makes it instant): ``entries`` is then ``None``."""
        write = self.settings.write
        if recovered is not None:
            return recovered.entries, recovered.comicinfo, archive.page_count(recovered.entries)
        if self.pretend:
            existing, pages = archive.peek(path, fmt)
            return None, existing, pages
        entries, existing = archive.read_entries(path, fmt, write.pdf_mode, write.pdf_dpi, write.pdf_render_format,
                                              write.pdf_jpeg_quality)
        return entries, existing, archive.page_count(entries)

    def _plan(self, fmt, entries, xml_changes: bool, repaired_pages, dest: str, mode: str, same_place: bool) -> list[str]:
        """What is going to be done, in words (the report line of a real run, and of a preview)."""
        steps = [f"repair {len(repaired_pages)} page(s) with a wrong checksum"] if repaired_pages else []
        if fmt != "cbz":
            steps.append(f"convert {fmt} -> cbz")
        steps += self._page_notes(fmt, entries)
        steps.append("write ComicInfo.xml" if xml_changes else "keep ComicInfo.xml")
        if not same_place:
            if mode == WRITE:  # the converted file sits next to the original: nothing moves
                steps.append(f"save as {os.path.basename(dest)} (same folder)")
            else:
                as_is = " (as it is: the archive is not rebuilt)" if fmt == "cbz" and not xml_changes and not repaired_pages else ""
                steps.append(f"{'copy' if mode == COPY else 'move'} to {dest}{as_is}")
        return steps

    @staticmethod
    def _page_notes(fmt: str, entries) -> list[str]:
        """How a PDF's pages were (or will be) taken out: untouched, or drawn."""
        if fmt != "pdf":
            return []
        if entries is None:
            return ["pages are checked on the real run (extracted untouched when possible)"]
        drawn = [number for number, entry in enumerate(entries, start=1) if entry.rendered]
        if drawn:
            return [f"{len(drawn)} of {len(entries)} page(s) had to be drawn, not extracted "
                    f"(page {', '.join(map(str, drawn[:8]))}{'...' if len(drawn) > 8 else ''})"]
        decoded = sum(1 for entry in entries if entry.decoded)
        return [f"all {len(entries)} pages extracted untouched" if not decoded else
                f"all {len(entries)} pages extracted without loss ({decoded} saved as PNG, same pixels)"]

    def _carry_out(self, row, mode, dest, entries, xml, steps, converted, same_place, spare,
                   pdf_fields: Optional[dict] = None) -> FileResult:
        """Write the new archive safely, then deal with the original and the library. A file the new one replaces (a collision answered
        ``replace``) is copied to the trash first and only forgotten once the new archive is built and checked: when the build
        fails, is refused or is interrupted, the existing file is still where it was and its copy in the trash is dropped."""
        self._replacing, self._replace_backup = None, None
        try:
            result = self._carry_out_inner(row, mode, dest, entries, xml, steps, converted, same_place, spare, pdf_fields)
        except BaseException:
            self._drop_replace_backup()
            raise
        if result.outcome in (FAILED, SKIPPED):
            self._drop_replace_backup()
        return result

    def _drop_replace_backup(self) -> None:
        if self._replace_backup is not None:
            self._drop_backup(self._replace_backup)
            self._replace_backup = None

    def _carry_out_inner(self, row, mode, dest, entries, xml, steps, converted, same_place, spare,
                         pdf_fields: Optional[dict] = None) -> FileResult:
        path = row["path"]
        if not same_place and not spare:
            self._make_way(path, dest, mode)
        if not same_place and os.path.exists(dest):
            planned = dest
            dest, became_spare = self._resolve_collision(dest, path, mode, spare)
            if dest is None:
                return FileResult(path, SKIPPED, note="destination exists")
            steps[:] = [step.replace(f" to {planned}", f" to {dest}") if step.startswith(("move to ", "copy to ")) else step for step in steps]  # (say where it really went)
            if became_spare:
                spare = True
                steps.append(f"kept as a spare version in {self.settings.duplicates.versions_dir}")

        problem = self._room_problem(dest, int(os.path.getsize(path) * ROOM_FACTOR))
        if problem:
            return FileResult(path, FAILED, note=problem)
        delete = self._delete_wanted(path, dest, mode, converted)  # asked now, before anything is written
        if self._replacing:
            try:  # a copy, not a move: the existing file stays where it is until the new archive has replaced it
                self._replace_backup = trash.keep_copy(self.library, self.settings, self._replacing, f"replaced by {path}")
            except OSError as err:
                return FileResult(path, FAILED, note=f"could not keep a copy of the file it would replace in the trash ({err}); nothing was changed")
        replace = same_place or dest == self._replacing  # the only two cases where there may be a file under that name
        try:
            if pdf_fields is not None:  # a PDF that stays a PDF
                self._build_pdf(path, dest, xml, pdf_fields, replace)
            else:
                self._build(dest, entries, xml, compare_to=path, replace=replace)
        except OSError as err:
            if err.errno != errno.ENOSPC:
                raise
            return FileResult(path, FAILED, note="the disk is full: the partial file was removed, "
                                                "the original is untouched")
        except SizeChanged as change:
            refused = self._size_decision(path, change)
            if refused is not None:
                return refused
            self._build(dest, entries, xml, replace=replace)  # accepted: no second comparison
            steps.append(f"size {change}, accepted")
        else:
            if converted:
                steps.append(f"size {human_size(os.path.getsize(path))} -> {human_size(os.path.getsize(dest))}")

        if converted and not same_place and mode != COPY:
            self._stage("checking the file that is now on disk, before the original may go")
            try:  # the file as it now is on disk, read afresh, before the original may go
                archive.verify_cbz(dest, entries, xml)
            except archive.ArchiveError as err:
                fileops.delete(dest, settings=self.settings)
                return FileResult(path, FAILED, note=f"the new archive failed the final check ({err}): "
                                                    "the original is kept")

        old_row = self.library.get_file(path)
        if mode != COPY and not same_place:
            self._stage("removing the original" if delete is not False else "keeping the original")
        removed = self._dispose_source(path, dest, mode, converted, delete)
        self._stage("updating the library")
        analysed = analyse_file(dest)  # reads the whole file: before the change, so that nobody waits for it
        with self.library.change():
            if self._replacing:  # built and checked: the file it replaced is only in the trash now, so its record goes
                self.library.remove_file(self._replacing)
                steps.append("the file it replaced is in the trash (`bdnex trash`)")
            self._update_library(path, dest, analysed)
            self._remember_copy(path, dest, mode)
            if spare and not row.get("spare"):
                self.library.set_file_fields(dest, spare=1)
            if removed and mode == MOVE and not converted and not same_place:
                self.library.record_move(self.batch, path, dest)  # a plain move can be taken back
        trash_id = None
        if removed == "trash":
            trash_id = self._send_to_trash(path, old_row, f"converted to {os.path.basename(dest)}")
            steps.append("original moved to the trash")
        elif removed is True and converted:
            steps.append("original deleted (it was checked first)")
        if removed and mode == MOVE:
            self._prune_empty_dirs(path)
        self._remember_change(path, dest, mode, converted, xml, trash_id)
        outcome = {WRITE: WRITTEN, MOVE: MOVED, COPY: COPIED}[mode]
        return FileResult(path, outcome, dest, "; ".join(steps) + ("" if removed or same_place else " (original kept)"))

    # --------------------------------------------------------------- repairing
    def repair(self, row: dict[str, Any]) -> FileResult:
        """Rebuild a damaged CBZ/CBR as a clean CBZ, keeping its ComicInfo.xml and pages untouched; the result says how
        long it took."""
        started = time.monotonic()
        self._current = row["path"]
        result = self._repair(row)
        result.seconds = time.monotonic() - started
        return result

    def _repair(self, row: dict[str, Any]) -> FileResult:
        path, fmt = row["path"], row["format"]
        refused = self._read_only(path, WRITE)
        if refused:
            return refused
        if not os.path.exists(path):
            return FileResult(path, FAILED, note="file not found")
        if not row.get("corrupted"):
            return FileResult(path, UNCHANGED, note="not damaged")
        if fmt != "cbz" and self.settings.write.format_preferred == "none":
            return FileResult(path, SKIPPED, note=f"{fmt} left as it is (write.format_preferred: none): "
                                                  "repairing it would convert it to CBZ")
        if not self.pretend:
            self._stage("reading the damaged archive, page by page")
        recovered = archive.read_entries_lenient(path, fmt)
        if not recovered.ok:
            self._mark_download_again(path, recovered.lost)
            return FileResult(path, FAILED, note="can not be repaired: " + "; ".join(recovered.lost))
        dest = path if fmt == "cbz" else os.path.splitext(path)[0] + ".cbz"
        note = "; ".join(["every page was read, none left out" if recovered.repaired else "every page was read and none was left out: rebuilt as a clean archive"]
                         + [f"{name}: {recovered.verdicts[name][1]}" if name in recovered.verdicts else f"{name}: wrong checksum, kept as it came" for name in recovered.repaired])
        if self.pretend:
            return FileResult(path, PRETEND, dest, "would repair: " + note,
                              cost=self._cost(path, dest, WRITE, rebuilt=True, converted=dest != path, backup=dest == path))
        if dest != path and os.path.exists(dest):
            return FileResult(path, SKIPPED, note=f"{dest} already exists")
        delete = dest != path and self._delete_policy() != "no" and (  # asked before anything is written
            self._delete_policy() == "yes" or self._confirm(f"Delete the damaged original {path}?"))
        old_row = self.library.get_file(path)
        backup = self._keep_damaged(path, old_row) if dest == path else None  # the replacement is in place
        try:
            self._build(dest, recovered.entries, recovered.comicinfo, replace=dest == path)
        except Exception:
            self._drop_backup(backup)  # nothing was replaced: no copy to keep
            raise
        self._stage("updating the library")
        analysed = analyse_file(dest)
        with self.library.change():
            self._update_library(path, dest, analysed)
        if backup is not None and self.erase_originals:
            self._drop_backup(backup)  # rebuilt and checked: the copy of the damaged original goes too
        if delete:
            if self.settings.write.use_trash and not self.erase_originals:
                self._send_to_trash(path, old_row, f"repaired as {os.path.basename(dest)}")
            else:
                fileops.delete(path, settings=self.settings)
        return FileResult(path, REPAIRED, dest, note)

    def _keep_damaged(self, path: str, row: Optional[dict]) -> Optional[int]:
        """A file that is about to be repaired in place keeps a copy in the trash (``write.use_trash``): a repair
        rebuilds the archive, and what it rebuilt from is then gone. ``None``: no copy was asked for or possible."""
        if not self.settings.write.use_trash:
            return None
        try:
            self._stage("keeping a copy of the damaged original in the trash")
            # the record is read from the library by path, not taken from `row`: a row of `ls --files` has no `album_id` (its `id` is the album's)
            return trash.keep_copy(self.library, self.settings, path, "damaged original, repaired in place")
        except OSError as err:  # no room for the copy: say so and do not touch the original
            raise archive.ArchiveError(f"could not keep a copy of the damaged original in the trash ({err}); nothing was changed") from err

    def _drop_backup(self, entry: Optional[int]) -> None:
        if entry is not None:
            trash.discard(self.library, entry, self.settings)

    def _room_problem(self, dest: str, needed: int) -> Optional[str]:
        """Why writing ``needed`` bytes at ``dest`` is not safe (``None`` when it is): the disk of the file and
        the disk of the database must both keep ``write.min_free_space`` MiB free."""
        keep = self.settings.write.min_free_space * 1024 * 1024
        if keep == 0:
            return None
        spots = [(dest, needed, "the disk of the comics")]
        if self.library.path != ":memory:":
            spots.append((self.library.path, 0, "the disk of the library database"))
        for where, extra, label in spots:
            free = free_space(where)
            if free < extra + keep:
                return (f"not enough free space on {label}: {human_size(free)} free, "
                        f"{human_size(extra + keep)} needed (write.min_free_space is "
                        f"{self.settings.write.min_free_space} MiB); nothing was written")
        return None

    def _size_decision(self, path: str, change: SizeChanged) -> Optional[FileResult]:
        """``None`` to go on with the new archive, else the result that leaves the original alone."""
        policy = self.settings.write.size_change
        if policy == "ask":
            if self.force:
                policy = "accept"
            elif self.prompter is None:
                policy = "refuse"
            else:
                policy = self.prompter.size_action(path, change.before, change.after,
                                                   self.settings.write.size_tolerance, change.drawn)
        if policy == "accept":
            return None
        return FileResult(path, SKIPPED, note=f"the new archive's size is off ({change}; write.size_tolerance is "
                                              f"{self.settings.write.size_tolerance:g}%): the original is untouched")

    def _build(self, dest: str, entries, xml: Optional[bytes], compare_to: Optional[str] = None, replace: bool = False) -> None:
        """Write ``dest`` through a verified temporary file; with ``compare_to``, its size must be about that file's. ``replace``: there is a
        file at ``dest`` that this one is meant to take the place of."""
        def write(tmp: str) -> None:
            self._stage("writing the new archive (the pages as they are, and ComicInfo.xml)")
            archive.write_cbz(tmp, entries, xml)
            self._stage("checking the new archive against the original pages")
            archive.verify_cbz(tmp, entries, xml)
            tolerance = self.settings.write.size_tolerance
            if compare_to is not None and tolerance > 0 and os.path.exists(compare_to):
                before, after = os.path.getsize(compare_to), os.path.getsize(tmp)
                if abs(after - before) > max(before * tolerance / 100, MIN_SIZE_CHANGE):
                    raise SizeChanged(before, after, sum(1 for entry in entries if entry.rendered))

        fileops.build(dest, write, settings=self.settings, replace=replace, like=compare_to, stage=self._stage)

    DOWNLOAD_AGAIN = "download_again"  # the mark (`attr:download_again`, the "download again" filter): repair would lose pages

    def _mark_download_again(self, path: str, lost: list[str]) -> None:
        """A damaged file that repair can not make whole is marked, with why: the only fix is a new copy.
        (A repair never drops a page: it rebuilds what is complete, or it does nothing.) A preview marks nothing."""
        if self.pretend:
            return
        row = self.library.get_file(path)
        if row:
            self.library.set_attr("file", row["id"], self.DOWNLOAD_AGAIN, lost[0][:200] if lost else "")

    def _unrepairable(self, row, album_id, fmt, mode, recovered) -> FileResult:
        path = row["path"]
        problems = recovered.lost
        self._mark_download_again(path, problems)
        note = "can not be repaired: " + "; ".join(problems)
        can_move = mode != WRITE
        choice = self.settings.write.corrupted
        if choice == "ask":
            if self.pretend:
                return FileResult(path, PRETEND, note=note + " (you would be asked: leave it, or move it as it is)")
            if self.force or self.prompter is None:
                choice = "leave"
            else:
                choice = self.prompter.corrupted_action(path, problems, can_move)
        if choice != "move" or not can_move:
            return FileResult(path, SKIPPED, note=note + " (left as it is)")
        return self._move_as_is(path, fmt, album_id, mode, bool(row.get("spare")), note)

    def _move_as_is(self, path: str, fmt: str, album_id: int, mode: str, spare: bool, why: str, done: Optional[str] = None,
                    dest: Optional[str] = None) -> FileResult:
        """Put a file we can not tag (damaged, or left in its format by the config) where it belongs, byte for
        byte and with its own extension. A tags-only run (`write`) just leaves it."""
        if mode == WRITE:
            return FileResult(path, SKIPPED, note=why)
        if dest is None:  # (the shortcut of a tagged CBZ passes the one it already worked out: a tag conflict settled since may change a title)
            dest = self._destination(path, fmt, album_id, mode, spare, as_is=True)
            if isinstance(dest, FileResult):
                return dest
        if os.path.abspath(dest) == os.path.abspath(path):
            return FileResult(path, UNCHANGED, dest, why + " (already in place)")
        if self.pretend:
            return FileResult(path, PRETEND, dest, f"would: {'copy' if mode == COPY else 'move'} as it is, no tags written ({why})",
                              cost=self._cost(path, dest, mode, rebuilt=False))
        self._replacing, self._replace_backup = None, None
        if not spare:
            self._make_way(path, dest, mode)
        if os.path.exists(dest):
            dest, became_spare = self._resolve_collision(dest, path, mode, spare)
            if dest is None:
                return FileResult(path, SKIPPED, note="destination exists")
            spare = spare or became_spare
        if self._replacing:
            try:  # a copy: the existing file stays until the new bytes have replaced it
                self._replace_backup = trash.keep_copy(self.library, self.settings, self._replacing, f"replaced by {path}")
            except OSError as err:
                return FileResult(path, FAILED, note=f"could not keep a copy of the file it would replace in the trash ({err}); nothing was changed")
        try:
            put = fileops.copy if mode == COPY else fileops.move
            put(path, dest, settings=self.settings, replace=dest == self._replacing)
        except OSError as err:
            self._drop_replace_backup()
            return FileResult(path, FAILED, note=f"not moved: {err} (the original is untouched)")
        except BaseException:
            self._drop_replace_backup()
            raise
        analysed = analyse_file(dest)
        with self.library.change():
            if self._replacing:
                self.library.remove_file(self._replacing)  # the file it replaced is only in the trash now
            self._update_library(path, dest, analysed)
            self._remember_copy(path, dest, mode)
            if spare:
                self.library.set_file_fields(dest, spare=1)
            if mode == MOVE:
                self.library.record_move(self.batch, path, dest)
        if mode == MOVE:
            self._prune_empty_dirs(path)
        return FileResult(path, COPIED if mode == COPY else MOVED, dest, done or why + " (moved as it is: no tags written)")

    # -------------------------------------------------------------- helpers
    def _destination(self, path: str, fmt: str, album_id: int, mode: str, spare: bool = False, as_is: bool = False):
        tagged_pdf = self._tags_in_place(fmt)  # it stays a PDF, with its own extension
        if mode == WRITE:
            return path if fmt == "cbz" or tagged_pdf else os.path.splitext(path)[0] + ".cbz"

        root = self.settings.require_collection()
        album = self.library.get_album(album_id)
        mine = (self.library.get_file(path) or {}).get("edition")
        rendered = self._render_main(path, album_id, album, mine)
        if isinstance(rendered, FileResult):
            return rendered
        *folders, name = rendered
        extension = f".{fmt}" if as_is or tagged_pdf else ".cbz"  # an untouched file keeps what it is
        main_path = str(root.joinpath(*folders, name + extension))
        clash = self._another_edition_here(path, album, album_id, mine, folders, name)
        if clash:
            return FileResult(path, FAILED, note=f"another edition of this album ({clash}) would be moved to the same name: put `$edition` in `paths.series` / "
                                                 "`paths.oneshot` (or a rule's template) in your configuration, for example `$title ($edition)`, so that two editions "
                                                 "get two names")
        if spare and album.get("relation") != "version" and self._lone_spare(path, album_id, main_path):
            spare = False  # a file marked spare that is the only one of its album and has the place to itself (the main file went away, an older bdnex left the flag): the only copy is not an extra version
        if spare or album.get("relation") == "version":  # an extra version of the album (or an album that is a version of another): in the spare versions folder
            wanted = self._spare_path(root, folders, name + extension)
            return os.path.abspath(path) if self._is_numbered(path, wanted) else wanted
        if self._parked_for_another(path, album, main_path, root, folders, name + extension):
            return os.path.abspath(path)
        return main_path

    def _parked_for_another(self, path: str, album: dict, main_path: str, root: Path, folders: list[str], filename: str) -> bool:
        """The file is already in the spare versions folder, alone on its album (so `_settle_spares` made it the main file again), and the
        place of the main file is held by a file of *another* album: it was put there for that reason, and is not moved again. Moved, it was
        numbered against its own path, ``name.cbz`` then ``name (2).cbz`` then ``name.cbz``, on every run."""
        taken = self.library.get_file(main_path)
        if taken is None or taken.get("album_id") == album.get("id") or os.path.abspath(taken["path"]) == os.path.abspath(path):
            return False
        wanted = self._spare_path(root, folders, filename)
        return os.path.abspath(path) == os.path.abspath(wanted) or self._is_numbered(path, wanted)

    @staticmethod
    def _is_numbered(path: str, wanted: str) -> bool:
        """``path`` is ``wanted`` with a number, ``name (2).cbz``: this spare version already has its place (another one has the plain name).
        Without this every `move` gave it the next number, and the one after gave it back."""
        folder, name = os.path.split(os.path.abspath(path))
        stem, extension = os.path.splitext(name)
        wanted_stem, wanted_extension = os.path.splitext(os.path.basename(wanted))
        return (folder == os.path.dirname(os.path.abspath(wanted)) and extension.lower() == wanted_extension.lower()
                and stem != wanted_stem and NUMBERED.sub("", stem) == wanted_stem)

    def _render_main(self, path: str, album_id: int, album: dict, edition_id: Optional[str]):
        """The folders and the name (no extension) the ``paths`` template gives a file of ``album`` that is edition ``edition_id`` (``None``: not
        chosen), or a ``FileResult`` saying why it has none."""
        tpl = self.settings.paths.oneshot if album["kind"] == "oneshot" else self.settings.paths.series
        for rule in self.settings.paths.rules:  # the first rule whose query matches this album wins
            if self.library.album_matches(album_id, rule.match):
                tpl = rule.template
                break
        fields = template.fields_for(album)
        chosen = editions.find(editions.editions_of(self.library, album), edition_id) if edition_id else None
        fields["edition"] = self._edition_name(album, album_id, edition_id, chosen) if chosen else ""
        if self.settings.paths.series_year == "strip":
            fields["series"] = template.strip_year(fields["series"])  # (two series of one name told apart by their year share a folder then)
        paths = self.settings.paths
        # a hand-set $collection (`bdnex edit`) always wins; else a `paths.collections` rule; else the family bdnex knows (`paths.families`); else the
        # site's own value, already in fields["collection"], unless `paths.site_collection` leaves it out
        rule_collection = template.collection_of(fields, path, template.parse_rules(paths.collections))
        if album.get("collection") is None:  # (a hand-set value, even an empty one, is the one used)
            fields["collection"] = (rule_collection or (families.of(album.get("series") or "") if paths.families else "")
                                    or (fields["collection"] if paths.site_collection == "use" else ""))
        fields = template.apply_rewrites(fields, template.parse_rules(paths.rewrite))
        rendered = template.render(tpl, fields, lambda name: self._missing(name, album_id, album),
                                   template.parse_replacements(paths.replace))
        if rendered.skipped_field:
            return FileResult(path, SKIPPED, note=f"no value for `{rendered.skipped_field}` in the path template")
        if not rendered.parts:
            return FileResult(path, SKIPPED, note="the path template is empty")
        return self._fitted(rendered.parts)

    def _edition_name(self, album: dict, album_id: int, edition_id: str, chosen: dict) -> str:
        """``editions.name(chosen)``, told apart when another main file of the album is an edition with the same name. The site gives one badge to
        several editions (``EO`` is the original and its two special printings, labelled ``Tome 4 TL1`` and ``Tome 4 TL2``): three books with one
        name would be refused. The printing's own label is added then (``EO TL1``); the plain original stays ``EO``, and an album whose editions
        already have different names is never touched."""
        name = editions.name(chosen)
        taken = {editions.name(other) for other in (editions.find(editions.editions_of(self.library, album), f["edition"]) for f in self.library.files_for_album(album_id)
                                                     if f.get("edition") and f["edition"] != edition_id and not f["spare"]) if other}
        extra = re.sub(r"^(?:tome|t|vol\.?|volume)\s*\d+\s*", "", str(chosen.get("label") or ""), flags=re.IGNORECASE).strip()
        return f"{name} {extra}" if name in taken and extra and extra != name else name

    def _fitted(self, parts: list[str]) -> list[str]:
        """The folders and the name cut to what the disk takes as a file name (a long title with accents is over 255 bytes): the name keeps room for
        its extension and a number (``(2)``)."""
        root = self.settings.require_collection()
        return [fileops.fit_name(root, part, reserve=0 if index < len(parts) - 1 else len(".cbz") + len(" (99)")) for index, part in enumerate(parts)]

    def _another_edition_here(self, path: str, album: dict, album_id: int, mine: Optional[str], folders: list, name: str) -> Optional[str]:
        """Another main file of the album, a different edition, that the template sends to the very same name (the template has no ``$edition``): the
        name of that file, else ``None``. Two editions are two books: one is never written over the other, and neither is renamed for it."""
        for other in self.library.files_for_album(album_id):
            if other["path"] == path or other["spare"]:
                continue
            if not editions.differ(self.library, album, mine, other.get("edition")):
                continue
            there = self._render_main(other["path"], album_id, album, other.get("edition"))
            if isinstance(there, FileResult):
                continue
            *other_folders, other_name = there
            if [f.casefold() for f in other_folders] == [f.casefold() for f in folders] and other_name.casefold() == name.casefold():
                return os.path.basename(other["path"])
        return None

    def _lone_spare(self, path: str, album_id: int, main_path: str) -> bool:
        """A spare version needs a main file: another file of the album, or another file (of an album that comes to the same place) already where the
        main file would go. Neither: it is the only copy, and the place is free."""
        if self.library.conn.execute("SELECT 1 FROM files WHERE album_id = ? AND spare = 0 AND path != ? LIMIT 1",
                                     (album_id, self.library._store(path))).fetchone() is not None:
            return False
        taken = self.library.get_file(main_path)
        if taken is not None and os.path.abspath(taken["path"]) != os.path.abspath(path):
            return False  # two albums for one place: this one is the extra version
        return not (os.path.exists(main_path) and os.path.abspath(main_path) != os.path.abspath(path))

    def _missing(self, field: str, album_id: int, album: dict) -> Optional[str]:
        policy = self.settings.paths.missing_field
        placeholder = self.settings.paths.placeholder
        if policy == "skip":
            return None
        if policy == "placeholder" or self.pretend or self.prompter is None or self.force:
            return placeholder
        value = (self.prompter.ask_value(field, album["title"]) or "").strip()
        if not value:
            return None
        self._persist(album_id, field, value)
        return value

    def _persist(self, album_id: int, field: str, value: str) -> None:
        if field in ALBUM_COLUMNS:
            self.library.set_album_fields(album_id, **{field: int(value) if field == "year" and value.isdigit() else value})
        elif field == "volume" and value.isdigit():
            self.library.set_album_fields(album_id, volume=int(value))
        elif field in CREDIT_ROLES:
            self.library.add_credit(album_id, CREDIT_ROLES[field], value)

    def _resolve_xml(self, path: str, existing: Optional[bytes], new_fields: dict[str, str], album_id: int,
                     legacy: Optional[dict[str, str]] = None):
        """Bytes of the ComicInfo.xml to write, or a FileResult when the file is to be skipped.

        ``legacy``: the credits as bdnex used to write them (``Rochette, Jean-Marc``). A file that has exactly that is not in conflict with the
        database: it is the same people in the old spelling, rewritten without a question (Komga read that spelling as two people)."""
        if existing is None:
            return comicinfo.build_xml(new_fields)
        try:
            old_fields = comicinfo.parse_xml(existing)
        except Exception:
            return comicinfo.build_xml(new_fields)  # unreadable XML: nothing worth keeping
        respelled = False
        for role in comicinfo.CREDIT_FIELDS:
            if legacy and old_fields.get(role) is not None and old_fields[role] == legacy.get(role) != new_fields.get(role):
                old_fields[role], respelled = new_fields[role], True
        diff = comicinfo.diff_fields(old_fields, new_fields)
        if not diff:
            if respelled:
                return comicinfo.build_xml(comicinfo.merge_with_existing(old_fields, new_fields), keep=existing)
            return existing
        choice = self.settings.write.conflict
        if self.force or self._database_wins:
            choice = "database"
        elif choice == "ask":
            if self.pretend:
                choice = "database"
            elif self.prompter is None:
                choice = "file"
            else:
                choice = self.prompter.conflict(path, diff)
                if choice == "database_all":  # also the files that come after this one
                    self._database_wins, choice = True, "database"
        if choice == "fields":
            decide = getattr(self.prompter, "resolve_fields", None)
            chosen = decide(path, diff, old_fields, new_fields) if decide else new_fields
            if chosen is None:
                choice = "skip"
            else:
                final = {**old_fields, **new_fields, **chosen}
                self._keep_in_library(album_id, {c.field: final[c.field] for c in diff if c.field in final}, new_fields)
                return comicinfo.build_xml(final, keep=existing)
        if choice == "skip":
            return FileResult(path, SKIPPED, note="ComicInfo.xml conflict: skipped")
        if choice == "file":
            self._keep_in_library(album_id, {c.field: old_fields[c.field] for c in diff if c.field in old_fields},
                                  new_fields)
            return existing
        return comicinfo.build_xml(comicinfo.merge_with_existing(old_fields, new_fields), keep=existing)

    def _keep_in_library(self, album_id: int, values: dict[str, str], database: dict[str, str]) -> None:
        """What was chosen over the database's value becomes the library's: a hand edit (so it survives a
        re-import), with the fetched page still stored untouched. Not done for a preview."""
        if self.pretend:
            return
        differing = {field: value for field, value in values.items() if database.get(field) != value}
        changes = comicinfo.fields_to_changes(differing)
        if changes:
            try:
                self.library.edit_album(album_id, changes)
            except Exception as err:  # the file is still written: the library edit is the lesser matter
                logger.warning(f"could not keep the chosen values in the library: {err}")

    def _versions_path(self, dest: str) -> str:
        """Where the spare version of the file that belongs at ``dest`` goes."""
        root = self.settings.require_collection()
        try:
            relative = Path(dest).relative_to(root)
        except ValueError:
            return dest
        return self._spare_path(root, list(relative.parts[:-1]), relative.name)

    def _spare_path(self, root: Path, folders: list[str], name: str) -> str:
        """Where a spare version goes: ``<root>/_versions/<folders>/<name>``, or (``duplicates.versions_place: beside``) ``_versions`` inside the
        album's own folder, ``<root>/<folders>/_versions/<name>``."""
        spare = self.settings.duplicates.versions_dir
        if self.settings.duplicates.versions_place == "beside":
            return str(root.joinpath(*folders, spare, name))
        return str(root.joinpath(spare, *folders, name))

    def _make_way(self, src: str, dest: str, mode: str) -> None:
        """``src`` is the main file of its album and a spare version of the same album sits in its place (the other one was made the main file):
        the spare one goes to the spare versions folder first. Left there, it was taken for a clash, and the main file ended up a spare too."""
        if mode == WRITE or not os.path.exists(dest):
            return
        mine, there = self.library.get_file(src), self.library.get_file(dest)
        if not (mine and there and there.get("spare") and there["album_id"] == mine["album_id"]) or os.path.samefile(src, dest):
            return
        if self._read_only(dest, MOVE):
            return
        self._stage("moving the spare version out of the way")
        aside = str(fileops.move_to_free_name(dest, self._versions_path(dest), settings=self.settings))
        with self.library.change():
            self.library.repoint_file(dest, aside)
            self.library.record_move(self.batch, dest, aside)

    def _resolve_collision(self, dest: str, src: str, mode: str, spare: bool) -> tuple[Optional[str], bool]:
        """The name ``dest`` is taken. Returns (the path to write, whether the file becomes a spare
        version); ``None`` to leave the file alone."""
        if spare:  # spare versions are numbered, never asked about
            return str(trash.unique(Path(dest))), False
        if self.force:
            action = "keep_both"
        elif self.prompter is None or self.pretend:
            action = "skip"
        else:
            chooser = getattr(self.prompter, "resolve_collision", None)
            if chooser is None:
                action = self.prompter.collision(dest)
            else:
                existing, new = facts_of(self.library, dest), facts_of(self.library, src)
                action = chooser(compare([existing], new, self.settings.duplicates.prefer), self.library.root)
        if action == "skip":
            return None, False
        if action == "replace":  # the existing file is copied to the trash only once the new archive is built (see `_carry_out`)
            self._replacing = dest
            return dest, False
        if mode == WRITE:  # tags only: nothing leaves the folder, the new name just gets a number
            return str(trash.unique(Path(dest))), False
        return str(trash.unique(Path(self._versions_path(dest)))), True

    def _send_to_trash(self, path: str, row: Optional[dict], reason: str) -> int:
        return trash.move_to_trash(self.library, self.settings, path, reason, row=row, forget=False)

    def _remember_change(self, path: str, dest: str, mode: str, converted: bool, xml: Optional[bytes], trash_id: Optional[int]) -> None:
        """What `bdnex undo` needs to take this file's change back: the old tags of a CBZ written in place or moved, the trashed original
        of a conversion. A copy has nothing to take back, a converted file whose original was deleted for good cannot be restored.
        Recorded after the move, so that undo (newest first) puts the tags back before the file."""
        if mode == COPY:
            return
        try:
            if converted:
                if trash_id is not None:
                    self.library.record_change(self.batch, "convert", path, dest, trash_id=trash_id)
            elif xml != getattr(self, "_existing_xml", xml):
                self.library.record_change(self.batch, "write", dest, dest, before=self._existing_xml, after=xml)
        except Exception as err:  # a journal that fails must never fail a good write
            logger.warning(f"could not remember the change to {dest} for `bdnex undo`: {err}")

    def _delete_wanted(self, src: str, dest: str, mode: str, converted: bool) -> Optional[bool]:
        """Is the original of a converted file to be deleted (``write.delete_original``)? Asked **before** the new file is
        written, so that a question never comes in the middle of the work. ``None``: it is not a question here."""
        if os.path.abspath(src) == os.path.abspath(dest) or mode == COPY or not converted:
            return None
        policy = self._delete_policy()
        return policy != "no" and (policy == "yes" or self._confirm(f"Delete the original {src}?"))

    def _cost(self, path: str, dest: str, mode: str, *, rebuilt: bool, converted: bool = False, backup: bool = False) -> Optional[space.Cost]:
        """What this file would cost on the disk it goes to (a preview only; ``bdnex.organizer.space``). ``rebuilt``: a new archive is built;
        ``converted``: it is a CBR or PDF, so its original is left behind; ``backup``: a damaged file repaired in place keeps a copy in the trash."""
        try:
            size = os.path.getsize(path)
            folder = space.existing_folder(dest)
            disk = os.stat(folder).st_dev
            from_elsewhere = os.stat(path).st_dev != disk
        except OSError:
            return None
        in_place = os.path.abspath(dest) == os.path.abspath(path)
        copies = mode == COPY or (from_elsewhere and not in_place)  # the bytes are written on this disk and the source stays (or goes later)
        peak = int(size * ROOM_FACTOR) if rebuilt else (size if copies else 0)
        stays = erasable = 0
        if converted:  # the new CBZ is a new file; the original is deleted, trashed or kept
            gone_at_once = mode != COPY and (self.erase_originals or (self._delete_policy() == "yes" and not self.settings.write.use_trash))
            stays = size if (from_elsewhere or not gone_at_once) else 0
            if not gone_at_once and mode != COPY and not from_elsewhere:
                erasable = size  # deleting the original would give its bytes back
        elif rebuilt and in_place:
            if backup and self.settings.write.use_trash and not self.erase_originals:
                stays = erasable = size
        elif copies:
            stays = size
        if not (peak or stays):
            return None
        return space.Cost(disk, folder, peak, stays, erasable)

    def _delete_policy(self) -> str:
        """``write.delete_original``, unless this run was asked to erase the originals."""
        return "yes" if self.erase_originals else self.settings.write.delete_original

    def _dispose_source(self, src: str, dest: str, mode: str, converted: bool, delete: Optional[bool] = None):
        """Remove the original when appropriate. Returns ``True`` if it was deleted, ``"trash"`` if it is to be
        moved to the trash (the caller does it once the library points at the new file), ``False`` if it stays."""
        if os.path.abspath(src) == os.path.abspath(dest) or mode == COPY:
            return False
        if converted:  # a cbr/pdf replaced by its cbz: honour delete_original
            if delete is None:
                delete = self._delete_wanted(src, dest, mode, converted)
            if not delete:
                return False
            if self.settings.write.use_trash and not self.erase_originals:
                return "trash"  # moved once the library knows the new path
        fileops.delete(src, settings=self.settings)
        return True

    def _remember_copy(self, source: str, dest: str, mode: str) -> None:
        """A copy remembers where it came from (and how that file looked), so that importing the source again skips it."""
        if mode != COPY or os.path.abspath(source) == os.path.abspath(dest):
            return
        try:
            stat = os.stat(source)
            self.library.record_origin(dest, source, stat.st_size, stat.st_mtime)
        except (OSError, KeyError) as err:  # a record that fails must not undo a good copy
            logger.warning(f"could not record where {dest} was copied from: {err}")

    def _prune_empty_dirs(self, old_path: str) -> None:
        """Remove the folder a file left when nothing but system leftovers (.DS_Store...) remain in it, and the
        parents that this empties. Inside the library folder this goes up to (never including) the library root;
        elsewhere (an inbox) only the file's own folder goes, so a download folder is never climbed out of."""
        folder = os.path.dirname(os.path.abspath(old_path))
        try:
            root = os.path.abspath(os.path.expanduser(self.settings.require_collection()))
        except Exception:
            root = None
        inside = root is not None and folder.startswith(root + os.sep)
        if folder == root:
            return
        for removed in fileops.remove_empty_folders(folder, stop=root, climb=inside):
            logger.debug(f"removed the empty folder {removed}")

    def _confirm(self, message: str) -> bool:
        return bool(self.prompter and not self.force and self.prompter.confirm(message))

    def _update_library(self, src: str, dest: str, analysed) -> None:
        """The record of ``src`` becomes that of ``dest`` (``analysed``: ``analyse_file(dest)``)."""
        if os.path.abspath(src) == os.path.abspath(dest):
            self.library.add_analysed(*analysed)
        else:
            self.library.move_file(src, dest, analysed)
        row = self.library.get_file(dest)  # a file that was rebuilt whole needs no new copy
        if row:
            self.library.remove_attr("file", row["id"], self.DOWNLOAD_AGAIN)
