"""The duplicates screen of the review screen (``G``): every group of files that look like one book, one group at a time.

The same work as the web page's Duplicates view, over the same code (``library/dupes.py``: the groups, the best file, the checks and the changes;
``library/labels.py``: the names of versions). Each file of the open group gets an answer (Keep, Spare version, Another version, Trash); nothing
changes until every file has one and the answers make sense, then Enter resolves the group and the next one comes up. *Not a duplicate* leaves
the files alone and the group is not listed again. The Library's own tools work from here: ``o`` links a file to another album, ``e`` edits its
album, ``r`` reads it; when they are done the group is read again and goes away if its files are not a duplicate any more.
"""

from __future__ import annotations

import os
from typing import Any, Optional

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, Checkbox, DataTable, Input, Label, Select, Static

from bdnex.formatting import human_size
from bdnex.library import dupes, journal, labels
from bdnex.ui.review_modal import Modal

ANSWERS = {"keep": ("Keep", "green"), "spare": ("Spare version", "cyan"), "version": ("Another version", "magenta"), "trash": ("Trash", "red")}
RELATION = {"identical": "the very same bytes: a true duplicate", "same book": "same page count and cover: the same book",
            "probably the same book": "same page count (covers not compared)",
            "different": "different page count or cover: perhaps another version, or not a duplicate"}
PAGE = 300  # groups listed at once (more are read when the cursor reaches the end of the list)
OTHER = "__other__"


class VersionNameScreen(Modal):
    """The name of a version (``Noir et blanc``, ``Autres couleurs``…): the list (the configuration's names and the remembered ones, ★), or another
    name typed, what the title will read, and a box to remember a new name. Dismisses with ``(name, remember)``, or ``None``."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]
    CSS = """
    VersionNameScreen { align: center middle; }
    #vbox { width: 70; height: auto; border: round $accent; padding: 1 2; background: $surface; }
    #vbox Label, #vbox Static { width: 100%; }
    #vbuttons { height: 3; align-horizontal: right; }
    #vbuttons Button { margin-left: 2; }
    """

    def __init__(self, names: list[str], remembered: list[str], base: str, current: str = "") -> None:
        super().__init__()
        self.names, self.kept, self.base, self.current = names, set(remembered), base, current
        self.known = {name.casefold() for name in names}

    def compose(self) -> ComposeResult:
        options = [("(choose the name of the version)", ""), *[(name + (" ★" if name in self.kept else ""), name) for name in self.names], ("another name…", OTHER)]
        start = self.current if self.current in self.names else (OTHER if self.current else "")
        with Vertical(id="vbox"):
            yield Label(Text("Another version of this album: its name", style="bold"))
            yield Select(options, value=start, allow_blank=False, id="vpick")
            yield Input(value=self.current if start == OTHER else "", placeholder="the name, e.g. Autres couleurs", id="vname", max_length=60)
            yield Static("", id="vpreview")
            yield Checkbox("Remember this name for next time", True, id="vremember")
            with Horizontal(id="vbuttons"):
                yield Button("OK", id="vok", variant="success")
                yield Button("Cancel", id="vno")

    def on_mount(self) -> None:
        self.refresh_state()

    def value(self) -> str:
        pick = self.query_one("#vpick", Select).value
        name = self.query_one("#vname", Input).value if pick == OTHER else (pick or "")
        return " ".join(str(name).split())

    def refresh_state(self) -> None:
        pick = self.query_one("#vpick", Select).value
        self.query_one("#vname").display = pick == OTHER
        name = self.value()
        self.query_one("#vpreview", Static).update(Text(f"The title will read: {self.base or 'Title'} ({name})" if name else "", style="italic dim"))
        self.query_one("#vremember").display = bool(name) and name.casefold() not in self.known

    def on_select_changed(self, event: Select.Changed) -> None:
        event.stop()
        self.refresh_state()
        if event.value == OTHER:
            self.query_one("#vname", Input).focus()

    def on_input_changed(self, event: Input.Changed) -> None:
        event.stop()
        self.refresh_state()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self.accept()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.accept() if event.button.id == "vok" else self.dismiss(None)

    def accept(self) -> None:
        name = self.value()
        if not name:
            self.notify("Choose a name, or type another one.", severity="warning")
            return
        remember = bool(self.query_one("#vremember", Checkbox).value) and name.casefold() not in self.known
        self.dismiss((name, remember))

    def action_cancel(self) -> None:
        self.dismiss(None)


class DuplicatesScreen(Modal):
    """The groups on the left, the files of the open group on the right; the answers are staged until the group is resolved."""

    BINDINGS = [
        Binding("escape", "close", "Back"), Binding("q", "close", "Back", show=False),
        Binding("k", "answer('keep')", "Keep"), Binding("s", "answer('spare')", "Spare version"),
        Binding("v", "answer('version')", "Another version"), Binding("t", "answer('trash')", "Trash"),
        Binding("u", "answer('')", "No answer", show=False), Binding("backspace", "answer('')", "No answer", show=False),
        Binding("S", "suggest", "Use the suggestion"), Binding("enter", "resolve", "Resolve", priority=True),
        Binding("n", "not_duplicate", "Not a duplicate"),
        Binding("]", "group(1)", "Next group"), Binding("[", "group(-1)", "Previous group"),
        Binding("pagedown", "group(1)", "Next group", show=False, priority=True), Binding("pageup", "group(-1)", "Previous group", show=False, priority=True),
        Binding("a", "resolved", "Show the resolved"), Binding("o", "match", "Match with an album"), Binding("e", "edit", "Edit"),
        Binding("r", "read", "Read"), Binding("i", "settle", "Settle identical copies"), Binding("f5", "refresh", "Read again", show=False),
        Binding("tab", "swap", "Groups / files", show=False),
    ]
    CSS = """
    DuplicatesScreen { align: center middle; background: $surface; }
    #dupscreen { width: 100%; height: 100%; }
    #dtop { height: 1; padding: 0 1; background: $boost; }
    #dmain { height: 1fr; }
    #dgroups { width: 44; border-right: tall $accent 40%; }
    #dright { width: 1fr; }
    #dhead { height: auto; padding: 0 1; }
    #dfiles { height: auto; max-height: 70%; }
    #dnote { height: auto; min-height: 1; padding: 0 1; }
    #dkeys { height: 2; padding: 0 1; color: $text-muted; }
    """

    def __init__(self) -> None:
        super().__init__()
        self.groups: list[dict] = []
        self.total = 0
        self.counts = {"open": 0, "resolved": 0}
        self.show = "open"  # "open": the groups not decided yet; "all": the resolved ones too
        self.at = 0
        self.staged: dict[str, dict[int, dict]] = {}  # group key -> file id -> {"action", "note", "remember"}
        self.changes: dict[str, Any] = {"albums": set(), "trashed": set()}  # what the review screen has to draw again when this one closes
        self.loading = False

    # ------------------------------------------------------------------ layout
    def compose(self) -> ComposeResult:
        with Vertical(id="dupscreen"):
            yield Static("", id="dtop")
            with Horizontal(id="dmain"):
                yield DataTable(id="dgroups", cursor_type="row", zebra_stripes=True)
                with Vertical(id="dright"):
                    yield Static("", id="dhead")
                    yield DataTable(id="dfiles", cursor_type="row", zebra_stripes=True)
                    yield Static("", id="dnote")
            yield Static(Text("k keep · s spare version · v another version · t trash · u clear · S the suggestion · Enter resolve · n not a duplicate · "
                              "[ ] groups · o match with an album · e edit · r read · i settle identical · a resolved · Esc back", style="dim"), id="dkeys")

    def on_mount(self) -> None:
        self.query_one("#dgroups", DataTable).add_columns("", "Group")
        self.query_one("#dfiles", DataTable).add_columns("Answer", "File", "Fmt", "Pages", "Size", "Sharpness", "Tags", "Goes to")
        self.reload()
        self.set_focus(self.query_one("#dfiles", DataTable))

    # ------------------------------------------------------------------ reading the groups
    @property
    def library(self):
        return self.app.library

    @property
    def settings(self):
        return self.app.settings

    def reload(self, keep_key: Optional[str] = None) -> None:
        """Read the groups again (a hundred milliseconds on a big library) and show the group ``keep_key`` (or the first)."""
        found = dupes.listing(self.library, self.settings, self.show, "", 0, PAGE)
        self.groups, self.total, self.counts = found["items"], found["total"], found["counts"]
        index = next((i for i, item in enumerate(self.groups) if item["key"] == keep_key), 0) if keep_key else 0
        self.fill_groups()
        self.show_group(index)

    def more(self) -> None:
        """The cursor reached the end of the list: the next groups."""
        if len(self.groups) >= self.total or self.loading:
            return
        self.loading = True
        try:
            found = dupes.listing(self.library, self.settings, self.show, "", len(self.groups), PAGE)
            self.groups += found["items"]
            self.total, self.counts = found["total"], found["counts"]
            self.fill_groups(keep_cursor=True)
        finally:
            self.loading = False

    def fill_groups(self, keep_cursor: bool = False) -> None:
        table = self.query_one("#dgroups", DataTable)
        row = table.cursor_row
        table.clear()
        for item in self.groups:
            done = item["resolved"] is not None
            mark = Text("✓", style="green") if done else (Text("●", style="yellow") if self.staged.get(item["key"]) else Text("·", style="dim"))
            common = item["common"]
            name = dupes.album_label(common) if common.get("same_album") else (item["files"][0]["name"] if len(item["files"]) == 1 else "Linked to different albums")
            table.add_row(mark, Text(f"{name or item['files'][0]['name']}  ({len(item['files'])})", style="dim" if done else ""), key=item["key"])
        self.update_top()
        if keep_cursor and self.groups:
            table.move_cursor(row=min(row, len(self.groups) - 1))

    def update_top(self) -> None:
        text = f"{self.counts['open']} to decide" + (f" · {self.counts['resolved']} resolved" if self.counts["resolved"] else "")
        text += "   (the resolved ones are shown)" if self.show == "all" else ""
        self.query_one("#dtop", Static).update(Text("Duplicates: " + text + (f" · showing {len(self.groups)} of {self.total}" if len(self.groups) < self.total else ""), style="bold"))

    # ------------------------------------------------------------------ the open group
    def group(self) -> Optional[dict]:
        return self.groups[self.at] if 0 <= self.at < len(self.groups) else None

    def show_group(self, index: int) -> None:
        self.at = max(0, min(index, len(self.groups) - 1)) if self.groups else 0
        groups = self.query_one("#dgroups", DataTable)
        if self.groups and groups.cursor_row != self.at:
            groups.move_cursor(row=self.at)  # (the highlight that follows finds the cursor where `at` says: nothing more to do)
        self.draw_group()

    def staged_of(self, item: dict) -> dict[int, dict]:
        return self.staged.setdefault(item["key"], {})

    def draw_group(self) -> None:
        item = self.group()
        head, files, note = self.query_one("#dhead", Static), self.query_one("#dfiles", DataTable), self.query_one("#dnote", Static)
        cursor = files.cursor_row
        files.clear()
        if item is None:
            head.update(Text("Nothing left to decide." if self.show == "open" else "Nothing here.", style="bold green"))
            note.update("")
            return
        common = item["common"]
        alone = len(item["files"]) == 1
        different = common.get("album_id") is not None and not common.get("same_album")
        title = "Linked to different albums" if different else (dupes.album_label(common) or item["files"][0]["name"])
        meta = " · ".join(part for part in (common.get("authors"), common.get("publisher"), str(common.get("year") or "")) if part and not different)
        relation = ("marked as a spare version, but no other file holds this album: `move` would put the only copy in the spare versions folder"
                    if alone else RELATION.get(item["relation"], ""))
        text = Text()
        text.append(title + "\n", style="bold")
        if meta:
            text.append(meta + "\n")
        text.append(" + ".join(item["reasons"]) + " — " + relation, style="dim")
        if item["resolved"]:
            text.append(f"\nresolved: {item['resolved'].get('how', '')}", style="green")
        head.update(text)
        answers = self.staged_of(item)
        for file in item["files"]:
            bad = dupes.tags_disagree(file)
            tags = Text("⚠ " + ", ".join(name for name, _, _ in bad), style="yellow") if bad else (Text("✓", style="green") if file.get("album") and file.get("says") else Text("·", style="dim"))
            answer = answers.get(file["file_id"])
            label = Text("·", style="dim")
            if answer:
                name, colour = ANSWERS[answer["action"]]
                label = Text(name + (f" “{answer['note']}”" if answer["action"] == "version" and answer.get("note") else ""), style=f"bold {colour}")
            suggested = "★ " if item["suggest"]["file_id"] == file["file_id"] and len(item["files"]) > 1 else ""
            flags = ("  damaged" if file["damaged"] else "") + ("  spare now" if file["spare"] else "") + ("" if file["exists"] else "  not on the disk")
            files.add_row(label, Text(suggested + file["name"] + flags, style="red" if file["damaged"] else ""), file["format"].upper(),
                          str(file["pages"]) if file["pages"] is not None else "?", human_size(file["size"]), file.get("quality") or "", tags,
                          file.get("dest") or "", key=str(file["file_id"]))
        if item["files"]:
            files.move_cursor(row=min(cursor, len(item["files"]) - 1))
        self.draw_note()

    def draw_note(self) -> None:
        item = self.group()
        note = self.query_one("#dnote", Static)
        if item is None:
            return
        file = self.file_under_cursor()
        lines = Text()
        if file is not None:
            bad = dupes.tags_disagree(file)
            if bad:
                lines.append("⚠ its own tags say: " + " · ".join(f"{name} “{mine}” (the album: {theirs})" for name, mine, theirs in bad) + "\n", style="yellow")
            elif file.get("album") and file.get("says"):
                lines.append("✓ its own tags agree with the album\n", style="green")
            if file.get("album") and (item["common"].get("album_id") is None or not item["common"].get("same_album")):
                lines.append("album: " + dupes.album_label(file["album"]) + "\n")
            lines.append(f"now: {file['where']}\n", style="dim")
        ok, why = self.state_of(item)
        lines.append(("Ready: Enter resolves this group." if ok else why) if item["resolved"] is None else "Already decided: `a` shows the resolved ones; Not a duplicate / resolving again is not needed.",
                     style="bold green" if ok and item["resolved"] is None else "dim")
        note.update(lines)

    def file_under_cursor(self) -> Optional[dict]:
        item = self.group()
        row = self.query_one("#dfiles", DataTable).cursor_row
        if item is None or not item["files"] or not 0 <= row < len(item["files"]):
            return None
        return item["files"][row]

    def state_of(self, item: dict) -> tuple[bool, str]:
        """Can the group be resolved with what is staged? ``(True, "")``, or why not (the checks the server makes, before anything is changed)."""
        answers = self.staged_of(item)
        missing = [f for f in item["files"] if f["file_id"] not in answers]
        if missing:
            return False, f"{len(missing)} file(s) still need an answer (k keep · s spare · v another version · t trash)"
        rows = [self.library.file_by_id(f["file_id"]) for f in item["files"]]
        if any(row is None for row in rows):
            return False, "a file of this group is gone: read the groups again (F5)"
        try:
            dupes.check(self.library, rows, {fid: {"action": a["action"], "note": a.get("note", "")} for fid, a in answers.items()})
        except dupes.Refused as err:
            return False, str(err)
        if any(a["action"] == "version" and not a.get("note") for a in answers.values()):
            return False, "name the version (press v on it)"
        return True, ""

    # ------------------------------------------------------------------ answers
    def action_answer(self, action: str) -> None:
        item, file = self.group(), self.file_under_cursor()
        if item is None or file is None or item["resolved"] is not None:
            return
        answers = self.staged_of(item)
        if not action:
            answers.pop(file["file_id"], None)
            self.draw_group()
            return
        if len(item["files"]) == 1 and action != "keep":
            self.notify("This file is the only one of its album: `k` makes it the main file, `n` leaves it as it is.", timeout=4)
            return
        current = answers.get(file["file_id"])
        if action == "version":
            names = labels.version_labels(self.settings, self.library)
            self.app.push_screen(VersionNameScreen(names, labels.remembered(self.library), dupes.album_label(item["common"]) or "", (current or {}).get("note", "")),
                                 lambda got: self.version_named(item, file, got))
            return
        if current and current["action"] == action:  # a second press takes the answer back
            answers.pop(file["file_id"], None)
        else:
            answers[file["file_id"]] = {"action": action}
            if action == "keep" and file.get("album_id") is not None:  # one main file per album: Keep elsewhere lets go of the first
                for other in item["files"]:
                    if other is not file and other.get("album_id") == file["album_id"] and answers.get(other["file_id"], {}).get("action") == "keep":
                        answers.pop(other["file_id"])
        self.draw_group()

    def version_named(self, item: dict, file: dict, got) -> None:
        if not got:
            return
        name, remember = got
        answers = self.staged_of(item)
        answers[file["file_id"]] = {"action": "version", "note": name, "remember": remember}
        self.draw_group()

    def action_suggest(self) -> None:
        item = self.group()
        if item is None or item["resolved"] is not None or len(item["files"]) < 2:
            return
        answers = self.staged_of(item)
        for file in item["files"]:
            answers[file["file_id"]] = {"action": "keep" if file["file_id"] == item["suggest"]["file_id"] else ("trash" if item["relation"] == "identical" else "spare")}
        self.draw_group()
        self.notify(f"The suggestion: keep {self.name_of(item, item['suggest']['file_id'])} ({item['suggest']['reason']}). Enter resolves it.", timeout=6)

    @staticmethod
    def name_of(item: dict, file_id: int) -> str:
        return next((f["name"] for f in item["files"] if f["file_id"] == file_id), "?")

    # ------------------------------------------------------------------ deciding
    def action_resolve(self) -> None:
        item = self.group()
        if item is None or item["resolved"] is not None:
            return
        ok, why = self.state_of(item)
        if not ok:
            self.notify(why, severity="warning", timeout=6)
            return
        rows = [self.library.file_by_id(f["file_id"]) for f in item["files"]]
        answers = self.staged_of(item)
        choices = {fid: {"action": a["action"], "note": a.get("note", "")} for fid, a in answers.items()}
        try:
            with journal.record(self.library, "Decide a duplicate pair"):  # one step for `z`
                done = dupes.apply(self.library, self.settings, rows, choices, item["key"])
        except (dupes.Refused, OSError, ValueError, KeyError) as err:
            self.notify(f"Not done: {err}", severity="error", timeout=8)
            return
        for row in rows:
            if row.get("album_id") is not None:
                self.changes["albums"].add(row["album_id"])
        self.changes["trashed"].update(row["path"] for row in rows if choices[row["id"]]["action"] == "trash")
        for fid, answer in answers.items():
            if answer["action"] == "version" and answer.get("remember"):
                try:
                    labels.remember(self.library, answer["note"])
                except ValueError as err:
                    self.notify(str(err), severity="warning")
        self.staged.pop(item["key"], None)
        parts = [f"{done['trashed']} trashed" if done["trashed"] else "", "1 kept" if done["main"] else "", f"{done['spare']} spare" if done["spare"] else "",
                 f"{done['versions']} version(s)" if done["versions"] else ""]
        self.notify("Resolved: " + ", ".join(part for part in parts if part), timeout=5)
        self.after_decision(item["key"])

    def action_not_duplicate(self) -> None:
        item = self.group()
        if item is None or item["resolved"] is not None:
            return
        how = "kept as they are" if len(item["files"]) == 1 else "not a duplicate"
        dupes.mark(self.library, item["key"], how)
        self.staged.pop(item["key"], None)
        self.notify("Left as it is: not listed again." if len(item["files"]) == 1 else "Marked as not a duplicate: not listed again.", timeout=4)
        self.after_decision(item["key"])

    def after_decision(self, key: str) -> None:
        """The group is decided: with the resolved ones hidden it goes and the next one comes up, else it stays, marked."""
        at = self.at
        self.reload(keep_key=key if self.show == "all" else None)
        if self.show == "open":
            self.show_group(min(at, len(self.groups) - 1))

    def action_resolved(self) -> None:
        self.show = "all" if self.show == "open" else "open"
        self.reload()

    def action_refresh(self) -> None:
        item = self.group()
        self.reload(keep_key=item["key"] if item else None)

    def action_group(self, step: int) -> None:
        if not self.groups:
            return
        target = self.at + step
        if target >= len(self.groups):
            self.more()  # the end of what is listed: the next groups, when there are
        self.show_group(max(0, min(target, len(self.groups) - 1)))

    def action_swap(self) -> None:
        groups, files = self.query_one("#dgroups", DataTable), self.query_one("#dfiles", DataTable)
        self.set_focus(files if self.focused is groups else groups)

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        event.stop()
        if event.data_table.id == "dgroups":
            row = event.data_table.cursor_row  # (where it is now, not where it was when the message was sent)
            if row != self.at and 0 <= row < len(self.groups):  # the person moved it: another group
                self.at = row
                self.draw_group()
                if self.at >= len(self.groups) - 1:
                    self.more()
        elif event.data_table.id == "dfiles":
            self.draw_note()

    # ------------------------------------------------------------------ the review screen's tools, on the file under the cursor
    def row_of(self, file: dict):
        """The file as a row of the review screen (the one on its table when it is there)."""
        from bdnex.library import review_batch as batch

        for row in self.app.rows:
            if row.path == file["path"]:
                return row
        return batch.Row(file["path"], os.path.basename(os.path.dirname(file["path"])), None, file.get("album_id"), None, None, None, "ok", [], file["file_id"])

    def action_read(self) -> None:
        from bdnex.ui.review_tui import PageScreen

        file = self.file_under_cursor()
        if file is None:
            return
        if not file["exists"]:
            self.notify("This file is not on the disk.", severity="warning")
            return
        self.app.push_screen(PageScreen(file["name"], [(file["path"], file["format"], None)]))

    def action_match(self) -> None:
        """``o``: the album search, for the file under the cursor. It is linked at once (its page and cover are fetched in the background); then the group is read again."""
        from bdnex.ui.review_tui import FuzzyScreen

        file = self.file_under_cursor()
        if file is None:
            return
        row = self.row_of(file)
        if row.busy:
            self.notify("Still linking this file: wait for it to finish.", severity="warning")
            return
        self.app.push_screen(FuzzyScreen(self.app.hub, self.app.search_start(row), f"Which album is {file['name']}?", about=[file["name"]]),
                             lambda candidate: self.linked(row, candidate))

    def linked(self, row, candidate) -> None:
        if candidate is None:
            return
        if isinstance(candidate, str):
            self.notify("A Comic Vine volume is chosen from the review screen (`o`, then F4).", severity="warning", timeout=6)
            return
        self.app.link(row, candidate.url, candidate, advance=False)
        self.on_screen_resume()

    def action_edit(self) -> None:
        file = self.file_under_cursor()
        if file is None:
            return
        row = self.row_of(file)
        if row.busy:
            self.notify("Still linking this file: wait for it to finish.", severity="warning")
            return
        self.app.edit_row(row)

    def on_screen_resume(self, *_) -> None:
        """Back from a search, a form or the reader: this group as it is now. Its files may not be a duplicate any more (linked elsewhere, edited
        apart): then it goes. What was staged for it is dropped (its files changed); the other groups keep theirs."""
        item = self.group()
        if item is None:
            return
        fresh = dupes.one(self.library, self.settings, item["key"])
        if fresh is not None and [f["file_id"] for f in fresh["files"]] == [f["file_id"] for f in item["files"]] and self.same_albums(fresh, item):
            self.groups[self.at] = fresh
            self.draw_group()
            return
        self.staged.pop(item["key"], None)
        self.notify("No longer a duplicate, or changed: the group is read again.", timeout=4)
        self.reload()

    @staticmethod
    def same_albums(a: dict, b: dict) -> bool:
        return [f.get("album_id") for f in a["files"]] == [f.get("album_id") for f in b["files"]]

    # ------------------------------------------------------------------ many at once
    def action_settle(self) -> None:
        """``i``: every group of identical copies under one album keeps the suggested file and trashes the others (asked first, with an example)."""
        from bdnex.ui.review_tui import AskScreen

        found = dupes.best_of_identical(self.library, self.settings)
        if not found:
            self.notify("No group of identical copies under one album waits for you.", timeout=4)
            return
        trash = sum(1 for _, _, choices in found for c in choices.values() if c["action"] == "trash")
        _, rows, choices = found[0]
        example = next(r["path"] for r in rows if choices[r["id"]]["action"] == "keep")
        question = (f"{len(found)} group(s) of identical copies: keep the best file of each and move {trash} to the trash (restorable).\n"
                    f"For example, keep {os.path.basename(example)}. Go ahead?")
        self.app.push_screen(AskScreen(question, None), lambda yes: self.settled(found) if yes else None)

    def settled(self, found) -> None:
        trashed, failed = 0, []
        with journal.record(self.library, f"Trash the copies of {len(found)} identical pair(s)"):
            for key, rows, choices in found:
                try:
                    trashed += dupes.apply(self.library, self.settings, rows, choices, key)["trashed"]
                    self.changes["albums"].update(r["album_id"] for r in rows if r.get("album_id") is not None)
                    self.changes["trashed"].update(r["path"] for r in rows if choices[r["id"]]["action"] == "trash")
                except (dupes.Refused, OSError, ValueError) as err:
                    failed.append(f"{key}: {err}")
        self.notify(f"{trashed} file(s) moved to the trash" + (f"; {len(failed)} group(s) left for you" if failed else ""), timeout=6)
        self.reload()

    def action_close(self) -> None:
        self.dismiss(self.changes if (self.changes["albums"] or self.changes["trashed"]) else None)
