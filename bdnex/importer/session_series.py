"""The part of an import that takes a folder for a series: its files vote for one, and the person is asked when it is not obvious."""

from __future__ import annotations

import os

from bdnex.importer import folders
from bdnex.importer.session_types import NeedsTerminal, PARTIAL, SkipFolder, TAGGED
FOLDER_SAID_EVERY = 10  # files of a folder matched between two words of progress


class FolderSeries:
    """Methods of :class:`~bdnex.importer.session.ImportSession` (a mixin: it keeps no state of its own)."""

    # ------------------------------------------------------- folders are series
    @staticmethod
    def _read(stream, ready: dict, wanted: list[str]) -> dict:
        """Take matches from the stream (in file order) until every wanted file has its own."""
        while any(path not in ready for path in wanted):
            path, found = next(stream)
            ready[path] = found
        return ready

    def _read_folder(self, stream, ready: dict, group: list[str]) -> None:
        """:meth:`_read` for a whole folder, saying how far it is: a folder of a hundred files takes minutes, and without a word the run looks stuck
        on its first file."""
        if len(group) < FOLDER_SAID_EVERY:
            self._read(stream, ready, group)
            return
        self.progress(f"  first matching the {len(group)} files of this folder, to see whether they are one series...")
        for done in range(FOLDER_SAID_EVERY, len(group), FOLDER_SAID_EVERY):
            self._read(stream, ready, group[:done])
            self.progress(f"  ... {done}/{len(group)}")
        self._read(stream, ready, group)

    def _folder_decision(self, group: list[str], ready: dict) -> dict[str, tuple]:
        """For a folder with several files: ``{file: (album, score, why)}`` for the ones that are a series.

        A folder whose names make it obvious (every file has its own volume number and they start alike) is
        taken for a series; otherwise the user is asked, unless ``import.series: always``. The series is
        found by letting the files vote (see :mod:`bdnex.importer.folders`). When the user says only some of
        the files belong to it, the ones left over are looked at as the next series, and so on.
        """
        paths = [path for path in group if not isinstance(ready[path], Exception)]
        decided: dict[str, tuple] = {}
        while len(paths) > 1:
            mapping, paths = self._one_series(paths, ready, first=not decided and len(paths) == len(group))
            decided.update(mapping)
        return decided

    def _one_series(self, paths: list[str], ready: dict, first: bool) -> tuple[dict, list[str]]:
        """-> (``{file: (album, score, why)}`` of one series, the files left for another look)."""
        kind = folders.classify(paths)
        if first and kind in (None, folders.VERSIONS):  # versions of one album are the duplicate dialog's business
            return {}, []
        proposal = folders.propose_series(self.source, paths, {path: ready[path] for path in paths})
        if proposal is None:
            return {}, []
        left: list[str] = []
        if self.series_mode == "always" or (first and kind == folders.SERIES and proposal.solid):
            self.progress(f"Series folder {folders.folder_name(paths)}: {len(paths)} files, "
                          f"{proposal.covered} found by volume in \"{proposal.name}\"")
        else:
            self._series_asked.add(os.path.dirname(paths[0]))  # you are asked about this folder once
            answer = self._ask_series(paths, proposal)
            if answer == "skip":
                raise SkipFolder(paths[0])
            if answer == "choose":
                paths, left = self._choose_files(paths, proposal)
                if not paths:
                    return {}, []  # nothing ticked: match every file by itself (and never loop on the same files)
                proposal = folders.propose_series(self.source, paths, {path: ready[path] for path in paths}) \
                    if len(paths) > 1 else None
                if proposal is None:
                    return {}, left
            elif answer != "series":
                return {}, []
        why = f"series \"{proposal.name}\""
        mapping = {path: (candidate, next((m.score for m in ready[path] if m.candidate == candidate), None), why)
                   for path, candidate in proposal.mapping.items()}
        return mapping, left

    def _choose_files(self, paths: list[str], proposal) -> tuple[list[str], list[str]]:
        """The user ticks the files that belong to the series: -> (ticked, the others)."""
        pick = getattr(self.prompter, "pick_files", None)
        ticked = pick(folders.folder_name(paths), paths, folders.likely_members(proposal, paths)) if pick else list(paths)
        ticked = [path for path in paths if path in set(ticked)]
        return ticked, [path for path in paths if path not in set(ticked)]

    def _series_from_choice(self, path: str, result, rest: list[str], ready: dict, stream):
        """You picked an album of a series by hand for one file of a folder whose files were not taken for a series:
        offer that series for the other files, by volume number. ``{file: (album, score, why)}``, ``"skip"`` (skip the
        folder), or ``None`` (nothing to offer, or you said no)."""
        folder = os.path.dirname(path)
        ask = getattr(self.prompter, "confirm_same_series", None)
        if (ask is None or self.pretend or self.auto == "all" or self.series_mode == "never" or folder in self._series_asked
                or result.outcome not in (TAGGED, PARTIAL) or result.album_id is None):
            return None
        series = self.library.series_of_album(result.album_id)
        if series is None:
            return None  # a one-shot: there is no series to offer
        self._read(stream, ready, rest)
        matches = {p: ready[p] for p in rest if not isinstance(ready[p], Exception)}
        proposal = folders.propose_for_series(self.source, series[0], series[1], rest, matches)
        if proposal is None:
            return None
        self._series_asked.add(folder)
        first = os.path.basename(path)
        try:
            answer = ask(folders.folder_name(rest), rest, proposal, first)
        except NeedsTerminal:
            return None
        why = f'series "{series[1]}" (from {first})'
        mapping = {p: (candidate, next((m.score for m in matches.get(p, []) if m.candidate == candidate), None), why)
                   for p, candidate in proposal.mapping.items()}
        if answer == "skip":
            return "skip"
        if answer == "choose":
            ticked = self._choose_files(rest, proposal)[0]
            return {p: m for p, m in mapping.items() if p in ticked}
        return mapping if answer == "series" else None

    def _ask_series(self, paths: list[str], proposal) -> str:
        """``series``, ``each``, ``choose`` or ``skip``. Nobody to ask (preview, ``--auto=all``, no prompter, no terminal): ``each``."""
        ask = getattr(self.prompter, "confirm_series", None)
        if ask is None or self.pretend or self.auto == "all":
            return "each"
        try:
            return ask(folders.folder_name(paths), paths, proposal)
        except NeedsTerminal:
            return "each"
