"""``bdnex`` with no command, in a terminal: the screen. An empty library says what to do first: import."""

from __future__ import annotations

import os
import sys
from typing import Optional

from bdnex.ui import context

WELCOME = ("Your library is empty.\n\n"
           "bdnex first reads your comics: it matches each file to its album on Bédéthèque and keeps the result in the library. "
           "Nothing in your folder is changed by that step.\n\n"
           "Give the folder that holds your comics. bdnex closes this screen, imports them (it asks when a match is unclear), "
           "then opens the library here.")


SCREEN_OPTIONS = ("--continue", "--batch", "--unmatched", "--all", "--again", "--no-tree")


def is_screen_request(argv: list[str]) -> bool:
    """``bdnex --continue``, ``bdnex series:nains``, ``bdnex --unmatched``: no command, but what only the screen understands."""
    if not argv:
        return False
    first = argv[0]
    return first.split("=")[0] in SCREEN_OPTIONS or (not first.startswith("-") and ":" in first)


def library_is_empty(settings) -> bool:
    """True when there is no library yet or it knows no file."""
    if not settings.library_path.exists():
        return True
    from bdnex.library import Library

    with Library.for_settings(settings) as library:  # for writing: an older library is upgraded here (read-only refuses a newer schema), as the screen would
        return library.stats()["files"] == 0


def welcome_app():
    """The welcome screen (a Textual app that exits with the folder to import, or ``None``); ``None`` when Textual is not installed."""
    try:
        from textual.app import App, ComposeResult
        from textual.binding import Binding
        from textual.containers import Horizontal, Vertical
        from textual.widgets import Button, Input, Label
    except ImportError:
        return None

    class Welcome(App):
        TITLE = "bdnex"
        BINDINGS = [Binding("escape", "quit", "Quit")]
        CSS = """
        Welcome { align: center middle; }
        #welcome { width: 70; height: auto; max-height: 90%; border: round $accent; padding: 1 2; background: $surface; }
        #welcome Label { width: 100%; }
        #welcomefolder { margin: 1 0 0 0; }
        #welcomeproblem { color: $error; height: auto; }
        #welcomebuttons { height: 3; align-horizontal: right; margin-top: 1; }
        #welcomebuttons Button { margin-left: 2; }
        """

        def compose(self) -> ComposeResult:
            with Vertical(id="welcome"):
                yield Label("[b]Welcome to bdnex[/b]")
                yield Label(WELCOME)
                yield Input(placeholder="~/Comics", id="welcomefolder")
                yield Label("", id="welcomeproblem")
                with Horizontal(id="welcomebuttons"):
                    yield Button("Import this folder", id="go", variant="success")
                    yield Button("Quit", id="quit")

        def on_mount(self) -> None:
            self.query_one(Input).focus()

        def go(self) -> None:
            folder = os.path.expanduser(self.query_one(Input).value.strip())
            if not folder or not os.path.isdir(folder):
                self.query_one("#welcomeproblem", Label).update(f"{folder or 'Give a folder'}: not a folder." if folder else "Give the folder of your comics.")
                return
            self.exit(os.path.abspath(folder))

        def on_input_submitted(self, event: Input.Submitted) -> None:
            self.go()

        def on_button_pressed(self, event: Button.Pressed) -> None:
            self.go() if event.button.id == "go" else self.exit(None)

    return Welcome()


def ask_folder() -> Optional[str]:
    """The folder to import (``None``: the person quit). Without Textual the text is printed instead."""
    app = welcome_app()
    if app is None:
        print(WELCOME.split("\n\nGive")[0] + "\n\nRun `bdnex import <folder>` first.", file=sys.stderr)
        return None
    return app.run()


def run(argv: Optional[list[str]] = None) -> int:
    settings = context.settings(library=False)
    if settings is None:
        return 1
    if library_is_empty(settings):
        folder = ask_folder()
        if not folder:
            return 0
        from bdnex.ui import import_cmd

        code = import_cmd.run([folder])
        if code or library_is_empty(settings):
            return code  # the import said why
    from bdnex.ui import review_cmd

    argv = list(argv or [])
    if not any(word == "--batch" or word.startswith("--batch=") for word in argv):
        argv = ["--batch", "50", *argv]
    return review_cmd.run(argv)  # the screen (`bdnex review` alone asks one file at a time)
