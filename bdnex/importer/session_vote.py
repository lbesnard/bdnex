"""A second chance for the files nobody could decide: their cover votes.

With ``import --auto=all`` (never ask) and ``match.auto_all: strong``, a match in the middle (a score between the two
thresholds, or a strong one with another album close behind) is not applied: the file stays skipped. Its best
candidates are then compared by cover, at the end of the run and at low priority: the cover is evidence the title
score does not use. A candidate wins when its cover looks like the file's (``match.cover_vote_import_min``) and clearly more
than the others'; otherwise the file stays skipped (``bdnex import --skipped`` or ``bdnex candidates`` come back to it).
"""

from __future__ import annotations

import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

from bdnex.formatting import human_duration
from bdnex.importer import covers
from bdnex.importer.matching import Match
from bdnex.importer.session_types import ImportReport
from bdnex.library import editions

logger = logging.getLogger(__name__)

CANDIDATES = 3  # how many of the best candidates are compared first
LEAD = 15.0  # points the winner's cover must be ahead of the next one
LOOKAHEAD = 2  # files whose first covers are requested while the current one is compared
RETRY_MARGIN = 25.0  # a file whose best guess is this far under ``medium_threshold`` at most is voted on at all (--auto=all): the title does not say, the cover may
VOTE_FLOOR = 35.0  # the albums whose covers are compared once a file is in the vote: any that the title says at least something about, whatever ``medium_threshold`` is
# (the right album of a title many albums share can score 46 when another by the same author scores 89: the cover, not the title, tells them apart)


class CoverVote:
    """Methods of :class:`~bdnex.importer.session.ImportSession` (a mixin: its state is ``_undecided``)."""

    def _wants_vote(self) -> bool:
        return bool(self.settings.match.cover_vote and self.cover_check and not self._cover_off and not self.pretend)

    def _queue_vote(self, path: str, matches: list[Match]) -> None:
        if self._wants_vote():
            self._undecided.append((path, matches))

    def _candidate_cover(self, candidate, fetched: dict) -> Optional[bytes]:
        """The cover of a candidate: the saved file when its album is known, else what ``fetched`` got for it."""
        known = self.library.find_album(self.source.name, candidate.source_id)
        album = self.library.get_album(known) if known else None
        kept = self._kept_cover(album) if album else None
        if kept is not None:
            try:
                return kept.read_bytes()
            except OSError:
                return None
        return fetched.get(candidate.source_id)

    def _cover_urls(self, pool: list[Match]) -> dict[str, str]:
        """The cover addresses still to be requested: ``{source id: address}`` (none for a candidate whose cover is saved)."""
        urls = {}
        for match in pool:
            known = self.library.find_album(self.source.name, match.candidate.source_id)
            album = self.library.get_album(known) if known else None
            if album and self._kept_cover(album) is not None:
                continue
            guess = getattr(self.source, "guess_cover_url", None)
            url = (album or {}).get("cover_url") or (guess(match.candidate) if guess else None)
            if url:
                urls[match.candidate.source_id] = url
        return urls

    def _cover_from_page(self, candidate, guessed: str, fetch, fetched: dict) -> None:
        """A cover address that was only a guess (the page was never read) is not there: the page says where the cover is
        (one request, here in the main thread: the page is stored). Everything is best effort."""
        known = self.library.find_album(self.source.name, candidate.source_id)
        if known is not None and (self.library.get_album(known) or {}).get("cover_url"):
            return  # that address was read from the page, not guessed
        read = getattr(self.source, "cover_url_of", None)
        if read is None or fetch is None:
            return
        try:
            real = read(candidate)
            if real and real != guessed:
                data = fetch(real)
                covers.check_cover_image(data)
                fetched[candidate.source_id] = data
        except (covers.CoverError, *self.source.fetch_errors) as err:
            logger.debug(f"{candidate.url}: the cover its page names did not come ({err})")

    def _album_record(self, candidate) -> dict:
        """The album of a candidate as the editions are read from it: its record when it is a full one, else just its address (a partial record, made
        from the album list, has no editions; the page, once read and stored, has)."""
        known = self.library.find_album(self.source.name, candidate.source_id)
        album = self.library.get_album(known) if known else None
        if not album or (album.get("extra") or {}).get("partial"):
            album = {"source": self.source.name, "source_id": candidate.source_id, "url": getattr(candidate, "url", None), "cover_url": None}
        return album

    def _editions_unknown(self, candidate) -> bool:
        """The album has neither its editions stored nor its page: they can only be learnt by reading the page."""
        album = self._album_record(candidate)
        if (album.get("extra") or {}).get("editions") or not album.get("url"):
            return False
        return self.library.cache_get(album.get("source") or self.source.name, "album", album["url"]) is None

    def _best_edition(self, candidate, local: bytes, path: str) -> float:
        """The best similarity of the file's cover with the covers of the candidate's editions (0 when it has none, or when covers are not
        downloaded). The editions' covers are requested one at a time, in the site's order (a plain request each, ``editions.TRY_LIMIT`` at most), and
        the first that is the file's (``cover_vote_import_min`` or more: obviously the right album) ends it: an album with many editions is looked at
        in full, but never further than it takes. A best effort: whatever fails counts as no edition."""
        if not self.settings.cover.download or self._cover_off:
            return 0.0
        try:
            album = self._album_record(candidate)
            options = editions.editions_of(self.library, album)
            if len(options) < 2:
                return 0.0
            fetch = getattr(self.source, "fetch_cover", None)
            enough, best = self.settings.match.cover_vote_import_min, 0.0
            for edition in options[:editions.TRY_LIMIT]:
                if self._cover_off:
                    break
                if fetch is not None:
                    editions.download_covers(self.settings, self.source, album, [edition], limit=1, stop=lambda: self._cover_off)
                best = max([best] + [r.score for r in editions.rank(self.settings, album, [edition], local, None) if r.score is not None])
                if best >= enough:
                    break
        except (covers.CoverError, OSError, *self.source.fetch_errors) as err:
            logger.debug(f"{path}: editions of {candidate.source_id} not weighed ({err})")
            return 0.0
        if best >= self.settings.match.cover_vote_import_min:
            self.detail(f"    cover vote: {os.path.basename(path)}: an edition of {candidate.url.rsplit('/', 1)[-1]} has its cover ({best:.0f}%)")
        return best

    def _prefetch_covers(self, waiting: list, number: int) -> None:
        """While one file is being compared, the first covers of the next ones are already on their way (requests only: the library is read
        here, in the main thread, and the threads fetch)."""
        fetch = getattr(self.source, "fetch_cover", None) or getattr(self.source, "cover_image", None)
        if self._vote_executor is None or fetch is None:
            return
        from bdnex.importer.matching import volumes_for

        for path, matches in waiting[number:number + LOOKAHEAD]:
            for source_id, url in self._cover_urls(self._pool_of(matches, volumes_for(path))).items():
                if url not in self._vote_prefetch and len(self._vote_prefetch) < LOOKAHEAD * CANDIDATES * 2:
                    self._vote_prefetch[url] = self._vote_executor.submit(fetch, url)

    def _fits(self, matches: list[Match], wanted: list) -> list[Match]:
        """The candidates that are not of another volume than the file's: the covers of one series look alike, so the cover of another tome
        would win and be refused (measured on a real run: 4 undecided files in 10 were that), and it would have taken the place of a candidate that could
        win. A candidate with no volume stays (a one-shot, an album the list does not number)."""
        if not wanted:
            return matches
        return [m for m in matches if m.candidate.volume is None or m.candidate.volume in wanted or m.title_number]  # (a number of its title is not its volume)

    def _pool_of(self, matches: list[Match], wanted: list = ()) -> list[Match]:
        """The candidates whose covers are looked at first: the best three from ``medium_threshold``, else (a best guess a little under
        "medium": the title alone does not say, the cover may, and it must still win clearly) from 25 points under it."""
        matches = self._fits(matches, list(wanted))
        return [m for m in matches if m.score >= VOTE_FLOOR][:CANDIDATES]

    def _compare_covers(self, path: str, local: bytes, pool: list[Match]):
        """``(scored, missing)``: ``[(similarity, match)]`` for the candidates of ``pool`` whose cover could be compared, and how many could
        not (a request that failed, a picture with too little detail). ``None`` when nothing can be said at all. A candidate whose cover is
        missing cannot be said to have lost, so the caller lets nobody win then; what was compared is still kept."""
        fetch = getattr(self.source, "fetch_cover", None) or getattr(self.source, "cover_image", None)
        fetched: dict[str, bytes] = {}
        urls = self._cover_urls(pool)
        if urls and fetch is not None:
            own = None if self._vote_executor is not None else ThreadPoolExecutor(max_workers=len(urls), thread_name_prefix="bdnex-vote")
            executor = self._vote_executor or own
            # a cover already requested while the previous file was compared is taken as it is
            futures = {source_id: self._vote_prefetch.pop(url, None) or executor.submit(fetch, url) for source_id, url in urls.items()}
            if own is not None:
                own.shutdown(wait=True)
            for source_id, future in futures.items():
                try:
                    data = future.result()
                    covers.check_cover_image(data)
                    fetched[source_id] = data
                except (covers.CoverError, *self.source.fetch_errors) as err:
                    logger.debug(f"{path}: cover of {urls[source_id]} not compared ({err})")
                    self._cover_from_page(next(m.candidate for m in pool if m.candidate.source_id == source_id),
                                          urls[source_id], fetch, fetched)
        firsts, missing = [], 0  # [(similarity of the cover the site shows, match)]
        for match in pool:
            online = self._candidate_cover(match.candidate, fetched)
            if online is None:
                missing += 1
                continue
            try:
                firsts.append((covers.sift_similarity(local, online), match))
            except covers.CoverUnavailable:
                self._cover_off = True
                return None
            except covers.CoverError as err:
                logger.debug(f"{path}: cover not compared ({err})")
                missing += 1
        if not firsts:
            return None
        enough = self.settings.match.cover_vote_import_min
        if max(sim for sim, _ in firsts) >= enough:
            return firsts, missing  # a cover is the file's: obviously the right album, nothing more to fetch
        # nobody's main cover is the file's, but a reprint's may be: every edition of each album, one album after the other, until one is
        scored, pages = [], iter(())
        try:
            lagging = [m.candidate.url for _, m in firsts if self._editions_unknown(m.candidate)]
            if lagging:
                pages = self._read_pages(lagging)  # the albums' pages that are not stored, several at a time; the editions are in them
            found = 0.0
            for similarity, match in firsts:
                if found >= enough:  # an earlier album has a cover that is the file's: no more to fetch for the others
                    scored.append((similarity, match))
                    continue
                if lagging and self._editions_unknown(match.candidate):
                    next(pages, None)  # (the pages come in the order of the albums: this one is in the library when it has come)
                similarity = max(similarity, self._best_edition(match.candidate, local, path))
                found = max(found, similarity)
                scored.append((similarity, match))
        except covers.CoverUnavailable:
            self._cover_off = True
            return None
        finally:
            if hasattr(pages, "close"):
                pages.close()  # (the pages not asked for are not waited for)
        return scored, missing

    def _read_pages(self, urls: list):
        """The album pages of ``urls``, downloaded several at a time (as many as the endpoints) and stored in the library by this thread as each is
        asked for; ``next()`` waits for the next one. A page that fails is only a page whose editions are not known."""
        prefetch = getattr(self.source, "prefetch", None)
        if prefetch is None:
            return iter(())
        return prefetch(urls)

    def _undecided_by_cover(self, pool: list[Match], scored: list, said: str, wanted: list):
        """No candidate wins: say why, and keep the best guess by title as a weak link when its own cover is at least weakly alike and not far
        behind the best cover (and is not of another volume than the file's). Always ``None``."""
        self._vote_said = said
        best = scored[0][0]
        top = next(((sim, m) for sim, m in scored if m is pool[0]), None)
        if top and top[0] >= self.settings.cover.match_percentage and top[0] >= best - LEAD:
            volume = top[1].candidate.volume
            if not (wanted and volume is not None and volume not in wanted):
                self._vote_weak = (top[1].candidate, top[1].score, top[0])
        return None

    def _deeper(self, path: str, matches: list[Match]) -> list[Match]:
        """The candidates the vote may look at: the matcher keeps five, but the vote compares up to ``cover_vote_tries`` covers, and the right album of
        a title many albums share is often sixth or seventh on the title alone (measured: 2 files in 100 are at ranks 6 to 12). Offline, no request."""
        from bdnex.importer.matching import Match, find_matches

        depth = self.settings.match.cover_vote_tries
        if len(matches) >= depth or not hasattr(self.source, "candidates") or not all(isinstance(m, Match) for m in matches):
            return matches
        try:
            longer = find_matches(self.source, path, limit=depth)
        except Exception as err:  # (a list that cannot be made longer is the list there is)
            logger.debug(f"{path}: no deeper list for the vote ({err})")
            return matches
        known = {m.candidate.source_id for m in matches}
        return [*matches, *(m for m in longer if m.candidate.source_id not in known)]  # (the list the run decided on stays as it was: only appended to)

    def _vote(self, path: str, matches: list[Match]):
        """``(candidate, score, similarity)`` of the candidate whose cover wins, or ``None``."""
        settings = self.settings.match
        self._vote_said = None
        self._vote_weak = None  # (candidate, score, similarity): the best guess, linked for review when its cover is only weakly alike
        from bdnex.importer.matching import volumes_for

        wanted = volumes_for(path)
        matches = self._deeper(path, matches)
        pool = self._pool_of(matches, wanted)
        if not pool:
            return None
        row = self.library.get_file(path)
        local = covers.front_cover(path, (row or {}).get("format") or os.path.splitext(path)[1].lstrip(".").lower())
        if not local:
            return None
        compared = self._compare_covers(path, local, pool)
        if compared is None:
            return None
        scored, missing = compared
        if max(sim for sim, _ in scored) < settings.cover_vote_import_min:  # every cover so far is another book's: try the next candidates, as one does by hand
            tried = {id(m) for m in pool}
            rest = [m for m in self._fits(matches, wanted) if id(m) not in tried and m.score >= VOTE_FLOOR][:max(0, settings.cover_vote_tries - len(pool))]
            while rest and max(sim for sim, _ in scored) < settings.cover_vote_import_min:  # three at a time, and no more as soon as one cover looks like the file's
                wave, rest = rest[:CANDIDATES], rest[CANDIDATES:]
                self.detail(f"    cover vote: none of the {len(scored) + missing} covers so far is the file's, trying {len(wave)} more")
                extra = self._compare_covers(path, local, wave)  # (one that fails costs only its own cover, not what was compared before)
                if extra is None:
                    missing += len(wave)
                    break
                scored += extra[0]
                missing += extra[1]
        scored.sort(key=lambda pair: -pair[0])
        best, winner = scored[0]
        second = scored[1][0] if len(scored) > 1 else 0.0
        if missing:  # a cover that did not come could be the right one: nobody wins on the others' word
            self.detail(f"    cover vote: {missing} cover(s) did not come for {os.path.basename(path)}: left undecided")
            return self._undecided_by_cover(pool, scored, f"cover vote: {len(scored)} cover(s) compared, {missing} did not come (best {best:.0f}%)", wanted)
        if wanted and winner.candidate.volume is not None and winner.candidate.volume not in wanted:
            self.detail(f"    cover vote: the best cover is of tome {winner.candidate.volume}, the file says {wanted[0]}: left undecided")
            # covers of one series look alike (logo, layout): the cover does not outweigh a wrong volume; the title's best guess may still be linked to look at
            return self._undecided_by_cover(pool, scored, f"cover vote: the best cover is of tome {winner.candidate.volume}, the file says {wanted[0]}", wanted)
        if best < settings.cover_vote_import_min or best - second < LEAD:
            self.detail(f"    cover vote: no clear winner for {os.path.basename(path)} (best cover {best:.0f}%, next {second:.0f}%)")
            return self._undecided_by_cover(pool, scored, f"cover vote: {len(scored)} cover(s) compared, none clearly the file's (best {best:.0f}%, next {second:.0f}%)", wanted)
        return winner.candidate, winner.score, best

    def _cover_votes(self, report: ImportReport) -> None:
        """The low-priority pass: decide, by cover, the files the run left undecided."""
        waiting, self._undecided = self._undecided, []
        if not waiting or not self._wants_vote():
            return
        self.phase("vote", f"Comparing covers to decide {len(waiting)} undecided file(s) (several covers each; Ctrl-C stops, "
                           "`bdnex import --skipped` tries again)")
        decided, started = 0, time.monotonic()
        self._vote_executor = ThreadPoolExecutor(max_workers=LOOKAHEAD * CANDIDATES, thread_name_prefix="bdnex-vote")
        try:
            for number, (path, matches) in enumerate(waiting, start=1):
                self._prefetch_covers(waiting, number)
                if number == 1 or number % 10 == 0:
                    left = f"  about {human_duration((time.monotonic() - started) / (number - 1) * (len(waiting) - number + 1))} left" if number > 5 else ""
                    self.progress(f"  cover vote [{number}/{len(waiting)}] {100 * number // len(waiting)}%{left}, {decided} decided")
                winner = self._vote(path, matches)
                weak = False
                if winner is None and self._vote_weak is not None:
                    winner, weak = self._vote_weak, True  # not confirmed by its cover, not contradicted either: linked, and flagged for `bdnex review`
                if winner is None:
                    said = getattr(self, "_vote_said", None)
                    for old in report.results:  # the report says the covers were looked at, not only the title's score
                        if said and old.path == path and said not in (old.note or ""):
                            old.note = "; ".join(n for n in (old.note, said) if n)
                    continue
                candidate, score, similarity = winner
                self._journal = self._start_journal(path)
                try:
                    self._voting = path  # (the match line names the file: nothing above it does, in this step)
                    result = self._import_matched(path, matches, True, (candidate, score, f"cover vote {similarity:.0f}%" + (" (weak)" if weak else "")))
                    if weak:
                        reason = f"best guess by title ({score:.0f}), its cover only weakly alike ({similarity:.0f}%): to look at"
                        self.library.flag_review(path, reason)
                        result.note = "; ".join(n for n in (result.note, reason) if n)
                except BaseException as err:  # a failure, or Ctrl-C: nothing half done is left behind (as in `import_file`)
                    if isinstance(err, Exception):
                        logger.exception(f"{path}: the cover vote could not apply its choice")
                    try:
                        self._undo_journal(self._journal, path)
                    except Exception:
                        logger.exception(f"{path}: what was recorded for it could not be taken back")
                    if not isinstance(err, Exception):
                        raise  # Ctrl-C: undone, and the pass stops
                    self.detail(f"    cover vote failed for {os.path.basename(path)}: {err}")
                    continue
                finally:
                    self._voting = None
                    journal, self._journal = self._journal, None
                result.journal = journal
                for index, old in enumerate(report.results):
                    if old.path == path:
                        report.results[index] = result
                        break
                else:
                    report.results.append(result)
                decided += 1
        except KeyboardInterrupt:
            self.progress("Interrupted: the other undecided files stay skipped (`bdnex import --skipped` tries again).")
        finally:
            executor, self._vote_executor = self._vote_executor, None
            for waiting_request in self._vote_prefetch.values():
                waiting_request.cancel()
            self._vote_prefetch.clear()
            executor.shutdown(wait=False, cancel_futures=True)
        if decided:
            self.progress(f"The covers decided {decided} of {len(waiting)} undecided file(s).")
