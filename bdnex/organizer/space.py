"""How much disk a ``write`` / ``move`` / ``convert`` / ``repair`` run needs, worked out by its preview.

Nothing is read for it: the preview only knows sizes and which disk each file is on. The numbers are an **estimate** (a new CBZ is taken to be as big
as the file it comes from; a PDF whose pages must be drawn can come out bigger), good enough to say "this will not fit" before a long run starts.

Two numbers per file: the room it needs *while it is worked* (the new archive is built beside the old one: ``peak``) and what it still holds *when it is
done* (``stays``): a converted file leaves its original behind, in the trash or beside it, until you empty the trash. Over a run the second adds up;
the first does not, because files are done one after the other. ``erasable`` is the part of ``stays`` that ``--erase-originals`` would give back.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Iterable

from bdnex import fileops


@dataclass(frozen=True)
class Cost:
    """What one file costs on the disk it lands on."""
    disk: int       # ``st_dev`` of that disk
    where: str      # a folder on it
    peak: int       # bytes needed while this file is worked
    stays: int      # bytes still taken when it is done
    erasable: int = 0  # part of ``stays`` that deleting the original at once would give back


@dataclass
class Disk:
    """A disk the run writes to: what it needs and what it has."""
    where: str       # its mount point, to name it
    free: int
    keep: int        # ``write.min_free_space``: never used
    peak: int = 0    # the most any one file needs while it is worked
    stays: int = 0   # what the whole run leaves taken
    erasable: int = 0
    trash: int = 0   # what the trash already holds on this disk
    files: int = 0

    @property
    def needed(self) -> int:
        return self.stays + self.peak + self.keep

    @property
    def short(self) -> int:
        """Bytes missing (0: it fits)."""
        return max(0, self.needed - self.free)

    @property
    def short_if_erased(self) -> int:
        return max(0, self.needed - self.erasable - self.free)


def existing_folder(path: str) -> str:
    """The folder that holds ``path``, or the nearest one that exists (the destination of a file may not exist yet)."""
    folder = os.path.abspath(str(path))
    while folder and not os.path.exists(folder):
        parent = os.path.dirname(folder)
        if parent == folder:
            break
        folder = parent
    return folder if os.path.isdir(folder) else os.path.dirname(folder)


def mount_point(path: str) -> str:
    """The top folder of the disk that holds ``path`` (``/mnt/comics``, ``/``): what a person calls the disk."""
    folder = os.path.abspath(existing_folder(path))
    device = os.stat(folder).st_dev
    while True:
        parent = os.path.dirname(folder)
        if parent == folder or os.stat(parent).st_dev != device:
            return folder
        folder = parent


def report(costs: Iterable[Cost], settings, library) -> list[Disk]:
    """The needs of a run, disk by disk, next to the room each has (and what its trash holds, which emptying would free)."""
    keep = settings.write.min_free_space * 1024 * 1024
    disks: dict[int, Disk] = {}
    for cost in costs:
        disk = disks.get(cost.disk)
        if disk is None:
            disk = disks[cost.disk] = Disk(mount_point(cost.where), fileops.free_space(cost.where), keep)
        disk.peak = max(disk.peak, cost.peak)
        disk.stays += cost.stays
        disk.erasable += cost.erasable
        disk.files += 1
    for entry in library.trash_entries():
        try:
            device = os.stat(existing_folder(entry["trash_path"])).st_dev
        except OSError:
            continue
        if device in disks and os.path.exists(entry["trash_path"]):
            disks[device].trash += entry.get("size") or 0
    return sorted(disks.values(), key=lambda d: d.where)
