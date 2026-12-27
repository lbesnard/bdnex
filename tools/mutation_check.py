"""Do the tests notice a bug? Put one small deliberate bug at a time into a module (a "mutant") and run its tests.

A mutant that makes a test fail is *killed*; one that leaves every test passing *survived*: nothing checks that behaviour, or not closely enough.
Coverage only says a line ran; this says whether a test would catch it going wrong. Mutations: a comparison flipped, ``and`` <-> ``or``, ``not``
dropped, a number changed, an ``if`` negated, a returned value replaced by ``None``, a call statement removed (logging and messages are left alone).

The code is never touched: everything happens in a temporary copy of ``bdnex/``, ``test/`` and ``pyproject.toml``.

    uv run python tools/mutation_check.py bdnex/library/bulk.py test/library/test_bulk.py [more test files] [--n 60] [--seed 1] [--timeout 240]

Reading the result: many survivors are harmless (a log text, a constant a test overrides, a cache size). Read the others: each is a line
of behaviour no test pins down. Write the test, then check it fails when the bug is put back. A run takes the module's tests once per
mutant, so give it the tests of that module, not the whole suite (and no ``-n``: parallel workers outlive a failing test and hang the run).
"""
import argparse
import ast
import copy
import os
import random
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
COMPARE = {ast.Eq: ast.NotEq, ast.NotEq: ast.Eq, ast.Lt: ast.GtE, ast.LtE: ast.Gt, ast.Gt: ast.LtE, ast.GtE: ast.Lt,
           ast.Is: ast.IsNot, ast.IsNot: ast.Is, ast.In: ast.NotIn, ast.NotIn: ast.In}
QUIET = {"debug", "info", "warning", "exception", "print", "detail", "progress", "_stage", "notify", "say"}


class Sites(ast.NodeVisitor):
    """Where a mutation can go: inside function bodies (annotations and docstrings are left alone)."""

    def __init__(self):
        self.found = []

    def visit_FunctionDef(self, node):
        for statement in node.body:
            self.visit(statement)

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Expr(self, node):
        if isinstance(node.value, ast.Constant):
            return  # a docstring
        if isinstance(node.value, ast.Call):
            func = node.value.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            owner = func.value.id if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) else ""
            if owner in ("logger", "logging", "log") or name in QUIET:
                return
            self.found.append(("call statement removed", node))
        self.generic_visit(node)

    def visit_Compare(self, node):
        self.found.append(("comparison flipped", node))
        self.generic_visit(node)

    def visit_BoolOp(self, node):
        self.found.append(("and <-> or", node))
        self.generic_visit(node)

    def visit_UnaryOp(self, node):
        if isinstance(node.op, ast.Not):
            self.found.append(("not dropped", node))
        self.generic_visit(node)

    def visit_BinOp(self, node):
        if isinstance(node.op, (ast.Add, ast.Sub)):
            self.found.append(("+ <-> -", node))
        self.generic_visit(node)

    def visit_Constant(self, node):
        if isinstance(node.value, (bool, int)):
            self.found.append(("constant changed", node))

    def visit_If(self, node):
        self.found.append(("if negated", node))
        self.generic_visit(node)

    def visit_Return(self, node):
        if node.value is not None and not isinstance(node.value, ast.Constant):
            self.found.append(("return None", node))
        self.generic_visit(node)


def mutated_source(tree, kind, target):
    tree = copy.deepcopy(tree)
    for node in ast.walk(tree):
        if (getattr(node, "lineno", None), getattr(node, "col_offset", None), type(node)) != (target.lineno, target.col_offset, type(target)):
            continue
        if kind == "comparison flipped":
            node.ops = [COMPARE.get(type(op), type(op))() for op in node.ops]
        elif kind == "and <-> or":
            node.op = ast.Or() if isinstance(node.op, ast.And) else ast.And()
        elif kind == "+ <-> -":
            node.op = ast.Sub() if isinstance(node.op, ast.Add) else ast.Add()
        elif kind == "constant changed":
            node.value = (not node.value) if isinstance(node.value, bool) else node.value + 1
        elif kind == "if negated":
            node.test = ast.UnaryOp(op=ast.Not(), operand=node.test)
        elif kind == "return None":
            node.value = ast.Constant(value=None)
        elif kind == "not dropped":
            node.__class__, node.__dict__ = type(node.operand), node.operand.__dict__
        elif kind == "call statement removed":
            node.value = ast.Constant(value=None)
        return ast.unparse(ast.fix_missing_locations(tree))
    return None


def run_tests(command, cwd, env, timeout):
    """The tests in their own process group with their output in a file: forked workers that outlive a failing test must not hold the run up."""
    with tempfile.TemporaryFile() as output:
        process = subprocess.Popen(command, cwd=cwd, env=env, stdout=output, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                   start_new_session=True)
        try:
            code = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            code = 1  # a mutant that hangs the tests is noticed too
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        output.seek(0)
        return code, output.read().decode(errors="replace")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("module", help="the module to mutate, e.g. bdnex/library/bulk.py")
    parser.add_argument("tests", nargs="+", help="the test files (or folders) that should notice")
    parser.add_argument("--n", type=int, default=40, help="how many mutations to try (a random choice; default 40)")
    parser.add_argument("--seed", type=int, default=1, help="the same seed picks the same mutations")
    parser.add_argument("--timeout", type=int, default=240, help="seconds a mutant may take before it counts as noticed")
    args = parser.parse_args(argv)

    source = (REPO / args.module).read_text()
    tree = ast.parse(source)
    lines = source.splitlines()
    sites = Sites()
    sites.visit(tree)
    chosen = random.Random(args.seed).sample(sites.found, min(args.n, len(sites.found)))

    with tempfile.TemporaryDirectory(prefix="bdnex-mutation-") as scratch:
        for name in ("bdnex", "test", "tools", "pyproject.toml"):
            (shutil.copytree if (REPO / name).is_dir() else shutil.copy)(REPO / name, Path(scratch) / name)
        target = Path(scratch) / args.module
        env = dict(os.environ, PYTHONPATH=scratch)
        command = [sys.executable, "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider", *args.tests]
        start = time.time()
        code, text = run_tests(command, scratch, env, 900)
        print(f"{args.module}: {len(sites.found)} possible mutations, trying {len(chosen)}; the tests alone "
              f"{'pass' if code == 0 else 'FAIL'} in {time.time() - start:.0f} s", flush=True)
        if code != 0:
            print(text[-800:])
            return 1  # every mutant would look killed
        killed, survived, unusable = 0, [], 0
        for kind, node in chosen:
            mutant = mutated_source(tree, kind, node)
            if mutant is None:
                continue
            target.write_text(mutant)
            code, _ = run_tests(command, scratch, env, args.timeout)
            if code == 0:
                survived.append((node.lineno, kind, lines[node.lineno - 1].strip()[:150]))
            elif code == 1:
                killed += 1
            else:
                unusable += 1  # a collection error: the mutant is not a program
        tried = killed + len(survived)
        print(f"\n{args.module}: {killed} of {tried} mutants noticed ({100 * killed / max(1, tried):.0f}%), {len(survived)} survived, "
              f"{unusable} unusable; {time.time() - start:.0f} s")
        for line, kind, text in sorted(survived):
            print(f"  SURVIVED line {line:4d}  [{kind}]  {text}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
