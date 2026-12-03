"""The duplicates screen of the review screen (``G``): every group of files that look like one book, one group at a time.

The same work as the web page's Duplicates view, over the same code (``library/dupes.py``: the groups, the best file, the checks and the changes;
``library/labels.py``: the names of versions). Each file of the open group gets an answer (Keep, Spare version, Another version, Trash); nothing
changes until every file has one and the answers make sense, then Enter resolves the group and the next one comes up. *Not a duplicate* leaves
the files alone and the group is not listed again. The Library's own tools work from here: ``o`` links a file to another album, ``e`` edits its
album, ``r`` reads it; when they are done the group is read again and goes away if its files are not a duplicate any more.
"""

from __future__ import annotations

import os
import time
from functools import partial
from typing import Any, Optional

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, Checkbox, DataTable, Input, Label, Select, Static

from bdnex.formatting import human_size
from bdnex.library import dupes, journal, labels, twins
from bdnex.ui.review_modal import Modal
from bdnex.ui.review_tui import Pictures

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


COVERS_MAX = 4  # covers (and pages, in the compare view) shown side by side
KOMGA_KEPT = 300  # seconds Komga's list of books is kept (listing them is slow)
_komga: dict[str, Any] = {"key": None, "at": 0.0, "books": []}


def picture_mode(app) -> str:
    return getattr(getattr(getattr(app, "settings", None), "cover", None), "picture", "symbols")


def render_page(path: str, fmt: str, page: int, columns: int, rows: int, how: str = "symbols"):
    """``(the page as text, how many pages the file has, a real-picture sequence or None)``; the text is ``None`` when the page cannot be read.
    The same drawing as the page reader (chafa when installed, else half blocks); a real-picture mode (kitty, iTerm2, sixel) gives its sequence too."""
    from bdnex.importer import covers
    from bdnex.ui.cover_text import GRAPHICS, graphic, picture

    image, total = covers.page_image(path, fmt, page)
    if not image:
        return None, total, None
    sequence = graphic(image, columns, rows, how) if how in GRAPHICS else None
    if sequence:
        return Text("\n".join(" " * columns for _ in range(rows))), total, sequence
    text, _ = picture(image, columns, rows, use_chafa=how != "blocks")
    return text, total, None


class CompareScreen(Pictures, Modal):
    """The files of a group open at the same time, side by side, and one control turns the page of all of them (the web page's Compare): ← →, Home, End.
    A file with fewer pages says *end* while the others go on. Up to four files; the same drawing as the page reader."""

    BINDINGS = [Binding("escape", "close", "Back"), Binding("q", "close", "Back", show=False), Binding("z", "close", "Back", show=False),
                Binding("right", "turn(1)", "Next page"), Binding("left", "turn(-1)", "Previous page"),
                Binding("home", "turn(-1000)", "First page", show=False), Binding("end", "turn(1000)", "Last page", show=False),
                Binding("pagedown", "turn(5)", "5 pages on", show=False), Binding("pageup", "turn(-5)", "5 pages back", show=False)]
    CSS = """
    CompareScreen { align: center middle; background: $surface; }
    #cmpview { width: 100%; height: 100%; }
    #cmphead, #cmpfoot { height: 1; padding: 0 1; }
    #cmpgrid { height: 1fr; }
    .cmppane { width: 1fr; height: 100%; padding: 0 1; }
    """

    def __init__(self, title: str, files: list[tuple[str, str, str]]) -> None:
        super().__init__()
        self.title_text, self.files = title, files[:COVERS_MAX]  # files: (path, format, name)
        self.page, self.token = 0, 0
        self.totals: list[Optional[int]] = [None] * len(self.files)  # pages of each file, known once its first page is read
        self.deletes_kitty = False

    def compose(self) -> ComposeResult:
        with Vertical(id="cmpview"):
            yield Label(Text("Compare: " + self.title_text, style="bold"), id="cmphead")
            with Horizontal(id="cmpgrid"):
                for index, (_, _, name) in enumerate(self.files):
                    yield Static(Text("reading…", style="dim"), id=f"cmp{index}", classes="cmppane")
            yield Label("", id="cmpfoot")

    def on_mount(self) -> None:
        self.deletes_kitty = picture_mode(self.app) == "kitty"
        self.show()

    def most(self) -> int:
        return max((t for t in self.totals if t), default=1)

    def action_turn(self, step: int) -> None:
        self.page = max(0, min(self.page + step, self.most() - 1))
        self.show()

    def action_close(self) -> None:
        self.clear_graphic()
        self.dismiss(None)
        self.redraw_after()

    def pane_size(self) -> tuple[int, int]:
        size = self.app.size
        return max(12, (size.width - 2) // max(1, len(self.files)) - 3), max(8, size.height - 4)

    def show(self) -> None:
        self.token += 1
        self.run_worker(partial(self.load, self.token, self.page, *self.pane_size(), picture_mode(self.app)), thread=True, group="compare")

    def load(self, token: int, page: int, columns: int, rows: int, how: str) -> None:
        shown = []
        for index, (path, fmt, name) in enumerate(self.files):
            total = self.totals[index]
            if total and page >= total:
                shown.append((index, Text(f"end: {name} has no page {page + 1}", style="dim"), total, None))
                continue
            try:
                text, total, sequence = render_page(path, fmt, page, columns, rows, how)
                shown.append((index, text or Text("this page could not be read", style="yellow"), total, sequence))
            except Exception as err:  # a picture is a help: say why, never end the program
                shown.append((index, Text(f"could not read the picture: {err}", style="yellow"), total, None))
        try:
            self.app.call_from_thread(self.shown, token, page, shown)
        except Exception:
            pass

    def shown(self, token: int, page: int, shown: list) -> None:
        if token != self.token or not self.is_attached:
            return
        self.clear_graphic()
        sequences = []
        for index, text, total, sequence in shown:
            if total:
                self.totals[index] = total
            self.query_one(f"#cmp{index}", Static).update(text)
            if sequence:
                sequences.append((index, sequence))
        if sequences:
            self.call_after_refresh(self.draw_graphics, sequences)
        parts = [f"{name}: page {page + 1} of {self.totals[i] or '?'}" if not (self.totals[i] and page >= self.totals[i]) else f"{name}: end"
                 for i, (_, _, name) in enumerate(self.files)]
        self.query_one("#cmpfoot", Label).update(Text(f"page {page + 1} of {self.most()}  ·  ← → turn every page  ·  Home End  ·  PgUp PgDn 5 pages  ·  Esc back   —   " + "   ".join(parts), style="dim"))

    def draw_graphics(self, sequences: list) -> None:
        if not self.is_attached:
            return
        for index, sequence in sequences:
            region = self.query_one(f"#cmp{index}", Static).region
            self.place(sequence, region.x + 1, region.y)


class CoversScreen(Pictures, Modal):
    """``c``: the first page of every file of the group side by side, drawn the way ``cover.picture`` says (the same drawing as the review screen's
    ``c``: text, or a real picture in kitty / iTerm2 / sixel), each under its name and answer. ← → choose a file, ``z`` (or Enter) reads it full size
    with zoom, Esc closes."""

    BINDINGS = [Binding("escape", "close", "Close"), Binding("c", "close", "Close", show=False), Binding("q", "close", "Close", show=False),
                Binding("left", "pick(-1)", "Previous file"), Binding("right", "pick(1)", "Next file"),
                Binding("z", "zoom", "Full size, with zoom"), Binding("enter", "zoom", "Full size", show=False)]
    CSS = """
    CoversScreen { align: center middle; background: $surface; }
    #covview { width: 100%; height: 100%; }
    #covhead, #covfoot { height: 1; padding: 0 1; }
    #covgrid { height: 1fr; }
    .covcol { width: 1fr; height: 100%; padding: 0 1; }
    .covname { height: 2; }
    .covpic { height: 1fr; }
    """

    def __init__(self, title: str, files: list[dict], answers: dict, suggested: Optional[int], at: int = 0) -> None:
        super().__init__()
        self.title_text, self.files, self.answers, self.suggested = title, files[:COVERS_MAX], answers, suggested
        self.at, self.token = max(0, min(at, len(self.files) - 1)), 0
        self.deletes_kitty = False

    def compose(self) -> ComposeResult:
        with Vertical(id="covview"):
            yield Label(Text("Covers: " + self.title_text, style="bold"), id="covhead")
            with Horizontal(id="covgrid"):
                for index, _ in enumerate(self.files):
                    with Vertical(classes="covcol"):
                        yield Static("", id=f"covname{index}", classes="covname")
                        yield Static(Text("reading…", style="dim"), id=f"covpic{index}", classes="covpic")
            yield Label(Text("← → choose a file · z or Enter: full size, with zoom · c / Esc: close", style="dim"), id="covfoot")

    def on_mount(self) -> None:
        self.deletes_kitty = picture_mode(self.app) == "kitty"
        self.names()
        self.run_worker(partial(self.load, *self.pane_size(), picture_mode(self.app)), thread=True, group="covers")

    def pane_size(self) -> tuple[int, int]:
        size = self.app.size
        return max(12, (size.width - 2) // max(1, len(self.files)) - 3), max(8, size.height - 6)

    def names(self) -> None:
        for index, file in enumerate(self.files):
            star = "★ " if self.suggested == file["file_id"] and len(self.files) > 1 else ""
            answer = self.answers.get(file["file_id"])
            word, colour = (ANSWERS[answer["action"]] if answer else ("no answer yet", "dim"))
            head = Text((("▶ " if index == self.at else "  ") + star + file["name"]), style="bold reverse" if index == self.at else "bold")
            head.append("\n" + word, style=f"bold {colour}" if answer else "dim")
            self.query_one(f"#covname{index}", Static).update(head)

    def load(self, columns: int, rows: int, how: str) -> None:
        shown = []
        for index, file in enumerate(self.files):
            try:
                text, _, sequence = render_page(file["path"], file["format"], 0, columns, rows, how)
                shown.append((index, text or Text("the first page could not be read", style="yellow"), sequence))
            except Exception as err:  # a picture is a help: say why, never end the program
                shown.append((index, Text(f"could not read the picture: {err}"[:columns * 3], style="yellow"), None))
        try:
            self.app.call_from_thread(self.shown, shown)
        except Exception:  # closed while the thread read
            pass

    def shown(self, shown: list) -> None:
        if not self.is_attached:
            return
        sequences = []
        for index, text, sequence in shown:
            self.query_one(f"#covpic{index}", Static).update(text)
            if sequence:
                sequences.append((index, sequence))
        self.clear_graphic()
        if sequences:
            self.call_after_refresh(self.draw_graphics, sequences)

    def draw_graphics(self, sequences: list) -> None:
        if not self.is_attached:
            return
        for index, sequence in sequences:
            region = self.query_one(f"#covpic{index}", Static).region
            self.place(sequence, region.x + 1, region.y)

    def action_pick(self, step: int) -> None:
        self.at = max(0, min(self.at + step, len(self.files) - 1))
        self.names()

    def action_zoom(self) -> None:
        from bdnex.ui.review_tui import PageScreen

        file = self.files[self.at]
        self.clear_graphic()
        self.app.push_screen(PageScreen(file["name"], (file["path"], file["format"], None)))

    def on_screen_resume(self, *_) -> None:
        """Back from the full-size reader: the covers are drawn again (a real picture is wiped when a screen is pushed over it)."""
        if self.is_attached:
            self.run_worker(partial(self.load, *self.pane_size(), picture_mode(self.app)), thread=True, group="covers")

    def action_close(self) -> None:
        self.clear_graphic()
        self.dismiss(self.at)
        self.redraw_after()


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
        Binding("c", "covers", "Covers"), Binding("z", "read", "Full size, with zoom"), Binding("p", "compare", "Compare the pages"),
        Binding("f", "reason", "Filter by reason"), Binding("d", "reopen", "Decide again", show=False),
        Binding("g", "komga", "Open in Komga", show=False),
    ]
    CSS = """
    DuplicatesScreen { align: center middle; background: $surface; }
    #dupscreen { width: 100%; height: 100%; }
    #dtop { height: 1; padding: 0 1; background: $boost; }
    #dmain { height: 1fr; }
    #dleft { width: 44; border-right: tall $accent 40%; }
    #dgroupslabel, #dfileslabel { height: 1; padding: 0 1; background: $boost; }
    #dgroups { height: 1fr; }
    #dright { width: 1fr; }
    #dhead { height: auto; padding: 0 1; }
    #dcovers { height: auto; padding: 0 1; }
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
        self.why = ""  # the reason the groups are narrowed to (`f` goes through them)
        self.cover_cache: dict[tuple, Text] = {}  # (file id, columns, rows) -> its first page as text
        self.cover_token = 0

    # ------------------------------------------------------------------ layout
    def compose(self) -> ComposeResult:
        with Vertical(id="dupscreen"):
            yield Static("", id="dtop")
            with Horizontal(id="dmain"):
                with Vertical(id="dleft"):
                    yield Label(Text("Groups", style="bold"), id="dgroupslabel")
                    yield DataTable(id="dgroups", cursor_type="row", zebra_stripes=True)
                with Vertical(id="dright"):
                    yield Static("", id="dhead")
                    yield Static("", id="dcovers")
                    yield Label(Text("Files of this group:  ↑ ↓ choose a file, then answer it  (k keep · s spare · v another version · t trash)", style="bold"), id="dfileslabel")
                    yield DataTable(id="dfiles", cursor_type="row", zebra_stripes=True)
                    yield Static("", id="dnote")
            yield Static(Text("k keep · s spare version · v another version · t trash · u clear · S the suggestion · Enter resolve · n not a duplicate · "
                              "[ ] groups · c covers · z full size · p compare pages · o match with an album · e edit · g Komga · f filter · a resolved · i settle identical · Esc back", style="dim"), id="dkeys")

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
        found = dupes.listing(self.library, self.settings, self.show, self.why, 0, PAGE)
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
            found = dupes.listing(self.library, self.settings, self.show, self.why, len(self.groups), PAGE)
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
        text += f"   · only “{self.why}”" if self.why else ""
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
            style = ("bold " if answer and answer["action"] == "keep" else "") + (ANSWERS[answer["action"]][1] if answer else ("red" if file["damaged"] else ""))
            files.add_row(label, Text(suggested + file["name"] + flags, style=style), file["format"].upper(),
                          str(file["pages"]) if file["pages"] is not None else "?", human_size(file["size"]), file.get("quality") or "", tags,
                          file.get("dest") or "", key=str(file["file_id"]))
        if item["files"]:
            files.move_cursor(row=min(cursor, len(item["files"]) - 1))
        self.draw_note()
        self.show_covers()

    def draw_note(self) -> None:
        item = self.group()
        note = self.query_one("#dnote", Static)
        if item is None:
            return
        file = self.file_under_cursor()
        lines = Text()
        answers = self.staged_of(item)
        if len(item["files"]) > 1 and item["resolved"] is None:
            lines.append(f"★ suggested: keep {self.name_of(item, item['suggest']['file_id'])} ({item['suggest']['reason']}) — S takes the suggestion\n", style="bold")
        if item["resolved"] is None:
            if answers:
                lines.append("your answers:  ", style="dim")
                for each in item["files"]:
                    answer = answers.get(each["file_id"])
                    if answer:
                        word, colour = ANSWERS[answer["action"]]
                        lines.append(f"{word.upper()} ", style=f"bold {colour}")
                        lines.append(each["name"] + "   ", style=colour)
                    else:
                        lines.append("? ", style="bold yellow")
                        lines.append(each["name"] + "   ", style="yellow")
                lines.append("\n")
            else:
                lines.append("nothing answered yet: k / s / v / t on each file, or S for the suggestion\n", style="dim")
        if file is not None:
            lines.append("▶ the file under the cursor: ", style="dim")
            lines.append(file["name"] + "\n", style="bold")
            bad = dupes.tags_disagree(file)
            if bad:
                lines.append("⚠ its own tags say: " + " · ".join(f"{name} “{mine}” (the album: {theirs})" for name, mine, theirs in bad) + "\n", style="yellow")
            elif file.get("album") and file.get("says"):
                lines.append("✓ its own tags agree with the album\n", style="green")
            if file.get("album") and (item["common"].get("album_id") is None or not item["common"].get("same_album")):
                lines.append("album: " + dupes.album_label(file["album"]) + "\n")
            lines.append(f"now: {file['where']}\n", style="dim")
            row = self.library.file_by_id(file["file_id"])
            for link in (twins.same_album_lines(twins.same_album(self.library, row)) if row else []):
                if not link.startswith("Same album"):  # (the files of the album are in the table above)
                    lines.append(link + "\n", style="magenta")  # what its album is a version of, and its versions, with their files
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
            self.show_covers()  # (the cover of the file under the cursor is the one with its name lit)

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
        self.app.push_screen(PageScreen(file["name"], (file["path"], file["format"], None)))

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
        self.app.hub.load_list()  # (the album list is read when it is first wanted: the screen opened without it)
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

    # ------------------------------------------------------------------ the covers
    def cover_size(self, count: int) -> tuple[int, int]:
        """The width of each cover (the files share the width of the right pane) and how many rows of text each one may take."""
        width = self.query_one("#dright").size.width or max(40, self.app.size.width - 46)
        columns = max(12, min(36, (width - 2 - 2 * (count - 1)) // max(1, count)))
        rows = max(0, min(18, self.app.size.height - 15 - count))
        return columns, rows

    def show_covers(self) -> None:
        """The first page of each file of the group, side by side, as the web page's cards show them (drawn in a worker: a file is opened for each)."""
        box = self.query_one("#dcovers", Static)
        item = self.group()
        if item is None:
            box.update("")
            return
        files = item["files"][:COVERS_MAX]
        columns, rows = self.cover_size(len(files))
        if rows < 6:  # a small terminal: the facts are enough, `c` compares the pages full screen
            box.display = False
            return
        box.display = True
        missing = [f for f in files if (f["file_id"], columns, rows) not in self.cover_cache]
        if not missing:
            box.update(self.covers_text(item, columns, rows))
            return
        box.update(Text("reading the covers…", style="dim"))
        self.cover_token += 1
        self.run_worker(partial(self.load_covers, self.cover_token, [(f["file_id"], f["path"], f["format"]) for f in missing], columns, rows, item["key"],
                                picture_mode(self.app)), thread=True, group="dcovers")

    def load_covers(self, token: int, specs: list, columns: int, rows: int, key: str, how: str) -> None:
        found = {}
        for file_id, path, fmt in specs:
            try:
                text, _, _ = render_page(path, fmt, 0, columns, rows, "symbols" if how not in ("blocks", "symbols") else how)  # (text here: a real picture would stay on the terminal)
                found[file_id] = text or Text("(not a picture)", style="dim")
            except Exception as err:
                found[file_id] = Text(f"(cannot read: {err})"[:columns * 2], style="yellow")
        try:
            self.app.call_from_thread(self.covers_ready, token, key, columns, rows, found)
        except Exception:
            pass

    def covers_ready(self, token: int, key: str, columns: int, rows: int, found: dict) -> None:
        for file_id, text in found.items():
            self.cover_cache[(file_id, columns, rows)] = text
        item = self.group()
        if token == self.cover_token and self.is_attached and item is not None and item["key"] == key:
            self.query_one("#dcovers", Static).update(self.covers_text(item, columns, rows))

    def covers_text(self, item: dict, columns: int, rows: int) -> Text:
        """The covers side by side, each under its file's name and answer (so what is decided shows next to the picture)."""
        files = item["files"][:COVERS_MAX]
        cursor = self.query_one("#dfiles", DataTable).cursor_row
        answers = self.staged_of(item)
        panes = []
        for index, file in enumerate(files):
            star = "★ " if item["suggest"]["file_id"] == file["file_id"] and len(item["files"]) > 1 else ""
            name = Text((star + file["name"])[:columns].ljust(columns), style="bold reverse" if index == cursor else "bold")
            answer = answers.get(file["file_id"])
            label, colour = (ANSWERS[answer["action"]][0], ANSWERS[answer["action"]][1]) if answer else ("no answer yet", "dim")
            state = Text(label[:columns].ljust(columns), style=f"bold {colour}" if answer else "dim")
            lines = [name, state]
            for line in self.cover_cache.get((file["file_id"], columns, rows), Text("")).split("\n"):
                line.append(" " * max(0, columns - line.cell_len))
                lines.append(line)
            panes.append(lines)
        out = Text()
        for row in range(max(len(pane) for pane in panes)):
            for index, pane in enumerate(panes):
                out.append_text(pane[row] if row < len(pane) else Text(" " * columns))
                if index < len(panes) - 1:
                    out.append("  ")
            out.append("\n")
        return out

    def on_resize(self, *_) -> None:
        self.cover_cache.clear()
        if self.is_attached and self.groups:
            self.show_covers()

    def action_covers(self) -> None:
        """``c``: the first page of every file of the group, side by side (the review screen's ``c``, for a group), then ``z`` for one full size."""
        item = self.group()
        if item is None:
            return
        files = [f for f in item["files"] if f["exists"]]
        if not files:
            self.notify("None of these files is on the disk.", severity="warning", timeout=4)
            return
        under = self.file_under_cursor()
        at = next((i for i, f in enumerate(files) if under is not None and f["file_id"] == under["file_id"]), 0)
        self.app.push_screen(CoversScreen(dupes.album_label(item["common"]) or item["files"][0]["name"], files, self.staged_of(item), item["suggest"]["file_id"], at))

    def action_compare(self) -> None:
        """``p``: every file of the group, page by page, side by side, one control for all of them (the web page's Compare)."""
        item = self.group()
        if item is None:
            return
        files = [(f["path"], f["format"], f["name"]) for f in item["files"] if f["exists"]]
        if len(files) < 2:
            self.notify("Compare needs two files that are on the disk: `r` reads one.", severity="warning", timeout=4)
            return
        self.app.push_screen(CompareScreen(dupes.album_label(item["common"]) or item["files"][0]["name"], files))

    # ------------------------------------------------------------------ narrowing, deciding again, Komga
    def action_reason(self) -> None:
        """``f``: only the groups found for one reason (identical bytes, the same album, a similar cover, a spare version…), then the next reason, then all."""
        reasons = ["", *dupes.WHY]
        self.why = reasons[(reasons.index(self.why) + 1) % len(reasons)]
        self.reload()
        self.notify(f"Only the groups found because of: {self.why}" if self.why else "Every reason.", timeout=3)

    def action_reopen(self) -> None:
        """``d``: a decided group (shown with ``a``) is listed again, to decide it again."""
        item = self.group()
        if item is None or item["resolved"] is None:
            self.notify("This group is not decided: `a` shows the decided ones.", timeout=3)
            return
        dupes.unmark(self.library, item["key"])
        self.staged.pop(item["key"], None)
        self.reload(keep_key=item["key"])
        self.notify("Listed again: answer each file.", timeout=3)

    def action_komga(self) -> None:
        """``g``: the file's book in Komga, opened in the browser (or its address copied): paired by file name and size, as `bdnex komga show` does."""
        file = self.file_under_cursor()
        if file is None:
            return
        config = self.settings.komga
        if not (config.url and (config.api_key or (config.username and config.password))):
            self.notify("Komga is not set up: put its address in `komga.url` and an API key in `komga.api_key` (`bdnex config --edit`).", severity="warning", timeout=8)
            return
        self.notify("Asking Komga…", timeout=3)
        self.run_worker(partial(self.ask_komga, {"path": file["path"], "size": file["size"]}), thread=True, group="komga")

    def ask_komga(self, file: dict) -> None:
        from bdnex import komga

        config = self.settings.komga
        try:
            key = (config.url, config.api_key, config.username)
            if _komga["key"] != key or time.monotonic() - _komga["at"] > KOMGA_KEPT:
                _komga.update(key=key, at=time.monotonic(), books=list(komga.Client(config).books()))
            found = komga.match([file], _komga["books"])
        except Exception as err:  # Komga down, a wrong key: said, never a reason for the screen to fail
            self.app.call_from_thread(self.komga_answer, None, f"Komga: {err}")
            return
        if found["pairs"]:
            _, book, _ = found["pairs"][0]
            self.app.call_from_thread(self.komga_answer, f"{config.url.rstrip('/')}/book/{book['id']}", "")
        else:
            self.app.call_from_thread(self.komga_answer, None, "Several books of Komga look like this file: bdnex does not guess." if found["ambiguous"]
                                      else "Komga does not have this file (is its library scanned? the file name and size must be the same).")

    def komga_answer(self, url: Optional[str], problem: str) -> None:
        from bdnex.ui.review_tui import open_in_browser, show_address

        if url is None:
            self.notify(problem, severity="warning", timeout=8)
        elif not open_in_browser(url):
            show_address(self.app, url)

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
