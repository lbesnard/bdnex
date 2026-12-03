"""What the folder tree, the duplicate screen and the bulk form add to ``ReviewApp`` (a mixin: the screen itself stays about one batch).

Every write goes through the library modules (``folders``, ``twins``, ``bulk``) with the screen's own library, like the other decisions;
the tree's counts are read in a worker with its own read-only library.
"""

from __future__ import annotations

import contextlib
import logging
import os
from typing import Optional

from rich.text import Text
from textual.widgets import Button, Checkbox, Input, Static
from textual.worker import get_current_worker

from bdnex.library import journal, review_batch as batch
from bdnex.organizer.template import form_fields_used
from bdnex.ui import review_panels as panels
from bdnex.ui.review_panels import TickTree

logger = logging.getLogger(__name__)


class ReviewExtras:
    """Keys: ``f`` the folder tree on or off, ``R`` the folder is reviewed, ``D`` the duplicate screen, ``E`` one form for the marked files,
    ``K`` series or one-shot, ``V`` the volume of this file."""

    folder_root = None
    folder_tree = None
    folder_names: dict = {}
    facet_tree = None
    move_tree = None
    move_root = None
    planned: Optional[dict] = None  # {file id: where a move would put it}, known a few seconds after the screen opens
    plan_dirty: set = set()  # albums changed since: their destinations are worked out again
    facet_choices: list = []  # [(group, value, files)] for the command palette
    folder_bad: dict = {}
    folder_checks: dict = {}  # folder -> why it is to check by hand (`folders.to_check`), known once the plan of the move is
    folder_current = ""
    counts_due = False

    # -- a line of tips at the bottom (a new one every few seconds; `?` has them all)
    def start_tips(self) -> None:
        self.tip_at = 0
        self.query_one("#tips").display = bool(self.view_extra.get("tips", True))
        self.show_tip()
        self.set_interval(9, self.next_tip)

    def show_tip(self) -> None:
        with contextlib.suppress(Exception):
            self.query_one("#tips", Static).update(Text(f"Tip: {panels.TIPS[self.tip_at % len(panels.TIPS)]}   (? help · Ctrl+P commands)"))

    def next_tip(self) -> None:
        self.tip_at += 1
        self.show_tip()

    def action_tips(self) -> None:
        tips = self.query_one("#tips")
        tips.display = not tips.display
        self.remember(tips=tips.display)

    def action_help(self) -> None:
        self.push_screen(panels.HelpScreen())

    # -- the layout as it was left (sizes of the panes dragged with the mouse, the tab of the left panel)
    def restore_layout(self) -> None:
        sizes = self.view_extra.get("sizes") or {}
        with contextlib.suppress(Exception):
            if sizes.get("folderpane"):
                self.query_one("#folderpane").styles.width = int(sizes["folderpane"])
            if sizes.get("facetbox"):
                self.query_one("#facetbox").styles.height = int(sizes["facetbox"])
            if sizes.get("detailrow"):
                self.query_one("#detailrow").styles.height = int(sizes["detailrow"])
            if self.view_extra.get("tab") in ("tab-folders", "tab-moves"):
                self.query_one("#trees").active = self.view_extra["tab"]

    def on_splitter_moved(self, event) -> None:
        self.remember(sizes={"folderpane": self.query_one("#folderpane").size.width, "facetbox": self.query_one("#facetbox").size.height,
                             "detailrow": self.query_one("#detailrow").size.height})

    def on_tabbed_content_tab_activated(self, event) -> None:
        if event.pane is not None and event.pane.id in ("tab-folders", "tab-moves") and self.view_extra.get("tab") != event.pane.id:
            self.remember(tab=event.pane.id)

    # -- Ctrl+P: every action of the screen by name (a filter value is found by `FacetCommands`)
    def get_system_commands(self, screen):
        from textual.app import SystemCommand

        yield from super().get_system_commands(screen)
        for title, help_text, callback in (
                ("Help: every key", "(?)", self.action_help),
                ("Tips line: show or hide", "the line of tips at the bottom", self.action_tips),
                ("Columns: choose what the table shows", "(C)", self.action_columns),
                ("Folders: show or hide the left panel", "the folders, the organised folders, the filters (f)", self.action_folders),
                ("Folder: mark it reviewed", "every file of the folder on the screen (R)", self.action_reviewed_folder),
                ("Folder: fine as it is (or check it again)", "a folder marked ≠ that really holds several series (X)", self.action_fine_folder),
                ("Duplicates: the other files of this album", "trash, make main, keep as a version (D)", self.action_duplicates),
                ("Duplicates: every group", "decide the files that look like one book, a group at a time (G)", self.action_duplicate_groups),
                ("Edit the marked files", "one form: fields, kind, a volume each (E)", self.action_bulk),
                ("Series or one-shot", "the marked files, or this one (K)", self.action_kind),
                ("Volume of this file", "type it, Enter goes to the next (V)", self.action_volume),
                ("Mark every file", "or none, when all are marked (m)", self.action_mark_all),
                ("Confirm or unconfirm", "this file, or every marked one: it turns green (k)", self.action_keep),
                ("Unlink this file", "it is asked about again by `bdnex import --skipped`; an unlink is not a confirmation (u)", self.action_unlink),
                ("No album online", "you looked: nothing exists for this file, so it stays without an album (l)", self.action_leave),
                ("Another album: search", "the whole album list (o)", self.action_other),
                ("Covers: the file's and the album's", "side by side (c)", self.action_cover),
                ("Everything: all the files", "the first thousand, in path order", lambda: self.open_selection("folder", "", "the collection"))):
            yield SystemCommand(title, help_text, callback)

    # -- where you were: `bdnex review --continue` opens the screen there again
    def remember_place(self, **values) -> None:
        """Keep a part of the screen's state (what is shown, the sort, the find boxes, the ticks) in the saved view, for ``--continue``."""
        place = dict(self.view_extra.get("last") or {})
        place.update(values)
        self.remember(last=place)

    def restore_place(self) -> None:
        """``--continue``: the selection that was on the screen when it was closed, and its sort; the find boxes and the ticks follow when the
        trees exist (``restore_trees``). Nothing is read that is not there any more: a folder that is gone just shows no files."""
        place = self.resume or {}
        with contextlib.suppress(Exception):
            self.query_one("#narrow", Checkbox).value = bool(place.get("narrow"))
        picks = [(kind, tuple(value) if kind == "facet" else value) for kind, value in place.get("picks") or []]
        if picks:
            self.pending_sort = place.get("sort")
            self.open_selections(picks, place.get("title") or "where you were", int(place.get("page") or 0))

    def restore_trees(self, which: str) -> None:
        """A tree was just built: its find box and its ticks as they were (``which``: ``folder``, ``planned`` or ``facet``)."""
        place = self.resume or {}
        tree = {"folder": self.folder_tree, "planned": self.move_tree, "facet": self.facet_tree}[which]
        if tree is None:
            return
        words = place.get("facetfind" if which == "facet" else "treefind") or ""
        if words:
            box = self.query_one("#facetfind" if which == "facet" else "#treefind", Input)
            if box.value != words:
                box.value = words  # (its Changed message filters every tree that exists)
            tree.find(words)
        ticked = (place.get("ticks") or {}).get(which) or []
        if ticked:
            tree.ticked = {tuple(key) if which == "facet" else key for key in ticked}
            tree.relabel()
            self.on_tick_tree_ticked(None)

    def restore_built_trees(self) -> None:
        for which in ("folder", "facet"):
            self.restore_trees(which)

    def after_sort_restored(self) -> None:
        sort, self.pending_sort = self.pending_sort, None
        keys = [key for key in self.view]
        if sort and sort[0] in keys:
            index = keys.index(sort[0])
            self.action_sort(index)
            if sort[1]:
                self.action_sort(index)  # (the same column again reverses it)

    # -- the left panel: the folders as they are, the organised folders, and the filters
    def want_tree(self) -> bool:
        if self.tree_pref is not None:
            return self.tree_pref
        return bool(self.view_extra.get("tree", True))

    def remember_tree(self, shown: bool) -> None:
        self.remember(tree=shown)

    def start_folders(self) -> None:
        self.plan_dirty, self.facet_choices, self.folder_bad = set(), [], {}
        self.query_one("#folderpane").display = self.want_tree()
        self.run_worker(self.read_folders, thread=True, group="folders", exclusive=True)

    def read_folders(self) -> None:
        """In a worker with its own read-only library: the counts of the folders and of the filters (fast: indexes), then where a move would put
        every file (about two seconds for 17 000 files), or, after an edit, only the albums that changed."""
        from bdnex.library import Library, browse, folders

        dirty, self.plan_dirty = set(self.plan_dirty), set()
        try:
            with Library.for_settings(self.settings, readonly=True) as library:
                strong = browse.strong_of(self.settings)
                levels = browse.file_levels(library, strong)  # one query, used twice (the folders, then the organised folders)
                root = folders.build(folders.progress(library, strong, levels))
                bad = folders.inconsistent(library)
                found = browse.facets(library, strong)
                names = folders.file_names(library)
                with contextlib.suppress(Exception):
                    self.call_from_thread(self.folders_ready, root, bad, found, names)
                if self.planned is None or dirty:
                    planned = browse.plan(library, self.settings, only=dirty or None, stop=lambda: get_current_worker().is_cancelled)
                else:
                    planned = {}
                move_root = None
                checks = None
                if self.planned is not None or planned:
                    merged = {**(self.planned or {}), **planned}
                    move_root = folders.build(browse.plan_counts(merged, {file_id: level for file_id, _, level in levels}))
                    checks = folders.to_check(library, merged, folders.fine_folders(library))  # the folders whose files would not land in one folder
        except browse.Stopped:  # the screen is closing, or newer counts were asked for: nothing to hand back
            return
        except Exception as err:
            logger.info("the folder tree could not be read: %s", err)
            return
        with contextlib.suppress(Exception):
            self.call_from_thread(self.plan_ready, planned, move_root, dirty, checks)

    def folders_ready(self, root, bad: dict, found: dict, names: Optional[dict] = None) -> None:
        from bdnex.library import folders

        self.folder_root, self.folder_bad = root, bad
        if self.folder_checks:  # the counts were read again: the folders to check stay marked
            self.folder_bad = self.checks_text()
            folders.annotate(root, self.folder_checks)
        self.folder_names = names or {}
        self.facet_choices = [(group, value, count) for group, values in found.items() for value, count in values]
        pane = self.query_one("#folderpane")
        if self.folder_tree is None:
            for waiting in ("#foldersloading", "#facetwait"):
                with contextlib.suppress(Exception):
                    self.query_one(waiting).remove()
            self.folder_tree = panels.FolderTree(root, id="foldertree")
            self.folder_tree.file_names = self.folder_names
            self.query_one("#folderslot").mount(self.folder_tree)
            self.facet_tree = panels.FacetTree(found, id="facettree")
            self.query_one("#facetslot").mount(self.facet_tree)
            self.call_after_refresh(self.restore_built_trees)
        else:
            self.folder_tree.file_names = self.folder_names
            self.folder_tree.refresh_counts(root)
            self.facet_tree.fill(found)
        self.counts_due = False
        self.update_title()
        pane.refresh()

    def action_find_folder(self) -> None:
        """``F``: the cursor goes to the find box above the trees (the panel is shown if it was hidden)."""
        pane = self.query_one("#folderpane")
        if not pane.display:
            self.action_folders()
        self.query_one("#treefind", Input).focus()

    def action_find_filter(self) -> None:
        """``S``: the cursor goes to the find box above the filters."""
        pane = self.query_one("#folderpane")
        if not pane.display:
            self.action_folders()
        self.query_one("#facetfind", Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        """Enter in a find box: on to its list, to pick a value."""
        if event.input.id == "facetfind":
            event.stop()
            (self.facet_tree or self.query_one("DataTable")).focus()
            return
        if event.input.id == "treefind":
            event.stop()
            tree = self.folder_tree if self.query_one("#trees").active == "tab-folders" else self.move_tree
            (tree or self.query_one("DataTable")).focus()

    def on_input_changed(self, event: Input.Changed) -> None:
        """The find box above the trees: as you type, only the folders that match (by their name or the name of a file in them) stay."""
        if event.input.id == "facetfind":
            event.stop()
            self.remember_place(facetfind=event.value)
            if self.facet_tree is not None:
                self.facet_tree.find(event.value)
            return
        if event.input.id != "treefind":
            return
        event.stop()
        self.remember_place(treefind=event.value)
        for tree in (self.folder_tree, self.move_tree):
            if tree is not None:
                tree.find(event.value)

    def plan_ready(self, planned: dict, move_root, dirty: set, checks: Optional[dict] = None) -> None:
        """Where a move would put the files is known (or known again for the albums that changed): the second tree, and the *Would go to* of the rows."""
        if self.planned is None:
            self.planned = {}
        if dirty:
            gone = {file_id for file_id, album in self.file_albums(self.planned).items() if album in dirty}
            for file_id in gone:
                self.planned.pop(file_id, None)
        self.planned.update(planned)
        if checks is not None:
            self.folder_checks = checks
            self.show_checks()
        if move_root is not None:
            self.move_root = move_root
            slot = self.query_one("#moveslot")
            if self.move_tree is None:
                self.move_tree = panels.FolderTree(move_root, id="movetree")
                slot.mount(self.move_tree)
                self.call_after_refresh(self.restore_trees, "planned")
                with contextlib.suppress(Exception):
                    self.query_one("#movewait").remove()
            else:
                self.move_tree.refresh_counts(move_root)
        for row in self.rows:
            if row.file_id in self.planned and (not row.dest or dirty):
                row.dest = self.planned[row.file_id]
                self.refresh_row(row)

    def file_albums(self, planned: dict) -> dict:
        """``{file id: album id}`` for the planned files, from the screen's own library (a cheap lookup: only used after an edit)."""
        ids = list(planned)
        found = {}
        for start in range(0, len(ids), 500):
            chunk = ids[start:start + 500]
            for row in self.library.conn.execute(f"SELECT id, album_id FROM files WHERE id IN ({','.join('?' * len(chunk))})", chunk):
                found[row["id"]] = row["album_id"]
        return found

    def schedule_counts(self) -> None:
        """A decision changed a file's state: the counts are read again in a moment (once, however many decisions come)."""
        if self.folder_tree is not None and not self.counts_due:
            self.counts_due = True
            self.set_timer(1.5, lambda: self.run_worker(self.read_folders, thread=True, group="folders", exclusive=True))

    def progress_text(self) -> str:
        root = self.folder_root
        return f" · reviewed {root.below_checked}/{root.total}" if root is not None and root.total else ""

    def action_folders(self) -> None:
        pane = self.query_one("#folderpane")
        pane.display = not pane.display
        for box in ("#treefind", "#facetfind"):
            self.query_one(box, Input).disabled = not pane.display  # (a hidden box would still take the keys)
        self.remember_tree(pane.display)
        table = self.query_one("DataTable")
        keep = table.cursor_row

        def redraw() -> None:  # the table has more or less room now: its last column takes what is left
            if self.rows:
                self.render_table()
                table.move_cursor(row=min(keep, len(self.rows) - 1))

        self.call_after_refresh(redraw)
        if pane.display and self.folder_tree is not None:
            self.folder_tree.focus()
        else:
            table.focus()

    def on_tree_node_selected(self, event) -> None:
        """A folder (either tree), a letter, or a filter value: all its files, everything below it, in the table."""
        data = event.node.data
        tree_id = getattr(event.control, "id", "")
        if data is None:
            return
        if tree_id == "facettree":
            if isinstance(data, tuple) and data[0] == "facet":
                self.open_selection("facet", data[1], f"{data[1][0]}: {data[1][1]}")
            elif isinstance(data, tuple) and data[0] == "letter":  # a letter: every value under it (alternatives of one group)
                leaves = event.control.leaves(event.node)
                if leaves:
                    group = leaves[0][1][0]
                    self.open_selections([("facet", leaf[1]) for leaf in leaves], f"{group}: {event.node.label.plain.split('  ')[0]}")
            return
        kind = "planned" if tree_id == "movetree" else "folder"
        if getattr(data, "group", ""):  # a group of letters: all the folders it holds
            self.open_selections([(kind, child.path) for child in data.children.values()], f"{data.group}: {len(data.children)} folders")
            return
        self.open_selection(kind, data.path, f"{'organised: ' if kind == 'planned' else ''}{data.path or 'the collection'}")

    def ticked_selections(self) -> list:
        return [sel for tree in (self.folder_tree, self.move_tree, self.facet_tree) if tree is not None for sel in tree.selections()]

    def on_tick_tree_ticked(self, event: TickTree.Ticked) -> None:  # (a mixin: no `@on`, which only a message pump's own class collects)
        count = len(self.ticked_selections())
        self.remember_place(ticks={"folder": sorted(self.folder_tree.ticked) if self.folder_tree is not None else [],
                                   "planned": sorted(self.move_tree.ticked) if self.move_tree is not None else [],
                                   "facet": sorted(self.facet_tree.ticked) if self.facet_tree is not None else []})
        self.query_one("#show-ticked", Button).label = f"Show ticked ({count})" if count else "Show ticked"

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "show-ticked":
            self.action_show_ticked()
        elif event.button.id == "clear-ticks":
            self.action_clear_ticks()

    def on_checkbox_changed(self, event: Checkbox.Changed) -> None:
        """Tell what the box does from now on."""
        if event.checkbox.id == "narrow":
            self.remember_place(narrow=bool(event.value))
        if event.checkbox.id == "narrow" and self.view_places + self.view_facets:
            self.say("Folders and filters work together: pick a folder, then a filter (or the other way round) to see the files that match both." if event.value
                     else "A click on a folder or a filter shows only what you clicked.")

    def action_show_ticked(self) -> None:
        picks = self.ticked_selections()
        if not picks:
            self.notify("Nothing ticked: space (or ctrl-click) ticks a folder or a filter.", timeout=4)
            return
        self.open_selections(picks, f"{len(picks)} ticked")

    def action_clear_ticks(self) -> None:
        for tree in (self.folder_tree, self.move_tree, self.facet_tree):
            if tree is not None:
                tree.clear_ticks()

    def open_folder(self, folder: str) -> None:
        self.open_selection("folder", folder, folder or "the collection")

    def open_facet(self, group: str, value: str) -> None:
        self.open_selection("facet", (group, value), f"{group}: {value}")

    def open_selection(self, kind: str, value, title: str) -> None:
        pick = (kind, value)
        if self.narrowing():
            # "Apply filters to folders": the click is added to what is on the screen. A folder keeps the filters; a filter keeps the folders and
            # the filters of the other groups (a filter of its own group replaces the old one).
            places, facets = list(self.view_places), list(self.view_facets)
            if kind == "facet":
                facets = [f for f in facets if f[1][0] != value[0]] + [pick]
            else:
                places = [pick]
            picks = places + facets
            if len(picks) > 1:
                title = " + ".join(self.pick_title(p) for p in picks) if kind != "facet" else f"{title} (in the folder)"
            self.open_selections(picks, title)
            return
        self.open_selections([pick], title)

    @staticmethod
    def pick_title(pick) -> str:
        kind, value = pick
        return f"{value[0]}: {value[1]}" if kind == "facet" else (f"organised: {value}" if kind == "planned" else value or "the collection")

    def narrowing(self) -> bool:
        try:
            return bool(self.query_one("#narrow", Checkbox).value)
        except Exception:  # (no box yet: the screen is still being built)
            return False

    def open_selections(self, picks: list, title: str, page: int = 0) -> None:
        """The files of one or several selections, one page (a batch size) at a time: folders and ``organised`` folders are alternatives, a group's
        values are alternatives, different groups go together. ``n`` and ``b`` turn the pages."""
        self.view_places = [p for p in picks if p[0] in ("folder", "planned")]
        self.view_facets = [p for p in picks if p[0] == "facet"]
        self.remember_place(picks=[[kind, value] for kind, value in picks], title=title, page=page, sort=None)
        only = picks[0] if len(picks) == 1 else None
        self.folder_current = only[1] if only and only[0] == "folder" else ""
        self.say(f"Reading {title}...")
        self.run_worker(lambda: self.weigh_selection(picks, title, page), thread=True, group="folder", exclusive=True)

    def weigh_selection(self, picks: list, title: str, page: int = 0) -> None:
        import time

        from bdnex.library import Library, browse

        started = time.monotonic()
        try:
            with Library.for_settings(self.settings, readonly=True) as library:
                rows = browse.rows_for_many(library, self.settings, picks, self.planned, self.batch_size, page * self.batch_size)
        except Exception as err:
            self.call_from_thread(self.show_error, str(err))
            return
        rows.selection = (picks, title, page)
        self.call_from_thread(self.show_folder, title, rows, time.monotonic() - started, page)

    def show_folder(self, title: str, rows, seconds: float, page: int = 0) -> None:
        """The files of a selection as a batch of their own (a later page replaces the page before it): ``b`` and ``n`` turn the pages, and,
        past the first and last page, go back and forth between the batches."""
        total = getattr(rows, "total", len(rows))
        if page > 0 and self.batches:
            self.batches[self.at] = rows
            self.batch_totals[self.at] = len(rows)
        else:
            self.batches.append(rows)
            self.batch_totals.append(len(rows))
            self.at = len(self.batches) - 1
            self.number = self.at + 1
        first = page * self.batch_size + 1
        pages = max(1, -(-total // self.batch_size))
        where = f"{first}-{first + len(rows) - 1} of {total}" if rows else "none"
        self.display(rows, f"{title}: {where}" + (f" · page {page + 1}/{pages}: n and b turn the pages" if pages > 1 else "") + f" · {seconds:.2f} s")
        if getattr(self, "pending_sort", None):
            self.after_sort_restored()
        if title in self.folder_bad:
            self.notify(f"{title}: {self.folder_bad[title]}", severity="warning", timeout=6)

    def page_step(self, step: int) -> bool:
        """``n`` / ``b`` inside a selection: the next or previous page of it. False when there is no further page that way (the batches go on)."""
        selection = getattr(self.rows, "selection", None)
        if not selection or self.loading:
            return False
        picks, title, page = selection
        total = getattr(self.rows, "total", 0)
        new = page + step
        if new < 0 or new * self.batch_size >= total:
            return False
        self.open_selections(picks, title, new)
        return True

    def checks_text(self) -> dict:
        """``{folder: why}`` of the folders to check that you have not said are fine (what the screen says when you open one)."""
        return {folder: entry["reason"] + (f" (would go to: {', '.join(entry['dests'])})" if len(entry["dests"]) > 1 else "")
                for folder, entry in self.folder_checks.items() if not entry["fine"]}

    def show_checks(self) -> None:
        """Mark the folders to check in the tree of the folders (a ``≠``), and say how many there are."""
        from bdnex.library import folders

        self.folder_bad = self.checks_text()
        if getattr(self, "folder_root", None) is not None:
            folders.annotate(self.folder_root, self.folder_checks)
            if self.folder_tree is not None:
                self.folder_tree.refresh_counts(self.folder_root)

    def action_fine_folder(self) -> None:
        """``X``: the folder on the screen is fine as it is (a folder that really holds several series): its ``≠`` goes dim and it is not counted. Again: look at it again."""
        from bdnex.library import folders

        folder = self.folder_current
        entry = self.folder_checks.get(folder)
        if entry is None:
            self.notify("This folder is not marked ≠ (nothing to check here).", timeout=4)
            return
        fine = not entry["fine"]
        folders.set_fine(self.library, folder, fine)
        entry["fine"] = fine
        self.show_checks()
        self.notify(f"{folder or 'the collection'}: " + ("fine as it is, not counted any more" if fine else "to check again"), timeout=4)

    def action_reviewed_folder(self) -> None:
        """Everything in the folder on the screen is looked at: marked reviewed (a flagged match is kept, nothing is moved or unlinked)."""
        from bdnex.library import folders

        if not self.rows:
            return
        folder = self.folder_current
        count = sum(1 for _ in folders.stored_files(self.library, folder, True))
        from bdnex.ui.review_tui import AskScreen

        def done(yes) -> None:
            if not yes:
                return
            marked = folders.mark_reviewed(self.library, folder, recursive=True)
            for row in self.rows:
                if not row.status and not row.busy:
                    row.status = "keep"
                    self.refresh_row(row)
            self.notify(f"{marked} file(s) marked reviewed", timeout=4)
            self.schedule_counts()

        self.push_screen(AskScreen(f"Mark the {count} file(s) of {folder or 'the collection'} as reviewed?", None), done)

    # -- duplicates
    def action_duplicate_groups(self) -> None:
        """``G``: every group of files that look like one book, one at a time (the web page's Duplicates view): answers staged, then resolved."""
        from bdnex.ui.review_duplicates import DuplicatesScreen

        self.push_screen(DuplicatesScreen(), self.duplicates_closed)

    def refresh_duplicates_chip(self) -> None:
        """How many groups wait for a decision, on the chip at the top (read in a worker with its own read-only library: a hundred milliseconds)."""
        self.run_worker(self.count_duplicates, thread=True, group="dupchip")

    def count_duplicates(self) -> None:
        from bdnex.library import Library, dupes

        try:
            with Library.for_settings(self.settings, readonly=True) as library:
                waiting = dupes.listing(library, self.settings, "open", "", 0, 1)["counts"]["open"]
        except Exception as err:  # a help on a chip: never a reason for the screen to fail
            logger.debug("the duplicates were not counted: %s", err)
            return
        with contextlib.suppress(Exception):
            self.call_from_thread(self.show_duplicates_count, waiting)

    def show_duplicates_count(self, waiting: int) -> None:
        from bdnex.ui.review_panels import DuplicatesChip

        with contextlib.suppress(Exception):
            self.query_one(DuplicatesChip).count(waiting)

    def duplicates_closed(self, changes) -> None:
        """Back from the duplicates screen: the files it trashed and the albums it changed are drawn again here."""
        if self.defer_start:  # the screen the app started on is closed: the review table starts now
            self.defer_start = False
            self.load_batch()
        self.refresh_duplicates_chip()  # (decided, or not a duplicate: the number moved)
        if not changes:
            return
        for row in self.rows:
            if row.path in changes["trashed"]:
                row.status = "trashed"
        self.refresh_album_rows(set(changes["albums"]))
        for row in self.rows:
            self.refresh_dest(row)
            self.refresh_row(row)
        self.schedule_counts()

    def action_duplicates(self) -> None:
        from bdnex.library import twins

        row = self.idle()
        if row is None:
            return
        found = twins.twins_of(self.library, row.path)
        info = twins.same_album(self.library, self.library.get_file(row.path) or {})
        links = [line for line in twins.same_album_lines(info) if not line.startswith("Same album")]  # (the files of the album are listed below)
        if not found:
            self.notify("This file is the only one of its album." + ("\n" + "\n".join(links) if links else ""), timeout=10 if links else 3)
            return
        lines = twins.describe(found, self.settings.duplicates.prefer)[len(found) * 2:]
        screen = panels.DuplicateScreen(row.album or "this album", found, [line for line in [*lines, "", *links] if line is not None])
        self.push_screen(screen, lambda answer: self.resolve_duplicate(row, answer) if answer else None)

    def resolve_duplicate(self, row, answer) -> None:
        from bdnex.library import twins

        action, path, note = answer
        album_id = row.album_id
        try:
            if action == "trash":
                twins.trash_file(self.library, self.settings, path)
                message = f"{os.path.basename(path)} is in the trash (`bdnex trash --restore` brings it back)"
                for other in self.rows:
                    if other.path == path:
                        other.status = "trashed"
                        self.refresh_row(other)
            elif action == "goto":  # the file's folder, opened in the table
                from bdnex.library import folders

                folder = folders.folder_of_stored(self.library._store(path))
                self.open_folder(folder)
                self.notify(f"{folder or 'the collection'}: {os.path.basename(path)}", timeout=5)
                return
            elif action == "main":
                twins.make_main(self.library, path)
                message = f"{os.path.basename(path)} is the main file now"
            elif action in ("version", "child"):
                new = twins.keep_as_version(self.library, path, action, note)
                message = f"{os.path.basename(path)} has an album of its own now (album {new}), a {action} of the first"
                if action == "version" and note.strip():
                    self.offer_to_remember(note.strip())
                for other in self.rows:
                    if other.path == path:
                        batch.record_manual(self.library, other, new)
            else:  # relink: the file belongs to another album
                for index, other in enumerate(self.rows):
                    if other.path == path:
                        self.query_one("DataTable").move_cursor(row=index)
                        self.action_other()
                        return
                self.notify("Open that file's folder, then `o` links it to another album.", timeout=5)
                return
        except Exception as err:
            self.notify(f"Not done: {err}", severity="error", timeout=8)
            return
        self.refresh_album_rows({album_id} if album_id is not None else set())
        for other in self.rows:
            self.refresh_dest(other)
            self.refresh_row(other)
        self.notify(message, timeout=6)
        self.schedule_counts()

    # -- many files, one form
    def action_bulk(self) -> None:
        from bdnex.library import bulk, manual
        from bdnex.library import labels

        rows = [r for r in self.rows if id(r) in self.marked and not r.busy] or ([self.current()] if self.current() else [])
        if not rows:
            return
        shared = bulk.shared(self.library, [r.album_id for r in rows])
        fields = [f for f in manual.FIELDS if f[0] in (*manual.SHARED, "category", "subseries", "cycle", "alternate_number")]
        files = []
        for r in rows:
            album = self.library.get_album(r.album_id) if r.album_id is not None else None
            number = "" if not album else (str(album["volume"]) if album.get("volume") is not None else (album.get("alternate_number") or ""))
            files.append((r.path, number, f"[{album['kind']}]" if album else "[no album]"))
        heading = f"{len(rows)} file(s): set what they share, the kind, a volume each"
        folders = {os.path.basename(os.path.dirname(r.path)) for r in rows}
        hints = {"series": folders.pop()} if len(folders) == 1 else {}  # (grey: the folder's name, only a suggestion for files with no series)
        restorable = any(manual.is_site_album(self.library, r.album_id) for r in rows)
        self.push_screen(panels.BulkScreen(heading, shared, fields, files, hints, restorable, labels.version_labels(self.settings, self.library),
                                                 path_fields=form_fields_used(self.settings.paths)), lambda got: self.apply_bulk(rows, got) if got else None)

    def apply_bulk(self, rows, got: dict) -> None:
        from bdnex.library import bulk, manual

        targets = [bulk.Target(r.path, r.album_id) for r in rows]
        try:
            with journal.record(self.library, f"Edit {len(rows)} file(s): " + (", ".join(sorted(got["values"])) or "the form")[:60]):  # one step for `z`
                out = bulk.apply(self.library, targets, got["values"], got["kind"], got["volumes"], specials=got.get("specials"),
                                 restore=got.get("restore"), site_of=lambda album_id: manual.site_form(self.settings, self.library, album_id))
        except Exception as err:
            self.notify(f"Not saved ({err}): nothing was changed", severity="error", timeout=8)
            return
        if not out.ok:
            self.notify("Nothing written: " + "; ".join(out.problems[:3]), severity="error", timeout=10)
            return
        version = got.get("version") or ""
        for row, target in zip(rows, targets):
            if row.album_id is None and target.album_id is not None:
                self.supersede(row)
                batch.record_manual(self.library, row, target.album_id)
            elif out.marked:  # only when the form confirmed the files (a category alone confirms nothing)
                row.status = row.status or "keep"
        self.refresh_album_rows({t.album_id for t in targets if t.album_id is not None})
        for row in rows:
            self.marked.discard(id(row))
            self.refresh_dest(row)
            self.refresh_row(row)
        left = f", {len(out.skipped)} left alone (no album)" if out.skipped else ""
        self.notify(f"{out.changed} album(s) changed, {out.created} written by hand, {out.marked} file(s) reviewed{left}", timeout=6)
        if version:
            self.make_versions(rows, version)
        self.schedule_counts()

    def action_undo_edit(self) -> None:
        """`z`: take back the last edit of the library (a form, a link, a decision...). Never a comic file: `U` takes back a Delete or a run."""
        self.turn_edit(True)

    def action_redo_edit(self) -> None:
        """`Z`: do again what `z` took back."""
        self.turn_edit(False)

    def turn_edit(self, back: bool) -> None:
        if self.loading or getattr(self, "organising", False):
            return
        try:
            done = journal.undo(self.library) if back else journal.redo(self.library)
        except LookupError as err:
            self.notify(str(err).capitalize() + ".", timeout=4)
            return
        except journal.Conflict as err:
            self.notify(str(err), severity="error", timeout=12)
            return
        except Exception as err:
            self.notify(f"Not done ({err}): nothing was changed", severity="error", timeout=8)
            return
        self.notify(f"{'Undone' if back else 'Done again'}: {done['label']} ({done['rows']} row(s))", timeout=6)
        selection = getattr(self.rows, "selection", None)
        if selection:  # the page on the screen is read again from the library
            picks, title, page = selection
            self.open_selections(picks, title, page)
        self.schedule_counts()

    def make_versions(self, rows, label: str) -> None:
        """Each file is another version of its album, called ``label`` (Dossier, Noir et blanc...): ``twins.keep_as_version``, the same as ``D`` then ``v``."""
        from bdnex.library import twins

        done, failed = 0, []
        with journal.record(self.library, f"{len(rows)} file(s) made “{label}” versions"):  # one step for `z`
            for row in rows:
                try:
                    new = twins.keep_as_version(self.library, row.path, "version", label)
                except Exception as err:  # (a file with no album: said, the others go on)
                    failed.append(f"{os.path.basename(row.path)}: {err}")
                    continue
                batch.record_manual(self.library, row, new)
                done += 1
        self.refresh_album_rows({r.album_id for r in rows if r.album_id is not None})
        for row in rows:
            self.refresh_dest(row)
            self.refresh_row(row)
        if failed:
            self.notify("Not a version: " + "; ".join(failed[:3]), severity="warning", timeout=8)
        if done:
            self.notify(f"{done} file(s) are now a version ({label}) of their album: each has an album of its own, linked to the first", timeout=7)
            self.offer_to_remember(label)

    def offer_to_remember(self, name: str) -> None:
        """A name for a version that is not in the list yet: offer to keep it (in the library, one list for this screen and the web page)."""
        from bdnex.library import labels

        if not labels.is_new(self.settings, self.library, name):
            return
        from bdnex.ui.review_tui import AskScreen

        def done(yes) -> None:
            if not yes:
                return
            try:
                labels.remember(self.library, name)
                self.notify(f"“{name}” will be offered next time (here and on the web page)", timeout=5)
            except ValueError as err:
                self.notify(str(err), severity="error", timeout=6)

        self.push_screen(AskScreen(f"Remember “{name}” in the list of versions, to pick it next time?", None), done)

    def action_edition(self) -> None:
        """``I``: which edition of its album the file is (the original or a reprint with its own cover, ISBN and pages). The screen shows the file's cover beside
        each edition's, downloads the ones still missing, and marks the one the cover looks like; Enter, ``m`` (by cover) or ``n`` (not chosen) answers."""
        from bdnex.library import editions
        from bdnex.ui.review_editions import EditionScreen

        row = self.idle()
        if row is None or row.album_id is None or row.file_id is None:
            self.notify("This file has no album yet.", timeout=3)
            return
        if len(editions.editions_of(self.library, self.library.get_album(row.album_id))) < 2:
            self.notify("This album has one edition (or its page has not been read yet).", timeout=4)
            return
        name = os.path.basename(row.path)

        def done(answer) -> None:
            if not answer:
                return
            what, found = answer
            try:
                with journal.record(self.library, f"Edition: {name}"):  # one step for `z`
                    editions.choose(self.library, row.path, found if what == "choose" else None)
            except (ValueError, KeyError) as err:
                self.notify(str(err), severity="error")
                return
            self.notify(f"{name} is now the chosen edition." if what == "choose" else f"{name}: no edition chosen.", timeout=4)

        self.push_screen(EditionScreen(row.file_id, f"Which edition is {name}?  ·  {row.album or ''}"), done)

    def action_kind(self) -> None:
        """Series or one-shot for the marked files (or the one under the cursor): a one-shot becomes a series (asked for its name), a series
        album a one-shot."""
        from bdnex.library import bulk
        from bdnex.ui.review_tui import AskScreen

        rows = [r for r in self.rows if id(r) in self.marked and not r.busy] or ([self.current()] if self.current() else [])
        albums = [self.library.get_album(r.album_id) for r in rows if r.album_id is not None]
        if not albums:
            self.notify("No album to change: link the file first (`o`), or `E` writes one by hand.", timeout=4)
            return
        if all(a["kind"] == "series" for a in albums):
            self.apply_bulk(rows, {"values": {}, "kind": bulk.ONESHOT, "volumes": {}})
            return
        guess = os.path.basename(os.path.dirname(rows[0].path))
        self.push_screen(AskScreen(f"Series name for {len(rows)} file(s)?", guess),
                         lambda name: self.apply_bulk(rows, {"values": {"series": name}, "kind": bulk.SERIES, "volumes": {}}) if name else None)

    def action_volume(self) -> None:
        """The number of the file under the cursor: a volume (5), or text for a tome with no number (HS 2, INT); Enter saves it and moves to the next file."""
        from bdnex.ui.review_tui import AskScreen

        row = self.idle()
        if row is None or row.album_id is None:
            self.notify("This file has no album yet.", timeout=3)
            return
        album = self.library.get_album(row.album_id) or {}
        current = str(album["volume"]) if album.get("volume") is not None else (album.get("alternate_number") or "")

        def done(text) -> None:
            if text is None:
                return
            if text == "-":
                volume, special = None, None
            elif text.isascii() and text.isdigit():
                volume, special = int(text), None
            else:  # a tome with no number: hors-série, intégrale...
                volume, special = None, text
            self.apply_bulk([row], {"values": {}, "kind": None, "volumes": {row.path: volume}, "specials": {row.path: special}})
            table = self.query_one("DataTable")
            if table.cursor_row + 1 < len(self.rows):
                table.move_cursor(row=table.cursor_row + 1)

        self.push_screen(AskScreen(f"Number of {os.path.basename(row.path)} (now {current or 'none'}): 5, or HS 2 / INT for a tome with no number, - to empty", current), done)
