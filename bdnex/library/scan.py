"""Inspect a comic file on disk: format, page count, integrity."""

from __future__ import annotations

import logging
import os
import time
import zipfile
from dataclasses import dataclass
from typing import Iterator, Optional


from bdnex import rartool

logger = logging.getLogger(__name__)

IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp")
COMIC_EXTENSIONS = (".cbz", ".cbr", ".pdf")


@dataclass
class FileInfo:
    path: str
    format: str  # cbz | cbr | pdf
    size: int
    mtime: float
    page_count: Optional[int]
    corrupted: bool
    has_metadata: bool
    readable: bool = True  # False when the archive can not even be opened (nothing can be done with it)
    problem: Optional[str] = None  # why it is corrupted, in words
    embedded: Optional[dict] = None  # the simple fields of the file's own ComicInfo.xml
    dpi: Optional[int] = None  # how sharp it is (`bdnex/quality.py`); None: not measured, or not measurable


def detect_format(path) -> Optional[str]:
    """Detect cbz/cbr/pdf from the content (falling back on nothing)."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(8)
    except OSError:
        return None
    if head.startswith(b"%PDF"):
        return "pdf"
    if head.startswith(b"PK"):
        return "cbz"
    if head.startswith(b"Rar!"):
        return "cbr"
    return None


NOT_COMIC = "not a CBZ, CBR or PDF file"
# how a web page, or the error message a server printed, begins (a PHP warning is a bare `<br />` or `<b>`, with no `<html>` around it)
WEB_PAGE = (b"<!doctype html", b"<html", b"<head", b"<body", b"<h1", b"<h2", b"<br", b"<b>", b"<div", b"<center")


def not_a_comic(path) -> str:
    """:data:`NOT_COMIC`, and what the file looks like when its first bytes say: a 7-Zip archive named ``.cbr`` is the usual one (bdnex reads
    CBZ, CBR and PDF), then an empty file (a copy that failed), a web page or a server's error message (a download that failed, even when the
    file is as big as the comic should be), a gzip or tar, a picture."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as fh:
            head = fh.read(512)
    except OSError:
        return NOT_COMIC
    kinds = ((b"7z\xbc\xaf\x27\x1c", "a 7-Zip archive: re-pack it as CBZ"), (b"\x1f\x8b", "a gzip file"), (b"BZh", "a bzip2 file"),
             (b"\xfd7zXZ", "an xz file"), (b"\xff\xd8\xff", "a JPEG picture"), (b"\x89PNG", "a PNG picture"), (b"GIF8", "a GIF picture"))
    what = "an empty file: a copy that did not finish?" if size == 0 else next((text for magic, text in kinds if head.startswith(magic)), None)
    if what is None and head[257:262] == b"ustar":
        what = "a tar archive: re-pack it as CBZ"
    if what is None and b"**ACE**" in head[:16]:
        what = "an ACE archive: re-pack it as CBZ"
    web = head.lstrip()[:15].lower().startswith(WEB_PAGE)
    if what is None and web:
        what = ("a ZIP archive with a web error message in front of it" if zipfile.is_zipfile(path)
                else "a web page or an error message: a download that failed, get it again")
    if what is None and zipfile.is_zipfile(path):
        what = "a ZIP archive with something in front of its first byte (a self-extracting one?)"
    return f"{NOT_COMIC} (it is {what})" if what else NOT_COMIC


def iter_comic_files(root) -> Iterator[str]:
    """Yield absolute paths of comic files below ``root``, sorted.

    Hidden folders (``.bdnex-trash``...) are not searched: what is in them is not part of the collection.
    """
    # os.walk reads the kind of each entry from the directory listing itself: no stat() per file, which is what makes a folder of thousands on a network mount slow.
    paths, odd = [], []
    for folder, dirs, names in os.walk(os.fspath(root)):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for name in names:
            if name.lower().endswith(COMIC_EXTENSIONS):
                path = os.path.join(os.path.abspath(folder), name)
                try:
                    path.encode("utf-8")
                except UnicodeEncodeError:  # (an old name in another encoding: the library cannot hold it, and one such file stopped the whole scan)
                    odd.append(path)
                else:
                    paths.append(path)
    if odd:
        logger.warning("%d file(s) skipped: the name is not valid UTF-8 (rename them, for example with `convmv`), first: %s", len(odd), os.fsencode(odd[0]).decode("utf-8", "replace"))
    yield from sorted(paths)


def changing(path, seconds: float, now: Optional[float] = None) -> bool:
    """Was the file written to in the last ``seconds``? A file that is still being copied is: its modification time moves, and its change time (which
    a copy cannot set back, whatever it does to the modification time) too. A file that cannot be looked at counts as changing."""
    if seconds <= 0:
        return False
    try:
        stat = os.stat(path)
    except OSError:
        return True
    return (time.time() if now is None else now) - max(stat.st_mtime, stat.st_ctime) < seconds


def _count_images(names) -> int:
    return sum(1 for n in names if n.lower().endswith(IMAGE_EXTENSIONS))


def _embedded(archive, names) -> Optional[dict]:
    """The simple fields of the ComicInfo.xml inside an archive (``None``: none, or unreadable)."""
    from bdnex.organizer.comicinfo import parse_xml

    name = next((n for n in names if os.path.basename(n).lower() == "comicinfo.xml"), None)
    if name is None:
        return None
    try:
        return parse_xml(archive.read(name)) or None
    except Exception as err:  # a broken ComicInfo.xml must not make the file unreadable
        logger.debug(f"{name} could not be parsed: {err}")
        return None


def _pdf_embedded(doc) -> Optional[dict]:
    """The simple fields of the ``ComicInfo.xml`` attached to a PDF (``bdnex write`` attaches it): ``None`` if none."""
    from bdnex.organizer.comicinfo import parse_xml

    try:
        name = next((n for n in doc.embfile_names() if os.path.basename(n).lower() == "comicinfo.xml"), None)
        return parse_xml(doc.embfile_get(name)) or None if name else None
    except Exception as err:  # a broken attachment must not make the PDF unreadable
        logger.debug(f"the ComicInfo.xml attached to the PDF could not be read: {err}")
        return None


UNRAR_TEST_TIMEOUT = 3600  # seconds: a very big archive on a slow disk; past this the answer is "do not know"


def _unrar_test(path: str) -> Optional[str]:
    """What ``unrar t`` says about a RAR: ``""`` (all good), the reason it is damaged, or ``None`` (no ``unrar``, or no clear answer).

    One process reads the whole archive, where reading it page by page through ``rarfile`` starts one per page: several times
    faster, and it also sees a header that was cut short, which the listing does not show. Its exit codes: 0 good, 1 a warning
    (not a damage), 2 a fatal error, 3 a wrong checksum; 10 (nothing to test), 11 (a password) and the rest say nothing."""
    import shutil
    import subprocess

    import rarfile

    tool = shutil.which(rarfile.UNRAR_TOOL)
    if not tool or os.path.basename(tool).lower().removesuffix(".exe") != "unrar":
        return None
    try:
        done = subprocess.run([tool, "t", "-idq", "-p-", "-y", "--", path], capture_output=True, text=True, errors="replace",
                              timeout=UNRAR_TEST_TIMEOUT, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as err:
        logger.debug(f"unrar t failed to run on {path}: {err}")
        return None
    if done.returncode in (0, 1):
        return ""
    if done.returncode in (2, 3):
        lines = [line.strip() for line in (done.stderr or done.stdout).splitlines() if line.strip()]
        return "; ".join(lines[-2:])[:200] or "unrar found a damage"
    return None


def _first_unreadable(rf) -> Optional[str]:
    """The first member of a RAR that does not read back whole (``None``: all do), like ``ZipFile.testzip``.

    A RAR lists its members from headers, so a file cut short still opens and names every page: only reading the
    data shows it (``Failed the read enough data``). Read in pieces, so a big page is never held whole."""
    for info in rf.infolist():
        if info.is_dir():
            continue
        try:
            with rf.open(info) as member:
                while member.read(1 << 20):
                    pass
        except Exception as err:
            logger.debug(f"{info.filename}: {err}")
            return info.filename
    return None


def inspect_file(path) -> FileInfo:
    """Return format, size, page count and integrity of a comic file.

    Never raises on a broken archive: it is reported as ``corrupted``.
    """
    path = os.path.abspath(path)
    stat = os.stat(path)
    fmt = detect_format(path)
    page_count = None
    corrupted = False
    has_metadata = False
    embedded = None
    readable = True
    problem = None

    try:
        if fmt == "cbz":
            with zipfile.ZipFile(path) as zf:
                bad = zf.testzip()
                if bad is not None:
                    corrupted, problem = True, f"page {bad} failed its checksum"
                names = zf.namelist()
                page_count = _count_images(names)
                has_metadata = any(os.path.basename(n) == "ComicInfo.xml" for n in names)
                embedded = _embedded(zf, names)
        elif fmt == "cbr":
            with rartool.RarFile(path) as rf:
                tested = _unrar_test(path)
                if tested is None:  # no `unrar` to ask: read every page back ourselves
                    bad = _first_unreadable(rf)
                    tested = f"page {bad} can not be read" if bad is not None else ""
                if tested:
                    corrupted, problem = True, tested
                names = rf.namelist()
                page_count = _count_images(names)
                has_metadata = any(os.path.basename(n) == "ComicInfo.xml" for n in names)
                embedded = _embedded(rf, names)
        elif fmt == "pdf":
            import pymupdf

            with pymupdf.open(path) as doc:
                page_count = doc.page_count
                embedded = _pdf_embedded(doc)
                has_metadata = embedded is not None
        else:
            fmt = "unknown"
            corrupted, readable, problem = True, False, not_a_comic(path)
    except Exception as err:  # broken archive, missing unrar tool, ...
        logger.warning(f"{path} could not be read: {err}")
        corrupted, readable, problem = True, False, f"can not be opened: {err}"
        fmt = fmt or "unknown"

    dpi = None
    if readable and not corrupted:
        from bdnex import quality

        dpi = quality.measure(path, fmt)
    return FileInfo(path=path, format=fmt, size=stat.st_size, mtime=stat.st_mtime,
                    page_count=page_count, corrupted=corrupted, has_metadata=has_metadata,
                    readable=readable, problem=problem, embedded=embedded, dpi=dpi)


def read_embedded(path) -> Optional[dict]:
    """The simple fields of a file's own ComicInfo.xml (``None``: no such file, no ComicInfo.xml, or unreadable)."""
    try:
        fmt = detect_format(path)
        if fmt == "cbz":
            with zipfile.ZipFile(path) as archive:
                return _embedded(archive, archive.namelist())
        if fmt == "cbr":
            with rartool.RarFile(path) as archive:
                return _embedded(archive, archive.namelist())
        if fmt == "pdf":
            import pymupdf

            with pymupdf.open(path) as doc:
                return _pdf_embedded(doc)
    except Exception as err:
        logger.debug(f"{path}: no readable ComicInfo.xml ({err})")
    return None
