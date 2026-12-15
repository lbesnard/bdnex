#!/usr/bin/env python3
"""bdnex command line entry point."""

import sys

from bdnex.commands import COMMANDS, alias_lines, expand_alias, usage
from bdnex.ui.dispatch import runner

USAGE = usage()


def check_config():
    """Create/validate the config; tell the user on first run or when it is stale.

    Returns True when bdnex may continue.
    """
    from bdnex.config import FIRST_RUN_MESSAGE, ConfigError, load_config

    try:
        loaded = load_config()
    except ConfigError as err:
        print(err, file=sys.stderr)
        print("Fix it with `bdnex config --edit`.", file=sys.stderr)
        return False
    if loaded.first_run:
        print(FIRST_RUN_MESSAGE.format(path=loaded.path), file=sys.stderr)
    for warning in loaded.warnings:
        print(f"warning: {warning}", file=sys.stderr)
    if loaded.new_options and not loaded.first_run:
        shown = ", ".join(loaded.new_options[:4]) + ("..." if len(loaded.new_options) > 4 else "")
        print(f"note: {len(loaded.new_options)} option(s) are not in your config file yet ({shown}): "
              "`bdnex config --update` adds them, commented out.", file=sys.stderr)
    return True


def main(argv=None):
    """Run a command; problems with the library folder are explained, not dumped as a traceback."""
    from bdnex.library import LibraryRootError
    from bdnex.library.database import BackupError

    try:
        _main(sys.argv[1:] if argv is None else list(argv))
    except (LibraryRootError, BackupError) as err:
        print(err, file=sys.stderr)
        sys.exit(1)


def _aliases() -> list[str]:
    """The user's ``aliases`` (empty when there is no valid configuration yet: ``check_config`` then says why)."""
    try:
        from bdnex.config import load_config

        return list(load_config().settings.aliases)
    except Exception:
        return []


def _main(argv):
    if argv and argv[0] not in COMMANDS and not argv[0].startswith("-"):
        argv = expand_alias(argv, _aliases())
    command = COMMANDS.get(argv[0]) if argv else None
    if command is not None:
        if command.needs_config and not check_config():
            sys.exit(1)
        sys.exit(runner(command)(argv[1:]))
    if not argv or argv[0] in ("-h", "--help"):
        print(USAGE)
        extra = alias_lines(_aliases())
        if extra:
            print("\n".join(extra))
        sys.exit(0)
    print(f"bdnex: there is no command `{argv[0]}`. `bdnex --help` lists them.", file=sys.stderr)
    sys.exit(2)
