"""The command line and the web page sit on top of the core: nothing below them imports them.

The core (library, importer, organizer and the modules beside them) is what both use. When it needs something that lives in
`bdnex/ui` or `bdnex/api`, that something belongs further down.
"""

import ast
from pathlib import Path

import bdnex

PACKAGE = Path(bdnex.__file__).parent


def test_the_core_does_not_import_the_interfaces():
    found = []
    for path in PACKAGE.rglob("*.py"):
        if path.relative_to(PACKAGE).parts[0] in ("ui", "api"):
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or "", *(f"{node.module}.{alias.name}" for alias in node.names)]
            else:
                continue
            if any(name.split(".")[:2] in (["bdnex", "ui"], ["bdnex", "api"]) for name in names):
                found.append(f"{path.relative_to(PACKAGE).as_posix()}:{node.lineno}")
    assert not found, f"the core imports an interface module: {found}"
