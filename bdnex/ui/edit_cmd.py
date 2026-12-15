"""``bdnex edit``: change the metadata of albums or series by hand.

The albums found by a query are opened as YAML in ``$VISUAL`` / ``$EDITOR``; what you change is
checked, shown, and stored. Your edits are kept on top of what the source says: a re-import,
``--fetch --force`` or ``reparse`` does not undo them.
"""

from __future__ import annotations

import argparse
import os
import shlex
import subprocess
import sys
import tempfile
from typing import Any, Callable

import yaml

from bdnex.library import Library
from bdnex.library.edits import MAX_BULK, album_document, describe_changes, doc_changes, parse_assignments
from bdnex.library.query import QueryError
from bdnex import describe
from bdnex.ui import context
from bdnex.ui.output import add_pretend


HEADER = """\
# bdnex edit: change the values you want, save and close the editor.
#   - leave a line alone to keep it; `null` (or an empty value) clears a field;
#   - credits: a role you list is replaced by what you write (`Writer: []` removes the role);
#   - `series:` renames the series for ALL its albums;
#   - delete the whole entry of an album to leave it untouched.
# Your edits are kept when the album is later re-imported or re-read from its page.
"""


class _Dumper(yaml.SafeDumper):
    pass


def _str(dumper, value):
    style = "|" if "\n" in value else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", value, style=style)


_Dumper.add_representer(str, _str)


def render(albums: list[dict[str, Any]]) -> str:
    text = HEADER
    for album in albums:
        text += f"\n# {describe.label(album)}\n"
        text += yaml.dump([album_document(album)], Dumper=_Dumper, allow_unicode=True, sort_keys=False,
                          default_flow_style=None, width=100)
    return text


PROBLEMS_MARK = "# ---- fix these"


def with_problems(text: str, problems: list[str]) -> str:
    """``text`` with the problems listed at the top, replacing an earlier list."""
    lines = text.splitlines(keepends=True)
    if lines and lines[0].startswith(PROBLEMS_MARK):
        end = next((i for i, line in enumerate(lines) if line == "#\n"), -1)
        lines = lines[end + 1:]
    head = [f"{PROBLEMS_MARK} and save again (leave the file unchanged to cancel):\n"]
    head += [f"# - {problem}\n" for problem in problems] + ["#\n"]
    return "".join(head + lines)


def parse(text: str, albums: list[dict[str, Any]]) -> tuple[dict[int, dict[str, Any]], list[str]]:
    """Turn the edited text into ``{album_id: changes}`` (only what differs) and a list of problems."""
    try:
        docs = yaml.safe_load(text)
    except yaml.YAMLError as err:
        return {}, [f"not valid YAML: {str(err).splitlines()[0] if str(err) else err}"]
    if docs is None:
        return {}, []
    if not isinstance(docs, list) or not all(isinstance(d, dict) for d in docs):
        return {}, ["the file must stay a list of entries, each starting with `- id: ...`"]
    errors: list[str] = []
    by_id = {a["id"]: a for a in albums}
    changes: dict[int, dict[str, Any]] = {}
    seen: set = set()
    for doc in docs:
        album = by_id.get(doc.get("id"))
        if album is None:
            errors.append(f"unknown id {doc.get('id')!r}: do not add or change the `id` lines")
            continue
        if album["id"] in seen:
            errors.append(f"{describe.label(album)}: listed twice")
            continue
        seen.add(album["id"])
        change = doc_changes(album, doc, errors)
        if change:
            changes[album["id"]] = change
    return changes, errors


def tint_changes(lines: list[str], on: bool) -> list[str]:
    """``describe_changes`` on a terminal: the album in bold, ``field: old -> new`` with the old value red and the new green."""
    from bdnex.ui import color

    if not on:
        return lines
    shown = []
    for line in lines:
        if not line.startswith(" "):
            shown.append(color.role(line, "name", on))
            continue
        field, _, rest = line.strip().partition(": ")
        old, arrow, new = rest.partition(" -> ")
        if not arrow:
            shown.append(line)
            continue
        note = ""
        if "  (" in new:
            new, _, note = new.partition("  (")
            note = color.role("  (" + note, "note", on)
        shown.append(f"    {color.role(field + ':', 'hint', on)} {color.role(old, 'bad', on)} {color.role('->', 'note', on)} "
                     f"{color.role(new, 'good', on)}{note}")
    return shown


def open_editor(text: str) -> str:
    editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi"
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False, encoding="utf-8") as handle:
        handle.write(text)
        path = handle.name
    try:
        subprocess.run([*shlex.split(editor), path], check=True)
        with open(path, encoding="utf-8") as handle:
            return handle.read()
    finally:
        os.unlink(path)


def run(argv: list[str], out=sys.stdout, editor: Callable[[str], str] = open_editor, prompter=None) -> int:
    parser = argparse.ArgumentParser(
        prog="bdnex edit", description=__doc__.split("\n\n")[0],
        epilog="Afterwards, `bdnex write <same query>` puts the new values into the files.")
    parser.add_argument("query", nargs="+", help="which albums, as in `bdnex ls` (e.g. series:nains)")
    parser.add_argument("--set", action="append", default=[], metavar="KEY=VALUE",
                        help="change a field of every matching album without opening the editor; repeatable. "
                             "Lists are separated by ';': --set genres='Humour; Fantasy' --set credits.Writer='A; B'")
    parser.add_argument("-y", "--yes", action="store_true", help="do not ask for confirmation")
    add_pretend(parser, "change")
    args = parser.parse_args(argv)

    settings = context.settings()
    if settings is None:
        return 1
    try:
        assignments = parse_assignments(args.set)
    except ValueError as err:
        print(f"bad --set: {err}", file=sys.stderr)
        return 2

    with Library.for_settings(settings) as library:
        try:
            rows = [r for r in library.query(args.query) if r.get("id")]
        except QueryError as err:
            return context.bad_query(err)
        albums = [library.get_album(r["id"]) for r in rows]
        if not albums:
            print("No album matches that query.", file=sys.stderr)
            return 1
        by_id = {a["id"]: a for a in albums}

        if assignments:
            changes, problems = {}, []
            for album in albums:
                if "series" in assignments and album["kind"] != "series":
                    print(f"{describe.label(album)}: a one-shot has no series; skipped", file=sys.stderr)
                    continue
                change = doc_changes(album, dict(assignments), problems)
                if change:
                    changes[album["id"]] = change
            if problems:
                print("\n".join(problems), file=sys.stderr)
                return 2
        else:
            current = render(albums)
            while True:
                edited = editor(current)
                changes, problems = parse(edited, albums)
                if not problems:
                    break
                if edited == current:
                    print("Cancelled: nothing changed.", file=out)
                    return 1
                current = with_problems(edited, problems)

        if not changes:
            print("Nothing changed.", file=out)
            return 0
        from bdnex.ui import color

        if len(changes) > MAX_BULK and not args.pretend:  # as on the web page: a query that is too broad is the usual mistake
            print(f"{len(changes)} albums would change (at most {MAX_BULK} at once): narrow the query, or run it in parts.", file=sys.stderr)
            return 2

        print("\n".join(tint_changes(describe_changes(by_id, changes), color.enabled(out))), file=out)
        if args.pretend:
            return 0
        if not args.yes:
            if prompter is None:
                from bdnex.ui.prompts import new_prompter
                prompter = new_prompter()
            if not prompter.confirm(f"Apply these changes to {len(changes)} album(s)?"):
                print("Nothing changed.", file=out)
                return 1
        failed = []
        for album_id, change in changes.items():  # one album at a time: a failure leaves the others done, and says which
            try:
                library.edit_album(album_id, change)
            except Exception as err:
                failed.append(f"{describe.label(by_id[album_id])}: {err}")
        library.prune_orphan_series()
        done = len(changes) - len(failed)
        print(color.hints(f"\n{done} album(s) updated. `bdnex write` puts the new values into the files.", color.enabled(out)), file=out)
        if failed:
            print(f"{len(failed)} album(s) could not be changed:\n  " + "\n  ".join(failed), file=sys.stderr)
            return 1
    return 0
