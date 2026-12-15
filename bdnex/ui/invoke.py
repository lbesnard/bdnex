"""Call a command with its options given by name (the web page's tasks do): no command line is written to be read back.

The command's own parser says which options there are and what they default to; a name it does not have is an error. The words it
would have been on a command line are only made to be *shown* (the task list and the change history say what was run).
"""

from __future__ import annotations

import argparse
from typing import Any, Callable, Optional

SHORT = {"pretend", "verbose"}  # shown as `-n` and `-v`, the others by their long name


def options_of(parser: argparse.ArgumentParser, values: dict[str, Any]) -> argparse.Namespace:
    """What ``parser`` would have read: its defaults, with ``values`` (option name -> value) on top."""
    args = argparse.Namespace()
    actions: dict[str, argparse.Action] = {}
    for action in parser._actions:
        if isinstance(action, argparse._HelpAction) or hasattr(args, action.dest):
            continue  # (two flags of one option, as `--auto` / `--no-auto`: the first one says the default)
        actions[action.dest] = action
        setattr(args, action.dest, [] if action.nargs == "*" and action.default is None else action.default)
    for name, value in values.items():
        if name not in actions:
            raise TypeError(f"`{parser.prog}` has no option `{name}`")
        action = actions[name]
        if value is None:
            continue
        if isinstance(value, str) and action.type:
            value = action.type(value)
        if action.choices and any(one not in action.choices for one in (value if isinstance(value, list) else [value])):
            raise ValueError(f"`{name}` of `{parser.prog}` is one of {', '.join(map(str, action.choices))}")
        setattr(args, name, value)
    return args


def _word(value: Any) -> str:
    if hasattr(value, "text"):  # a value that remembers how it was written (`2d`)
        return value.text
    return f"{value:g}" if isinstance(value, float) else str(value)


def command_line(parser: argparse.ArgumentParser, args: argparse.Namespace) -> list[str]:
    """The options of ``args`` that are not the default, as they would be typed: an action word first, then ``-n``, the flags, the rest."""
    defaults = options_of(parser, {})
    first, flags, last = [], [], []
    for action in parser._actions:
        if isinstance(action, argparse._HelpAction):
            continue
        value = getattr(args, action.dest)
        if value == getattr(defaults, action.dest) or (value is None or value == []):
            continue
        if not action.option_strings:
            words = [_word(v) for v in value] if isinstance(value, list) else [_word(value)]
            (first if action.dest == "action" else last).extend(words)
            continue
        long = action.option_strings[0] if action.dest in SHORT else next(o for o in action.option_strings if o.startswith("--"))
        if isinstance(action, argparse.BooleanOptionalAction):
            flags.append(action.option_strings[0 if value else 1])
        elif isinstance(action, argparse._StoreConstAction):  # (store_true too)
            if value == action.const:
                flags.append(long)
        elif isinstance(action, argparse._CountAction):
            flags.extend([long] * value)
        elif isinstance(action, argparse._AppendAction):
            for item in value:
                flags.extend([long, _word(item)])
        elif action.nargs == "?" or action.dest == "auto":  # a bare `--auto` means `strong`: its value has to stick to it (see `import_cmd.run`)
            flags.append(f"{long}={_word(value)}")
        else:
            flags.extend([long, _word(value)])
    flags.sort(key=lambda flag: flag != "-n")  # (a preview says so first; `-n` takes no value, so nothing is parted from its own)
    return first + flags + last


def invocation(module, values: dict[str, Any], command: Optional[str] = None, **given) -> tuple[Callable, list[str]]:
    """``(run(out), words shown)`` for one call of a command module (``build_parser`` / ``execute``). ``command``: for the module
    that serves several (``write``, ``move``...); ``given``: what else its ``execute`` takes."""
    lead = [command] if command else []
    parser = module.build_parser(*lead)
    args = options_of(parser, values)
    return (lambda out: module.execute(*lead, args, out=out, **given)), command_line(parser, args)
