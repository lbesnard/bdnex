"""``bdnex review``: the flagged matches, one file at a time in the terminal, both covers side by side."""

from __future__ import annotations

import argparse
import sys

from bdnex.importer import covers
from bdnex.library import Library
from bdnex.library.query import QueryError
from bdnex.library.review_batch import settle
from bdnex.describe import label
from bdnex.ui import context
from bdnex.ui.output import add_pretend, add_verbosity, setup_logging


def add_candidate_options(parser) -> None:
    from bdnex.ui.verdicts import add_candidate_options as add

    add(parser)


def _auto(args, settings, out, prompter) -> int:
    """``--auto``: weigh every flagged file and every match applied under the strong threshold, and settle them by rule."""
    import json
    from collections import Counter

    from bdnex.library.recheck import KEPT, UNCONFIRMED, WRONG, weak_matches
    from bdnex.ui import verdicts as rules

    if not context.has_library(settings, "nothing to review."):
        return 1
    with Library.for_settings(settings, readonly=args.pretend) as library:
        try:
            found = weak_matches(library, settings, args.query, compare=not args.no_cover, store=not args.pretend,
                                 flagged=True, weak=True)
        except QueryError as err:
            return context.bad_query(err)
        if not args.no_cover:  # (it may download the covers of other candidates into the cover folder, also in a preview: that is how the preview
            # says which files would be switched to a better album; the library is not changed. `--no-cover` skips it.)
            try:
                rules.look_for_better(settings, library, found, args.candidates,
                                      say=lambda text: print(text, file=sys.stderr, flush=True))
            except KeyboardInterrupt:
                print("Interrupted: the covers of the other candidates are not all compared.", file=sys.stderr)
        count = Counter(v.kind for v in found)
        if args.json:
            print(json.dumps([v.as_dict() for v in found], ensure_ascii=False, indent=2), file=out)
            return 0
        from bdnex.ui import color

        on = color.enabled(out)
        better = sum(1 for v in found if v.better)
        print(f"{color.role(str(len(found)), 'count', on)} file(s) weighed (flagged, or matched under "
              f"{settings.match.strong_threshold:.0f}): "
              f"{color.verdict(f'{count[KEPT]} confirmed', 'confirmed', on)}, "
              f"{color.verdict(f'{count[WRONG]} contradicted', 'contradicted', on)} "
              f"({color.role(f'{better} switched to a better album', 'good', on)}, "
              f"{color.role(f'{count[WRONG] - better} unlinked', 'bad', on)}), "
              f"{color.verdict(f'{count[UNCONFIRMED]} unconfirmed', 'unconfirmed', on)} (left as they are).", file=out)
        why = Counter(v.note or "no evidence either way" for v in found if v.kind == UNCONFIRMED)
        hints = {"page not read": "the album page was never read: `bdnex import --fetch --select partial:true`",
                 "cover not compared": "no cover to compare (the file, or the album's cover, could not be read)",
                 "no evidence either way": "the page and the cover say nothing for or against"}
        for reason, number in why.most_common():
            print(f"    {color.role(f'{number} unconfirmed', 'warn', on)}: {color.hints(hints[reason], on)}", file=out)
        if args.pretend:
            return 0
        try:
            done = rules.settle_verdicts(library, found, yes=args.yes, prompter=prompter, out=out)
        except rules.Declined:
            return 1
    from bdnex.ui import color

    on = color.enabled(out)
    print(f"{color.role('Done', 'good', on)}: {done['cleared']} flag(s) taken off, "
          f"{color.role(str(done['switched']) + ' switched', 'good', on)}, "
          f"{color.role(str(done['unlinked']) + ' unlinked', 'bad', on)}"
          + (", " + color.role(f"{done['refused']} could not be switched (left flagged)", "warn", on) if done["refused"] else "") + "."
          + color.hints(" `bdnex import --skipped --auto=all` decides the unlinked ones again." if done["unlinked"] else "", on),
          file=out)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bdnex review", description=__doc__,
        epilog="A match is flagged when its cover is not like its album's cover (similarity below `cover.match_percentage`) "
               "or the album's page contradicts the file (year, volume, the file's own tags, its folder: see `bdnex check "
               "--matches`), and nobody was there to look at it. Each flagged file is shown with both covers side by side "
               "(the file's on the left, the album's on the right) and you keep the match, unlink the file, ask for "
               "another album, or leave it for later. `bdnex candidates` lists the other albums a file could be.")
    parser.add_argument("query", nargs="*", help="only these files, same terms as `bdnex ls --files` (e.g. series:nains)")
    parser.add_argument("--list", action="store_true", help="only list the flagged files and why; ask nothing")
    parser.add_argument("--json", action="store_true",
                        help="with --list: the flagged files as JSON, with the evidence; with --auto: the verdicts as JSON (nothing "
                             "is changed), for a script or an agent")
    parser.add_argument("--auto", action="store_true",
                        help="settle by rule, asking nothing, every flagged file and every match applied under "
                             "`match.strong_threshold`: the ones confirmed by something other than the name lose their "
                             "flag; the ones something contradicts are switched to another album whose cover is clearly "
                             "the file's (see --candidates), else unlinked (`bdnex import --skipped --auto=all` decides "
                             "them again); the ones nothing confirms or contradicts are left as they are")
    parser.add_argument("--ai", action="store_true",
                        help="ask the language model of the `ai` section of the configuration (Claude or OpenAI) about the files you have not "
                             "confirmed: it finds or corrects their album by looking at the covers, within what that section allows. What it links is cyan, "
                             "for you to confirm; only names of files and albums are sent to the provider, no picture unless ai.read_picture is on; -n says how many files and about what it costs")
    parser.add_argument("--dry-run", action="store_true",
                        help="with --ai: ask the AI for real (it costs as much) and say what it would do with each file, but change no match; its answers are kept, "
                             "so the real run after it does what was shown and pays for nothing twice")
    parser.add_argument("--apply", action="store_true",
                        help="with --ai: do what the last dry runs said, and nothing else: the AI is not asked, nothing is paid")
    parser.add_argument("--only", action="append", choices=("none", "red", "orange", "cyan"), default=[], metavar="COLOUR",
                        help="with --ai: only the files with no album (none), the doubtful (red), the medium (orange) or the auto matched ones (cyan); give it several times for several")
    parser.add_argument("--export", metavar="FILE",
                        help="with --ai: write in FILE (a new one) what the AI decided on each file and what you made of it since (confirmed, another album, unlinked), to improve its "
                             "search; it holds names of files and of albums, no path, no picture and no key; nothing is asked or paid")
    parser.add_argument("--again", action="store_true", help="with --ai: also the files it was already asked about")
    add_candidate_options(parser)
    parser.add_argument("-y", "--yes", action="store_true", help="with --auto: do not ask for confirmation before unlinking or switching")
    add_pretend(parser, "be settled (with --auto) or asked about (with --ai)")
    add_verbosity(parser)
    return parser


def run(argv: list[str], out=sys.stdout, prompter=None) -> int:
    return execute(build_parser().parse_args(argv), out, prompter)


def execute(args: argparse.Namespace, out=sys.stdout, prompter=None) -> int:
    if not args.ai and (args.dry_run or args.apply or args.only or args.again or args.export):  # `review --auto --dry-run` must not settle anything for somebody who thinks it only looks
        print("--dry-run, --apply, --only, --again and --export go with --ai (with --auto, -n shows what would be settled).", file=sys.stderr)
        return 2
    if args.apply and (args.dry_run or args.again):
        print("--apply does what a dry run said: it does not go with --dry-run or --again.", file=sys.stderr)
        return 2
    setup_logging(args.verbose)
    settings = context.settings()
    if settings is None:
        return 1
    if args.ai and args.export:
        from bdnex.ui.review_ai import export_to

        return export_to(settings, args.export, out)
    if args.ai:
        from bdnex.ui.review_ai import run_ai

        return run_ai(args, settings, out)
    if args.auto:
        return _auto(args, settings, out, prompter)

    rematch: list[str] = []
    counts = {"keep": 0, "unlink": 0, "rematch": 0, "skip": 0}
    aborted = False
    with Library.for_settings(settings, readonly=args.list) as library:
        try:
            rows = library.query(["review:true", *args.query], files=True)
        except QueryError as err:
            return context.bad_query(err)
        if not rows:
            print("Nothing to review.", file=out)
            return 0
        if args.list and args.json:
            import json

            print(json.dumps([{"path": row["path"], "album": label(row), "album_url": row.get("url"), "why": row["review"]}
                              for row in rows], ensure_ascii=False, indent=2), file=out)
            return 0
        if args.list:
            from bdnex.ui import color

            on = color.enabled(out)
            for row in rows:
                print(f"{color.role(row['path'], 'path', on)}\n    {color.role(label(row), 'name', on)}\n"
                      f"    {color.role(str(row['review']), 'warn', on)}", file=out)
            print(color.hints(f"\n{len(rows)} file(s) wait for a review (`bdnex review` goes through them).", on), file=out)
            return 0
        if prompter is None:
            from bdnex.ui.prompts import new_prompter

            prompter = new_prompter(thumbnails=settings.import_.thumbnails)
        from bdnex.importer.session import ImportAborted, NeedsTerminal

        try:
            for number, row in enumerate(rows, start=1):
                album = library.get_album(row["id"]) if row["id"] is not None else None  # a file query row: `id` is the album
                if album is None:
                    library.clear_review(row["path"])
                    continue
                kept = album.get("cover_file")
                album_cover = (settings.cover_path / kept).read_bytes() if kept and (settings.cover_path / kept).exists() else None
                file_cover = covers.front_cover(row["path"], row["format"])
                answer = prompter.review_file(f"[{number}/{len(rows)}]", row["path"], label(album), row["review"],
                                              file_cover, album_cover)
                counts[answer] += 1
                if answer == "rematch":
                    rematch.append(row["path"])
                else:
                    settle(library, row, answer)
        except NeedsTerminal:
            print("This has to ask you about each file, and there is no terminal. `bdnex review --list` lists them.",
                  file=sys.stderr)
            return 2
        except ImportAborted:
            aborted = True
    print(f"\nKept {counts['keep']}, unlinked {counts['unlink']}, to match again {counts['rematch']}, "
          f"left for later {counts['skip']}." + (" Aborted: the rest are still flagged." if aborted else ""), file=out)
    if rematch and not aborted:
        from bdnex.ui import import_cmd

        print("\nMatching again the files you chose:", file=out)
        return import_cmd.run([*rematch, "--match", "--force"], out)
    return 0

