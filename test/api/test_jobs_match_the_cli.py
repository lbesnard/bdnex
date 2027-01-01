"""Every task the web page can start must call its command with options the command has.

The tasks are a fixed list (`jobs.SPECS`) that gives each command its options by name (`ui/invoke.py`; a name the command does
not have is an error there), and shows the command line it stands for. Here each task is built with every option turned on, and
the shown line, read by the command's real parser, has to give exactly the options the task passed.
"""

import importlib
import io

import pytest

from bdnex.api import jobs
from bdnex.config import build_settings

COMMAND_OF = {"bootstrap": "init", "check-fix": "check", "record": "import", "watch": "import", "park": "import", "clear-sources": "import", "trash-empty": "trash", "trash-restore": "trash",
              "rematch": "import", "apply-album": "import", "komga-show": "komga", "duplicates-covers": "duplicates", "duplicates-ai": "duplicates", "komga-push": "komga", "wish-fetch": "wish", "wish-covers": "wish", "author-read": "author", "editions": "check", "editions-recheck": "check", "restore": "backup", "match-again": "import", "matches": "check", "quality": "check", "review-ai": "review"}

EVERYTHING = {
    "preview": True, "interactive": False, "query": ["series:nains"], "steps": ["match", "fetch"], "auto": "strong",
    "unattended": True, "sources": True, "skipped": True, "files": "database_only", "force": True,
    "formats": ["pdf", "cbr"], "erase_originals": True, "copy": True, "as_is": True, "older_than": 30, "id": 3, "place": True, "batch": "last",
    "old": "/old", "new": "/new", "all": True, "check_formats": ["cbz", "cbr"], "not_read_for": "2d", "album": "245127", "only": "books", "fields": ["title", "summary"], "with_review": True,
    "backup": "bdnex-20261207-013005.sqlite.gz", "settled": 30, "person": 12, "refresh": True, "series": 9206, "again": True, "dry_run": True, "apply": True, "kinds": ["none", "red"],
}


@pytest.fixture
def settings(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "collection").mkdir()
    return build_settings({"config_version": 2, "collection_path": str(tmp_path / "collection"),
                           "import": {"sources": [{"path": str(tmp_path / "src"), "mode": "copy", "name": "src"}]}})[0]


MODULE_OF = {"write": "write_cmd", "move": "write_cmd", "convert": "write_cmd", "repair": "write_cmd",
             "reparse": "import_reparse", "series-summaries": "import_reparse", "relink": "relocate_find"}  # (the tasks that are one option of a command)


def module_of(name):
    command = COMMAND_OF.get(name, name)
    return importlib.import_module(f"bdnex.ui.{MODULE_OF.get(command, f'{command}_cmd')}")


@pytest.mark.parametrize("name", sorted(jobs.SPECS))
@pytest.mark.parametrize("variant", ["preview", "real", "ask"])
def test_the_shown_line_of_a_task_is_what_it_passes_to_its_command(name, variant, settings, monkeypatch, tmp_path):
    options = dict(EVERYTHING)
    options["paths"] = [str(tmp_path / "collection")]
    if variant == "real":
        options["preview"] = False
    if variant == "ask":
        options.update(preview=False, interactive=True, unattended=False)
    if name == "import" and variant != "preview":
        options["files"] = "no_move"
    module, passed = module_of(name), []
    monkeypatch.setattr(module, "execute", lambda *args, **given: passed.append(args[-1]) or 0)
    try:
        run, words = jobs.SPECS[name].build(options, settings)
    except jobs.JobError:
        pytest.skip("this combination is refused by the task itself")
    parser = module.build_parser(COMMAND_OF.get(name, name)) if MODULE_OF.get(name) == "write_cmd" else module.build_parser()
    read = parser.parse_intermixed_args(words)  # (an unknown flag or a bad value ends the test here)
    if name != "match-again":  # it looks up its files in the library first
        run(io.StringIO())
        assert vars(passed[-1]) == vars(read), f"{name}: {words}"
