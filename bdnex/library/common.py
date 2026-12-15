"""What the parts of :class:`~bdnex.library.database.Library` share with it."""

from __future__ import annotations

from bdnex.library.hashing import file_md5
from bdnex.library.scan import inspect_file


class LibraryRootError(RuntimeError):
    """The database holds paths relative to the library folder, but no folder is configured."""


def analyse_file(path):
    """``(FileInfo, md5)`` of a comic file: the slow part of registering it (the whole file is read twice). It
    touches no database, so it can run in another process."""
    info = inspect_file(path)
    return info, file_md5(info.path)
