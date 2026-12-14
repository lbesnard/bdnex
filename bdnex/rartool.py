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


class OnePass:
    """The pages of a RAR read in ONE run of ``unrar p`` instead of one process per page.

    ``rarfile`` starts a program for every page, and each run starts from the top of the archive: in a *solid* RAR (all the pages packed as one
    block, as most scans are) it has to unpack every earlier page again to reach the one it wants, so a volume of 200 pages is unpacked 200 times
    (100 s for a 40 MB file that ``unrar p`` prints whole in 0.3 s). Here the program prints every file once, in the order of the listing, and
    each page is cut out by the size its header declares and checked against its CRC. Anything that does not fit (a size, a checksum, an unrar that
    stops, a header with no CRC) switches this off and ``take`` answers ``None``: the caller then reads that page and the next ones the old way,
    so the worst case is the old speed, never a wrong page.
    """

    def __init__(self, path: str, infos: list) -> None:
        self._process = None
        self._infos = [info for info in infos if not info.is_dir()]
        self._next = 0
        tool = shutil.which("unrar")
        if tool is None or not self._infos or any(getattr(info, "CRC", None) is None for info in self._infos):
            return
        try:
            self._process = subprocess.Popen([tool, "p", "-inul", "-p-", "-y", "--", path], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                             stderr=subprocess.DEVNULL)
        except OSError:
            self._process = None

    def take(self, info) -> "bytes | None":
        """The next page, when ``info`` is the one expected (the pages are asked for in the order of the listing), else ``None``."""
        if self._process is None:
            return None
        if self._next >= len(self._infos) or self._infos[self._next] is not info:
            self.close()  # asked out of order: the stream cannot be rewound
            return None
        size = info.file_size
        data = bytearray()
        try:
            while len(data) < size:
                chunk = self._process.stdout.read(min(size - len(data), 1 << 20))
                if not chunk:
                    break
                data += chunk
        except (OSError, ValueError):
            data = bytearray()
        if len(data) != size or (zlib.crc32(data) & 0xFFFFFFFF) != info.CRC:
            logger.debug("one pass: %s did not read whole or its checksum differs: back to page by page", info.filename)
            self.close()
            return None
        self._next += 1
        return bytes(data)

    def close(self) -> None:
        process, self._process = self._process, None
        if process is None:
            return
        try:
            process.stdout.close()
            if process.poll() is None:
                process.kill()
            process.wait(timeout=30)
        except (OSError, subprocess.SubprocessError):
            pass

    def __enter__(self) -> "OnePass":
        return self

    def __exit__(self, *exc) -> None:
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
