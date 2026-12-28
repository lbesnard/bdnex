"""The part of an import that looks at each file's cover and at whether its match makes sense.

After an album's page is read the album's cover is kept as a file, the file's own cover is compared with it
(``cover.check``), and the match is weighed against what the page says (:mod:`bdnex.importer.confirm`): a match that
looks wrong is flagged for ``bdnex review``, never unlinked on its own.
"""

from __future__ import annotations

import logging
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

from bdnex.importer import confirm, covers
from bdnex.library import editions
from bdnex.importer.session_types import SKIPPED, ImportResult, NeedsTerminal, album_label

logger = logging.getLogger(__name__)


class CoverPass:
    """Methods of :class:`~bdnex.importer.session.ImportSession` (a mixin: it keeps no state of its own)."""

    # ------------------------------------------------------------- covers
    def _queue_cover(self, result: ImportResult) -> None:
        """A complete album's cover is wanted: download it *now*, in a worker thread, while the other files are still
        being matched (a plain request; the thread writes the picture file and touches no database). The file's own
        cover is compared with it as soon as it is here (:meth:`_take_covers`), the rest at the end of the run."""
        album = self.library.get_album(result.album_id) if result.album_id is not None else None
        fetch = getattr(self.source, "fetch_cover", None)
        if (album is None or fetch is None or self.pretend or self.recache or not self.settings.cover.download
                or not album.get("cover_url") or self._kept_cover(album) is not None):
            self._covers.append(result)  # nothing to download (already saved, or not wanted): the end of the run compares
            return
        key = (album["source"], album["source_id"])
        future = self._cover_futures.get(key)  # another file of the same album (a spare version, a duplicate): the same download
        if future is None:
            if self._cover_pool is None:
                self._cover_pool = ThreadPoolExecutor(max_workers=self._cover_workers(), thread_name_prefix="bdnex-cover")
            future = self._cover_futures[key] = self._cover_pool.submit(
                self._save_cover_file, fetch, album["cover_url"], album["source"], album["source_id"], self._early)
        self._cover_jobs.append((result, future))

    def _cover_workers(self) -> int:
        """Covers downloaded at once: as many as pages (one per endpoint), at least 2, at most 4 (a cover is a plain request from this
        machine; every request still waits its own polite delay, so more of them is faster, not more insistent)."""
        return max(2, min(4, int(getattr(self.source, "parallel", 2) or 2)))

    def _save_cover_file(self, fetch, url: str, source: str, source_id: str, early=None) -> None:
        """Worker thread: request the cover and keep it as a file (the library learns of it from the main thread). A cover already
        requested while its page downloaded is used when the page named that very address."""
        data = early.guessed_cover(source_id, url) if early is not None else None
        if data is None:
            data = fetch(url)
        covers.check_cover_image(data)  # never keep what is not a picture
        covers.save_cover(self.settings.cover_path, source, source_id, data)

    def _take_covers(self, final: bool = False, tick=lambda result: None) -> None:
        """Weigh the covers that arrived. Before the end nothing is asked (a cover that differs is flagged for
        ``bdnex review``): a question must not cut into the matching. ``tick(result)`` is told of each one dealt with."""
        ready = [job for job in self._cover_jobs if final or job[1].done()]
        if not ready:
            return
        self._cover_jobs = [job for job in self._cover_jobs if job not in ready]
        self._ask_covers = final
        try:
            for result, future in ready:
                try:
                    future.result()
                except (covers.CoverError, *self.source.fetch_errors) as err:
                    result.note = "; ".join(n for n in (result.note, f"cover not downloaded: {err}") if n)
                    self.detail(f"    cover not downloaded: {os.path.basename(result.path)}: {err}")
                    self._cover_failed += 1
                    tick(result)
                    continue
                except Exception as err:  # a cover is a help, never a reason to stop the import
                    logger.debug(f"{result.path}: cover not downloaded ({err})")
                    self._cover_failed += 1
                    tick(result)
                    continue
                self._check_cover(result)
                tick(result)
        finally:
            self._ask_covers = True

    def _drop_covers(self) -> None:
        """Stop means stop: forget the covers still waiting (the next `--fetch` gets them)."""
        self._covers = []
        self._cover_jobs = []
        self._cover_futures = {}
        stop = getattr(self.source, "stop_requests", None)
        if stop:
            stop()  # the waiting threads would keep the program from exiting until their polite delay ended
        if self._cover_pool is not None:
            self._cover_pool.shutdown(wait=False, cancel_futures=True)
            self._cover_pool = None

    def _check_covers(self) -> None:
        """Save and compare the covers of complete albums that were not part of this run's fetching: downloaded in a few threads at
        once (a plain request each, politely spaced), a progress bar with the time left, and a line to say how it went."""
        waiting, self._covers = self._covers, []
        for result in waiting:
            self._queue_cover(result)  # what has to be downloaded goes to the threads; what needs no download is back in self._covers
        direct, self._covers = self._covers, []
        total = len(self._cover_jobs) + len(direct)
        if not total:
            return
        self._cover_failed = 0
        workers = self._cover_workers() if self._cover_jobs else 1
        self.phase("covers", f"Saving and comparing {total:,} cover(s) with their albums' ({workers} at a time, each request politely spaced; "
                             "Ctrl-C stops, `bdnex import --fetch` goes on)")
        bar = self.bar(total, "Covers") if self.bar else None

        def tick(result) -> None:
            if bar:
                bar.update(os.path.basename(result.path)[:50] if self.verbosity >= 1 else "")  # (by default no line of its own for a file that is fine)

        try:
            self._take_covers(final=True, tick=tick)
            for result in direct:
                self._check_cover(result)
                tick(result)
        except KeyboardInterrupt:
            self._stopped = True  # stop means stop: no cover vote afterwards (its requests are refused now, and would end in a traceback)
            self._drop_covers()
            self.progress("Interrupted: the other covers are downloaded by the next `bdnex import --fetch`.")
        finally:
            if bar:
                bar.finish()
            if self._cover_pool is not None:
                self._cover_pool.shutdown(wait=False)
                self._cover_pool = None
        if self._cover_failed:
            self.progress(f"Covers: {total - self._cover_failed:,} done, {self._cover_failed:,} not downloaded "
                          "(`-v` says why; the next `bdnex import --fetch` tries again)")
        else:
            self.progress(f"Covers: all {total:,} done.")

    def _cover_missing(self, album: dict) -> bool:
        """Should this album's cover be downloaded (``cover.download``) and is it not there?"""
        if not self.settings.cover.download or not album.get("cover_url"):
            return False
        return self._kept_cover(album) is None

    def _kept_cover(self, album: dict) -> Optional[Path]:
        """The saved cover file of an album, if there is one. A file from an earlier library (the album was
        forgotten by `bdnex reset`, the folder was kept) is taken up again."""
        kept = album.get("cover_file")
        if kept and (self.settings.cover_path / kept).exists():
            return self.settings.cover_path / kept
        found = covers.find_cover(self.settings.cover_path, album["source"], album["source_id"])
        if found is not None and not self.pretend:
            self.library.set_cover_file(album["id"], found)
            album["cover_file"] = found
        return self.settings.cover_path / found if found else None

    def _cover_bytes(self, album: dict) -> Optional[bytes]:
        """The album's cover: the saved file, else downloaded now (and saved when ``cover.download``)."""
        kept = self._kept_cover(album)
        if kept is not None and not self.recache:
            data = kept.read_bytes()
            try:
                covers.check_cover_image(data)
                return data
            except covers.CoverError:  # a bad file left by an earlier run (an error page saved as a picture)
                if not self.pretend:
                    kept.unlink(missing_ok=True)
                    self.library.set_cover_file(album["id"], None)
                    album["cover_file"] = None
        fetch_image = getattr(self.source, "cover_image", None)
        if fetch_image is None or not album.get("cover_url"):
            return None
        data = fetch_image(album["cover_url"], recache=self.recache)
        covers.check_cover_image(data)  # never keep (or compare) what is not a picture
        if data and self.settings.cover.download and not self.pretend:
            relative = covers.save_cover(self.settings.cover_path, album["source"], album["source_id"], data)
            self.library.set_cover_file(album["id"], relative)
            album["cover_file"] = relative
        return data

    def _confirm(self, result: ImportResult) -> None:
        """Weigh the match with what the album page says (credits, year, volume, the file's own tags): a match that
        looks wrong is flagged for ``bdnex review`` with the reason, and left in place."""
        path = result.path
        album, row = (self.library.get_album(result.album_id) if result.album_id else None), self.library.get_file(path)
        if not album or row is None or self.pretend or album["extra"].get("partial") or row.get("review"):
            return
        if self.pinned is not None:  # `--album`: you chose this album; a doubt of ours is not a reason to send you back to it
            return
        try:  # (a partial album has no page to weigh against; a flag already there says why)
            embedded = row.get("embedded") or None
            evidence = confirm.judge(path, album, embedded)
        except (ValueError, TypeError, AttributeError) as err:
            logger.debug(f"{result.path}: match not weighed ({err})")
            return
        if confirm.worth_a_look(evidence):
            self.library.flag_review(path, confirm.review_reason(evidence))
            result.note = "; ".join(n for n in (result.note, f"the match looks {evidence.verdict}: `bdnex review` to look at it") if n)

    def _is_another_edition(self, result: ImportResult, album: dict, local: bytes, beats: float = 0.0) -> bool:
        """The file's cover is not surely the album's (the original's) and may be a reprint's: weigh it against all the album's editions. When one of
        them is clearly it, the file is that edition (kept with the file). When it is one of them but not clear which, the closest is used and the file is
        flagged for ``bdnex review``; when a cover did not come, none is recorded. ``True`` in both cases: the album is right, nothing else is to be said. ``beats``: the score of the
        cover the site shows, when it is alike enough to pass the check."""
        if self.pretend or not self.settings.cover.download:
            return False
        row = self.library.get_file(result.path) or {}
        if editions.picked_by_hand(self.library, row) or (self.pinned is not None and row.get("edition")):
            return True  # you chose the edition earlier: nothing here changes it
        try:
            options = editions.editions_of(self.library, album)
            if len(options) < 2:
                return False
            fetch = getattr(self.source, "fetch_cover", None)
            if fetch is not None:
                editions.download_covers(self.settings, self.source, album, options, stop=lambda: self._cover_off)
            missing = len(editions.missing_covers(self.settings, album, options))
            ranked = editions.rank(self.settings, album, options, local, row.get("page_count"))
        except (covers.CoverError, OSError, *self.source.fetch_errors) as err:
            logger.debug(f"{result.path}: editions not weighed ({err})")
            return False
        best, alike = editions.suggest(ranked), editions.tied(ranked)
        first = next((r for r in ranked if r.edition is options[0]), None)
        original = max(beats, (first.score if first else None) or 0.0)
        floor = self.settings.cover.match_percentage
        if first is None or first.score is None:  # the original could not be weighed among the others: they must lead the cover the site shows
            floor = max(floor, beats + editions.LEAD if beats else 0.0)
        if not alike or (best or alike[0]).score < floor:
            return False
        if best is None:
            if alike[0].score - original < editions.LEAD:  # the original is one of those that look alike: nothing says the file is another edition
                return False
            used = next((r for r in alike if str(r.edition["id"]) == str(row.get("edition"))), alike[0])  # (the one of an earlier run stays: they are a hair apart)
            self.library.set_file_fields(result.path, edition=str(used.edition["id"]), cover_score=used.score)
            return self._edition_unclear(result, row, editions.too_alike(ranked, used))
        if best.edition is options[0] and beats:  # the original, as the album says already: nothing to record
            if missing and best.score < editions.SURE:
                result.note = "; ".join(n for n in (result.note, f"{missing} edition cover(s) did not download: another edition may be closer") if n)
            return False
        name = editions.name(best.edition)
        if missing and best.score < editions.SURE:  # a cover that did not come could be the right one
            return self._edition_unclear(result, row, f"closest to {name} ({best.score:.0f}%), but {missing} edition cover(s) did not download")
        self.library.set_file_fields(result.path, edition=str(best.edition["id"]), cover_score=best.score)
        if (row.get("review") or "").startswith(editions.UNCLEAR):
            self.library.clear_review(result.path)  # an earlier run could not tell; this one can
        self.detail(f"    cover: {best.score:.0f}%  the {name} edition  {os.path.basename(result.path)}")
        result.note = "; ".join(n for n in (result.note, f"its cover is the {name} edition's ({best.score:.0f}%)") if n)
        return True

    def _edition_unclear(self, result: ImportResult, row: dict, why: str) -> bool:
        """The file is another edition than the original, but which one is yours to say. A flag that is there already is not replaced, and an album
        you pinned is not flagged (as for a cover that differs)."""
        reason = editions.UNCLEAR + why
        if self.pinned is None and (not row.get("review") or row["review"].startswith(editions.UNCLEAR)):
            self.library.flag_review(result.path, reason)
        result.note = "; ".join(n for n in (result.note, f"{reason}: `bdnex review` to look at it") if n)
        return True

    def _check_cover(self, result: ImportResult) -> None:
        """Keep the album's cover as a file; and, with ``cover.check``, compare the file's cover with it: below
        ``cover.match_percentage`` it is probably the wrong album. The score is kept with the file
        (``ls --files cover:..40``)."""
        path = result.path
        if result.album_id is None:
            return
        album, row = self.library.get_album(result.album_id), self.library.get_file(path)
        if not album or not album["cover_url"] or row is None:
            return
        try:
            online = self._cover_bytes(album) if (self.settings.cover.download or self.cover_check) else None
        except (covers.CoverError, *self.source.fetch_errors) as err:
            result.note = "; ".join(n for n in (result.note, f"cover not downloaded: {err}") if n)
            return
        if not self.cover_check or self._cover_off:
            return
        try:
            local = covers.front_cover(path, row["format"])
            if not local or not online:
                return
            score = round(covers.sift_similarity(local, online), 1)
        except covers.CoverUnavailable as err:
            self.progress(f"cover.check is on but {err}")
            self._cover_off = True
            return
        except (covers.CoverError, *self.source.fetch_errors) as err:
            result.note = "; ".join(n for n in (result.note, f"cover not compared: {err}") if n)
            return
        self.library.set_file_fields(path, cover_score=score)
        self.detail(f"    cover: {score:.0f}%  {os.path.basename(path)}")  # it arrives later than the match: the name says whose
        threshold = self.settings.cover.match_percentage
        if score >= threshold:
            if score < editions.SURE:  # not surely the original's cover: a reprint with the same drawing passes too, and may be far more alike
                self._is_another_edition(result, album, local, beats=score)
            return
        if self._is_another_edition(result, album, local):
            return
        choice, decided = "keep", False
        asking = self.prompter is not None and self.auto != "all" and not self.pretend and self._ask_covers
        if asking and hasattr(self.prompter, "cover_mismatch"):
            try:
                choice = self.prompter.cover_mismatch(path, album_label(album), score, threshold)
                decided = True  # you looked at it: nothing is left to review
            except NeedsTerminal:
                choice = "keep"
        if choice == "unlink":
            self.library.set_file_album(path, None)
            self.library.log_import(path, SKIPPED, score)
            result.outcome, result.album_id = SKIPPED, None
            result.note = f"cover differs ({score:.0f}% < {threshold:.0f}%): unlinked from {album_label(album)}"
        else:
            if not decided and not self.pretend and self.pinned is None:  # (a pinned album is your choice: the score is kept, no flag)
                self.library.flag_review(path, f"the cover differs from the album's ({score:.0f}% < {threshold:.0f}%)")
            result.note = "; ".join(n for n in (result.note, f"the cover differs from the album's ({score:.0f}% < {threshold:.0f}%)"
                                                + ("" if decided else ": `bdnex review` to look at it")) if n)
