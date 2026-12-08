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
RETRY_MARGIN = 25.0  # the candidates tried after the first three may score this far under ``medium_threshold`` (the right album is often there when the title is short)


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

    def _best_edition(self, candidate, local: bytes, path: str) -> float:
        """The best similarity of the file's cover with the covers of the candidate's other editions (0 when it has none, or when covers are not
        downloaded). The covers still missing are requested first (a plain request each, ``editions.TRY_LIMIT`` at most): an album with many
        editions is looked at in full before the vote goes on to another album. A best effort: whatever fails counts as no edition."""
        if not self.settings.cover.download or self._cover_off:
            return 0.0
        try:
            known = self.library.find_album(self.source.name, candidate.source_id)
            album = (self.library.get_album(known) if known else None) or {
                "source": self.source.name, "source_id": candidate.source_id, "url": getattr(candidate, "url", None), "cover_url": None}
            options = editions.editions_of(self.library, album)
            if len(options) < 2:
                return 0.0
            if getattr(self.source, "fetch_cover", None) is not None:
                editions.download_covers(self.settings, self.source, album, options, limit=editions.TRY_LIMIT, stop=lambda: self._cover_off)
            best = max((r.score for r in editions.rank(self.settings, album, options, local, None) if r.score is not None), default=0.0)
        except (covers.CoverError, OSError, *self.source.fetch_errors) as err:
            logger.debug(f"{path}: editions of {candidate.source_id} not weighed ({err})")
            return 0.0
        if best >= self.settings.match.cover_vote_import_min:
            self.detail(f"    cover vote: {candidate.source_id}: one of its editions has the file's cover ({best:.0f}%)")
        return best

    def _compare_covers(self, path: str, local: bytes, pool: list[Match]):
        """``[(similarity, match)]`` for the candidates of ``pool``, or ``None`` when nothing can be said: the comparison is not
        available, or a competitor's cover did not come (or had too little detail), so it cannot be said to have lost."""
        fetch = getattr(self.source, "fetch_cover", None) or getattr(self.source, "cover_image", None)
        fetched: dict[str, bytes] = {}
        urls = self._cover_urls(pool)
        if urls and fetch is not None:
            with ThreadPoolExecutor(max_workers=len(urls), thread_name_prefix="bdnex-vote") as executor:
                futures = {source_id: executor.submit(fetch, url) for source_id, url in urls.items()}
            for source_id, future in futures.items():
                try:
                    data = future.result()
                    covers.check_cover_image(data)
                    fetched[source_id] = data
                except (covers.CoverError, *self.source.fetch_errors) as err:
                    logger.debug(f"{path}: cover of {urls[source_id]} not compared ({err})")
                    self._cover_from_page(next(m.candidate for m in pool if m.candidate.source_id == source_id),
                                          urls[source_id], fetch, fetched)
        scored = []
        for match in pool:
            online = self._candidate_cover(match.candidate, fetched)
            if online is None:
                continue
            try:
                similarity = covers.sift_similarity(local, online)
                if similarity < self.settings.match.cover_vote_import_min:  # not the cover the site shows, but maybe a reprint's: every edition of this album before the next album
                    similarity = max(similarity, self._best_edition(match.candidate, local, path))
                scored.append((similarity, match))
            except covers.CoverUnavailable:
                self._cover_off = True
                return None
            except covers.CoverError as err:
                logger.debug(f"{path}: cover not compared ({err})")
        if not scored or (len(pool) > 1 and len(scored) < len(pool)):
            return None
        return scored

    def _vote(self, path: str, matches: list[Match]):
        """``(candidate, score, similarity)`` of the candidate whose cover wins, or ``None``."""
        settings = self.settings.match
        self._vote_said = None
        self._vote_weak = None  # (candidate, score, similarity): the best guess, linked for review when its cover is only weakly alike
        pool = [m for m in matches if m.score >= settings.medium_threshold][:CANDIDATES]
        if not pool:  # a best guess a little under "medium": the title alone does not say, the cover may (it must still win clearly)
            pool = [m for m in matches if m.score >= settings.medium_threshold - RETRY_MARGIN][:CANDIDATES]
        if not pool:
            return None
        row = self.library.get_file(path)
        local = covers.front_cover(path, (row or {}).get("format") or os.path.splitext(path)[1].lstrip(".").lower())
        if not local:
            return None
        scored = self._compare_covers(path, local, pool)
        if scored is None:
            return None
        if max(sim for sim, _ in scored) < settings.cover_vote_import_min:  # every cover so far is another book's: try the next candidates, as one does by hand
            tried = {id(m) for m in pool}
            more = [m for m in matches if id(m) not in tried and m.score >= settings.medium_threshold - RETRY_MARGIN][:max(0, settings.cover_vote_tries - len(pool))]
            if more:
                self.detail(f"    cover vote: none of the {len(pool)} first covers is the file's, trying {len(more)} more")
                extra = self._compare_covers(path, local, more)
                if extra is None:
                    return None
                scored += extra
        scored.sort(key=lambda pair: -pair[0])
        best, winner = scored[0]
        from bdnex.importer.matching import volumes_for

        wanted = volumes_for(path)
        if wanted and winner.candidate.volume is not None and winner.candidate.volume not in wanted:
            self.detail(f"    cover vote: the best cover is of tome {winner.candidate.volume}, the file says {wanted[0]}: left undecided")
            return None  # covers of one series look alike (logo, layout): the cover does not outweigh a wrong volume
        second = scored[1][0] if len(scored) > 1 else 0.0
        if best < settings.cover_vote_import_min or best - second < LEAD:
            self.detail(f"    cover vote: no clear winner for {os.path.basename(path)} (best cover {best:.0f}%, next {second:.0f}%)")
            self._vote_said = f"cover vote: {len(scored)} cover(s) compared, none clearly the file's (best {best:.0f}%, next {second:.0f}%)"
            top = next(((sim, m) for sim, m in scored if m is pool[0]), None)  # the best guess by title: linked, for you to look at, when its cover is weakly alike
            if top and top[0] >= self.settings.cover.match_percentage and top[0] >= best - LEAD:
                self._vote_weak = (top[1].candidate, top[1].score, top[0])
            return None
        return winner.candidate, winner.score, best

    def _cover_votes(self, report: ImportReport) -> None:
        """The low-priority pass: decide, by cover, the files the run left undecided."""
        waiting, self._undecided = self._undecided, []
        if not waiting or not self._wants_vote():
            return
        self.phase("vote", f"Comparing covers to decide {len(waiting)} undecided file(s) (several covers each; Ctrl-C stops, "
                           "`bdnex import --skipped` tries again)")
        decided, started = 0, time.monotonic()
        try:
            for number, (path, matches) in enumerate(waiting, start=1):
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
                    result = self._import_matched(path, matches, False, (candidate, score, f"cover vote {similarity:.0f}%" + (" (weak)" if weak else "")))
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
        if decided:
            self.progress(f"The covers decided {decided} of {len(waiting)} undecided file(s).")
