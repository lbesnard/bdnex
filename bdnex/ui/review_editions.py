"""The editions of the album of one file (``I`` on the review screen): the original and its reprints, each with its cover, publisher, pages and weight,
the file's cover beside the highlighted edition's, the one the file's cover looks like marked. The covers still to download come in the background
(workers with their own read-only library); the list fills in as they arrive. The screen only asks: what it dismisses with is applied by the app.

Dismisses with ``("choose", edition id)``, ``("clear", None)`` (not chosen: the original's facts) or ``None``."""

from __future__ import annotations

import logging
from typing import Optional

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import Label, OptionList, Static
from textual.widgets.option_list import Option

from bdnex.library import Library, editions
from bdnex.ui.review_modal import Modal

logger = logging.getLogger(__name__)


class EditionScreen(Modal):
    BINDINGS = [Binding("escape", "close", "Close"), Binding("q", "close", "Close", show=False),
                Binding("enter", "choose", "This is the file's edition"), Binding("m", "by_cover", "Match by cover"),
                Binding("n", "clear", "Not chosen")]
    CSS = """
    EditionScreen { align: center middle; }
    #editionbox { width: 96%; height: 92%; border: round $accent; padding: 1 2; background: $surface; }
    #edrow { height: 1fr; }
    #edlist { width: 56%; height: 100%; }
    #edpics { width: 1fr; height: 100%; padding-left: 2; overflow: hidden; }
    #edstatus { height: 1; }
    """

    def __init__(self, file_id: int, title: str) -> None:
        super().__init__()
        self.file_id, self.title_text = file_id, title
        self.data: Optional[dict] = None
        self.downloading = False
        self.file_picture: Optional[Text] = None
        self.draw_seq = 0
        self.message = ""

    def compose(self) -> ComposeResult:
        with Vertical(id="editionbox"):
            yield Label(Text(self.title_text, style="bold"), id="edtitle")
            with Horizontal(id="edrow"):
                yield OptionList(id="edlist")
                yield Static(Text("reading the editions...", style="dim"), id="edpics")
            yield Label(Text("", style="dim"), id="edstatus")
            yield Label(Text("↑↓ look at an edition · Enter: the file is this one · [M]atch by cover · [N]ot chosen (the original's facts) · Esc closes", style="dim"))

    def on_mount(self) -> None:
        self.query_one("#edlist", OptionList).focus()
        self.run_worker(self.load, thread=True, group="editions")

    # -- the reading: a worker with its own library (a screen's thread never waits for the disk)
    def load(self) -> None:
        try:
            with Library.for_settings(self.app.settings, readonly=True) as library:
                row = library.file_by_id(self.file_id)
                data = editions.panel(self.app.settings, library, row) if row else None
                file_picture = self.pictures(editions.local_cover(row)) if row else None
        except Exception as err:  # a help: its failure is said on the screen
            logger.debug(f"editions not read: {err}", exc_info=True)
            self.app.call_from_thread(self.said, f"could not read the editions: {err}")
            return
        try:
            self.app.call_from_thread(self.show_data, data, file_picture)
        except Exception:  # closed while the thread read
            return

    def pictures(self, image: Optional[bytes]) -> Optional[Text]:
        from bdnex.ui.cover_text import picture

        if not image:
            return None
        columns = max(16, min(32, (self.app.size.width * 4 // 10 - 8) // 2))
        rows = max(8, min(24, self.app.size.height - 14))
        try:
            return picture(image, columns, rows, use_chafa=getattr(self.app.settings.cover, "picture", "symbols") != "blocks")[0]
        except Exception:
            return None

    def said(self, text: str) -> None:
        self.message = text  # kept: the next reading of the list does not wipe it
        if self.is_attached:
            self.query_one("#edstatus", Label).update(Text(text, style="yellow"))

    def show_data(self, data: Optional[dict], file_picture: Optional[Text]) -> None:
        if not self.is_attached or data is None:
            return
        self.data, self.file_picture = data, file_picture or self.file_picture
        options = self.query_one("#edlist", OptionList)
        kept = options.highlighted
        by = (data["suggestion"] or {}).get("id")
        options.clear_options()
        for edition in data["editions"]:
            marks = ("●" if edition["chosen"] else " ") + ("★" if edition["id"] == by else " ")
            cover = f"{edition['score']:.0f}%" if edition["score"] is not None else ("  –" if edition["has_cover"] else "...")
            pages = (edition["pages"] or "?") + ("=" if edition["pages_agree"] else "")
            line = f"{marks} {edition['name']:<7} {(edition['publisher'] or '')[:16]:<16} {(edition['printed'] or edition['date'] or ''):<8} {pages:>5}p {(edition['weight'] or ''):>6}  cover {cover}"
            options.add_option(Option(line, id=edition["id"]))
        if data["editions"]:
            options.highlighted = min(kept or 0, len(data["editions"]) - 1)
        missing = data["missing"]
        note = ("● chosen · ★ the cover looks like the file · = as many pages as the file" if data["editions"] else "this album has no other edition")
        waiting = f" · {missing} cover(s) downloading..." if missing and self.downloading else f" · {missing} cover(s) not downloaded" if missing else ""
        self.query_one("#edstatus", Label).update(Text(self.message, style="yellow") if self.message else Text(note + waiting, style="dim"))
        self.draw_pair()
        if missing and not self.downloading:
            self.downloading = True
            self.run_worker(self.download, thread=True, group="download")

    # -- the covers still missing, one at a time: the list is read again after each
    def download(self) -> None:
        from bdnex.importer.registry import create_source

        settings = self.app.settings
        try:
            with Library.for_settings(settings, readonly=True) as library:
                row = library.file_by_id(self.file_id)
                album = library.get_album(row["album_id"]) if row and row.get("album_id") is not None else None
                options = editions.editions_of(library, album)
                source = create_source(settings.source, library, settings)
                todo = editions.missing_covers(settings, album, options) if album else []
            for edition in todo:
                if not self.is_attached:
                    return
                if editions.download_covers(settings, source, album, [edition]):
                    self.app.call_from_thread(self.refreshed)
        except Exception as err:  # a help: a cover that does not come is no reason to stop the screen
            logger.debug(f"covers not downloaded: {err}", exc_info=True)
            try:
                self.app.call_from_thread(self.said, f"covers not downloaded: {err}")
            except Exception:  # the screen is gone
                pass
        finally:
            self.downloading = False

    def refreshed(self) -> None:
        self.message = ""  # a new cover came: what was said about the old state no longer holds
        if self.is_attached:
            self.run_worker(self.load, thread=True, group="editions")

    # -- the highlighted edition's cover beside the file's
    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()  # (the list takes Enter itself: it is the answer)
        self.action_choose()

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        self.draw_pair()

    def draw_pair(self) -> None:
        if not self.is_attached or not self.data:
            return
        options = self.query_one("#edlist", OptionList)
        at = options.highlighted
        shown = self.data["editions"][at] if at is not None and at < len(self.data["editions"]) else None
        self.draw_seq += 1
        mine = self.draw_seq  # (a worker is never cancelled: an answer to an older highlight is just not shown)
        self.run_worker(lambda: self.draw_in_worker(shown, mine), thread=True, group="pictures")

    def draw_in_worker(self, shown: Optional[dict], mine: int) -> None:
        picture = None
        if shown and shown["has_cover"]:
            try:
                with Library.for_settings(self.app.settings, readonly=True) as library:
                    row = library.file_by_id(self.file_id)
                    album = library.get_album(row["album_id"])
                    found = editions.find(editions.editions_of(library, album), shown["id"])
                    path = editions.cover_file(self.app.settings, album, found) if found else None
                    picture = self.pictures(path.read_bytes()) if path else None
            except Exception:
                picture = None
        try:
            self.app.call_from_thread(self.put_pictures, shown, picture, mine)
        except Exception:
            return

    def put_pictures(self, shown: Optional[dict], picture: Optional[Text], mine: int) -> None:
        if not self.is_attached or mine != self.draw_seq:
            return
        text = Text("the file\n", style="bold")
        text.append_text(self.file_picture if self.file_picture is not None else Text("(no picture)", style="dim"))
        text.append("\n\n" + (f"edition {shown['name']}\n" if shown else "no edition\n"), style="bold")
        text.append_text(picture if picture is not None else Text("(cover not downloaded yet)" if shown else "", style="dim"))
        self.query_one("#edpics", Static).update(text)

    # -- the answers
    def highlighted_id(self) -> Optional[str]:
        at = self.query_one("#edlist", OptionList).highlighted
        if not self.data or at is None or at >= len(self.data["editions"]):
            return None
        return self.data["editions"][at]["id"]

    def action_choose(self) -> None:
        found = self.highlighted_id()
        if found:
            self.dismiss(("choose", found))

    def action_by_cover(self) -> None:
        best = (self.data or {}).get("suggestion")
        if best:
            self.dismiss(("choose", best["id"]))
        else:
            self.said("no edition stands out by its cover yet: wait for the covers, or choose by hand")

    def action_clear(self) -> None:
        self.dismiss(("clear", None))

    def action_close(self) -> None:
        self.dismiss(None)
