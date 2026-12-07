"""Which program reads a RAR (CBR) file.

``rarfile`` has none of its own and takes the first that answers: ``unrar``, ``unar``, ``7z``, ``bsdtar``. A ``7z`` without the
RAR codec (the free p7zip, the newer ``7zip`` package) answers the "are you there?" test and then fails on every page
(``Unsupported Method``, which ``rarfile`` reports as a 36 to 62 byte read), so ``7z`` is the last choice here.
"""

from __future__ import annotations

import io
import logging
import shutil
import subprocess
import threading
import zlib

import rarfile

logger = logging.getLogger(__name__)
_lock = threading.Lock()
_chosen = False


def ensure() -> None:
    """Pick the tool once: any of ``unrar`` / ``unar`` / ``bsdtar`` first, ``7z`` only when there is nothing else."""
    global _chosen
    with _lock:
        if _chosen:
            return
        _chosen = True
        for kwargs in ({"sevenzip": False, "sevenzip2": False}, {}):
            try:
                rarfile.tool_setup(force=True, **kwargs)
                return
            except rarfile.RarCannotExec:
                continue
        logger.debug("no program to read RAR files (install unrar)")


FALLBACK_MAX = 512 * 1024 * 1024  # a page bigger than this is not read a second time in memory
_worked: list = []                # the programs that read a page the first one could not, the last one to succeed first


def _commands(path: str, names: list) -> list:
    """``(program, command line)`` for each other program that can print one member of a RAR to its output."""
    found = []
    for program, build in (("unrar", lambda t, n: [t, "p", "-inul", "-p-", "-y", "--", path, n]),
                           ("bsdtar", lambda t, n: [t, "-xOf", path, n]),
                           ("7z", lambda t, n: [t, "e", "-so", "-y", path, n]),
                           ("7zz", lambda t, n: [t, "e", "-so", "-y", path, n])):
        tool = shutil.which(program)
        if tool:
            found += [(program, build(tool, name)) for name in names]
    found.sort(key=lambda pair: pair[0] not in _worked)  # (a stable sort: the one that worked last time first)
    return found


def read_with_other_tool(path: str, info) -> "bytes | None":
    """One page read by another program than the one ``rarfile`` uses, or ``None``. The first program that reads a RAR fails on some real
    files while another reads them (``unar`` stops a page at 512 KiB on some RAR 5 files that ``unrar`` and ``bsdtar`` read whole; the
    free ``bsdtar`` fails on many RAR 4 files that ``unrar`` reads). So a page that did not read is not a damaged page until the others
    failed too. What comes back is checked: the size and, when the archive has it, the CRC32 the archive stores for the page."""
    if info.file_size > FALLBACK_MAX:
        return None
    names = [info.filename] + ([info.orig_filename] if getattr(info, "orig_filename", info.filename) != info.filename else [])
    expected = getattr(info, "CRC", None)
    for program, command in _commands(path, names):
        try:
            done = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=900)
        except (OSError, subprocess.SubprocessError):
            continue
        data = done.stdout
        if len(data) != info.file_size or (expected is not None and zlib.crc32(data) & 0xFFFFFFFF != expected):
            continue
        if expected is None and done.returncode != 0:
            continue  # nothing else vouches for the page
        if program not in _worked:
            _worked.insert(0, program)
        logger.debug("%s: read with %s, after the first program failed", info.filename, program)
        return data
    return None


class _Page:
    """What ``RarFile.open`` returns: the stream of ``rarfile``, until a read fails; then the page, read whole by another program, goes on from
    where the reader was."""

    def __init__(self, owner, info, inner):
        self._owner, self._info, self._inner, self._given, self._whole = owner, info, inner, 0, None

    def read(self, n=-1):
        if self._whole is None:
            try:
                data = self._inner.read(n)
                self._given += len(data)
                return data
            except Exception:
                whole = read_with_other_tool(self._owner.filename, self._info)
                if whole is None:
                    raise
                self._whole = io.BytesIO(whole)
                self._whole.seek(self._given)
        data = self._whole.read(n)
        self._given += len(data)
        return data

    def close(self):
        with_close = getattr(self._inner, "close", None)
        if with_close:
            with_close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class _Reader(rarfile.RarFile):
    """A ``rarfile.RarFile`` whose pages fall back on the other programs that read a RAR when the first one fails on one."""

    def read(self, name, pwd=None):
        info = self.getinfo(name) if isinstance(name, str) else name
        try:
            return super().read(name, pwd)
        except Exception:
            data = read_with_other_tool(self.filename, info)
            if data is None:
                raise
            return data

    def open(self, name, mode="r", pwd=None):
        info = self.getinfo(name) if isinstance(name, str) else name
        return _Page(self, info, super().open(name, mode, pwd))


def RarFile(path: str):  # noqa: N802  (stands where ``rarfile.RarFile`` stood)
    ensure()
    return _Reader(path)
