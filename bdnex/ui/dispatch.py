"""Starting a command of the table (:mod:`bdnex.commands`)."""

from __future__ import annotations

import importlib

from bdnex.commands import Command


def runner(command: Command):
    """``run(argv) -> int`` of a command (its module is imported only when it is used: starting stays quick).

    ``--help`` is followed by the command's examples (``ui/examples.py``), so no command is without one."""
    module = importlib.import_module(f"bdnex.ui.{command.module}")
    run = module.run
    call = (lambda argv: run(command.name, argv)) if command.by_name else run

    def with_examples(argv):
        try:
            return call(argv)
        except SystemExit as stop:
            if stop.code in (0, None) and any(arg in ("-h", "--help") for arg in argv):
                from bdnex.ui.examples import text

                print(text(command.name))
            raise

    return with_examples
