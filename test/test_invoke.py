"""`ui/invoke.py`: a command's options given by name, and the command line they are shown as."""

import argparse

import pytest

from bdnex.ui import import_cmd, komga_cmd, update_cmd, write_cmd
from bdnex.ui.invoke import command_line, invocation, options_of


def test_nothing_given_is_what_the_parser_reads_from_nothing():
    parser = update_cmd.build_parser()
    args = options_of(parser, {})
    assert vars(args) == vars(parser.parse_args([])) and command_line(parser, args) == []


def test_an_option_the_command_does_not_have_is_an_error_not_a_silent_nothing():
    with pytest.raises(TypeError, match="no option `pretent`"):
        options_of(write_cmd.build_parser("write"), {"pretent": True})
    with pytest.raises(TypeError):  # (`--from` is `convert`'s own)
        options_of(write_cmd.build_parser("write"), {"formats": ["pdf"]})


def test_a_value_is_checked_as_the_command_line_would():
    with pytest.raises(ValueError, match="one of pdf, cbr"):
        options_of(write_cmd.build_parser("convert"), {"formats": ["pdf", "zip"]})
    with pytest.raises(argparse.ArgumentTypeError):
        options_of(update_cmd.build_parser(), {"not_read_for": "a week"})


def test_a_query_word_that_looks_like_a_flag_stays_a_word():
    parser = update_cmd.build_parser()
    assert options_of(parser, {"query": ["--all"]}).all is False


def test_the_shown_line_reads_back_as_the_same_options():
    for parser, values, words in (
        (update_cmd.build_parser(), {"pretend": True, "not_read_for": "2d", "query": ["a", "b"]}, ["-n", "--not-read-for", "2d", "a", "b"]),
        (import_cmd.build_parser(), {"auto": "strong", "settled": 60.0, "verbose": 2, "paths": ["/x"]}, ["--auto=strong", "--settled", "60", "-v", "-v", "/x"]),
        (komga_cmd.build_parser(), {"action": "show", "only": "books", "query": ["series:nains"]}, ["show", "--only", "books", "series:nains"]),
    ):
        args = options_of(parser, values)
        shown = command_line(parser, args)
        assert sorted(shown) == sorted(words) and vars(parser.parse_intermixed_args(shown)) == vars(args), shown


def test_a_call_runs_the_command_with_those_options(monkeypatch):
    seen = []
    monkeypatch.setattr(write_cmd, "execute", lambda command, args, out=None: seen.append((command, args.pretend, args.query, out)) or 3)
    run, words = invocation(write_cmd, {"pretend": True, "query": ["id:1"]}, "move")
    assert words == ["-n", "id:1"] and run("the log") == 3 and seen == [("move", True, ["id:1"], "the log")]
