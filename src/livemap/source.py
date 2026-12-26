"""Finds the project's code and lists the functions in it."""

from __future__ import annotations

import ast
import hashlib
import re
import sys
import tokenize
import warnings
from pathlib import Path

from livemap.model import Function

# Folders at the top of a repo that hold Python but aren't the product.
_NOT_SOURCE = {
    "asv_bench", "benchmark", "benchmarks", "build", "ci", "dist", "doc", "docs", "env",
    "example", "examples", "node_modules", "script", "scripts", "test", "testing", "tests",
    "tools", "venv",
}  # fmt: skip
_NOT_MODULES = {"conftest.py", "dodo.py", "fabfile.py", "noxfile.py", "setup.py", "tasks.py"}

# Tests that live inside the package are still tests.
TESTS = r"(^|/)(tests/|test_[^/]*\.py$|[^/]*_tests?\.py$|conftest\.py$)"

BODY = 12

_FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef
HASHED_BY = "{}.{}".format(*sys.version_info[:2])


def find_sources(root: Path) -> list[Path]:
    """The packages and modules to map when the user didn't say."""
    src = root / "src"
    if src.is_dir():
        inside = [p for p in sorted(src.iterdir()) if _is_package(p) or _is_module(p)]
        if inside:
            return inside
    found = [
        p
        for p in sorted(root.iterdir())
        if (_is_package(p) and p.name.lower() not in _NOT_SOURCE) or _is_module(p)
    ]
    packages = [p for p in found if p.is_dir()]
    # Loose scripts next to a package are rarely the point.
    return packages or found


def _is_package(path: Path) -> bool:
    if not path.is_dir() or path.name.startswith((".", "_")) or not path.name.isidentifier():
        return False
    if (path / "__init__.py").exists():
        return True
    # A namespace package: no __init__.py of its own, but one just below.
    return path.parent.name == "src" and any(path.glob("*/__init__.py"))


def _is_module(path: Path) -> bool:
    return (
        path.suffix == ".py"
        and path.name not in _NOT_MODULES
        and not path.name.startswith(("test_", "."))
        and not path.name.endswith("_test.py")
    )


def python_files(sources: list[Path]) -> list[Path]:
    files: list[Path] = []
    for source in sources:
        if source.is_file():
            files.append(source)
            continue
        for file in sorted(source.rglob("*.py")):
            inside = file.relative_to(source).as_posix()
            if "__pycache__" not in file.parts and not re.search(TESTS, inside):
                files.append(file)
    return files


def read(path: Path) -> str | None:
    """The file's text, or None if it can't be decoded."""
    try:
        with tokenize.open(path) as file:
            return file.read()
    except (OSError, SyntaxError, UnicodeDecodeError):
        return None


def functions_in(text: str, file: int, name: str = "") -> list[Function] | None:
    """Every function in one file, or None if it doesn't parse.

    The first entry stands for the file's top-level code. `line` is where the code object
    says a function starts, which is the first decorator.
    """
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # invalid escapes in other people's code
            tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return None
    found = [Function(file, name, 1, 1, kind="module")]
    _walk(tree, "", False, file, found)
    found[0].hash = _hash(tree)
    return found


class _WithoutFunctions(ast.NodeTransformer):
    """Leaves what a module or function does itself, apart from the functions inside it."""

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        return None

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        return None


def _hash(node: ast.Module | _FunctionNode) -> str:
    """Call this on the functions inside `node` first: it removes them.

    What decorates a function comes at the end, after BODY characters for the rest.
    """
    around = ""
    if not isinstance(node, ast.Module) and node.decorator_list:
        around = "-" + _digest("".join(map(ast.dump, node.decorator_list)))[:6]
        node.decorator_list = []
    if ast.get_docstring(node, clean=False) is not None:
        node.body = node.body[1:]
    _WithoutFunctions().generic_visit(node)
    return _digest(ast.dump(node)) + around


def _digest(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:BODY]


def _walk(node: ast.AST, prefix: str, in_class: bool, file: int, found: list[Function]) -> int:
    """Adds the functions below `node`; returns how many lines they cover."""
    covered = 0
    for child in ast.iter_child_nodes(node):
        if isinstance(child, _FunctionNode):
            if _is_overload(child):
                continue
            first = min([child.lineno, *(d.lineno for d in child.decorator_list)])
            end = child.end_lineno or child.lineno
            name = prefix + child.name
            function = Function(
                file=file,
                name=name,
                line=first,
                end=end,
                kind=_kind(child, in_class),
                doc=(ast.get_docstring(child) or "").strip().split("\n\n")[0][:300],
                lazy=_is_generator(child),
                cached=any(re.search("cache|memo", _last_name(d)) for d in child.decorator_list),
                defaults=_defaults(child),
            )
            found.append(function)
            inner = _walk(child, f"{name}.<locals>.", False, file, found)
            function.own = max(1, end - first + 1 - inner)
            function.hash = _hash(child)
            covered += end - first + 1
        elif isinstance(child, ast.ClassDef):
            covered += _walk(child, f"{prefix}{child.name}.", True, file, found)
        else:
            covered += _walk(child, prefix, in_class, file, found)
    return covered


def _defaults(node: _FunctionNode) -> dict[str, str]:
    """The parameters with a plain default, and how the recorder would show that value."""
    given = node.args
    positional = [*given.posonlyargs, *given.args]
    pairs = [
        *zip(reversed(positional), reversed(given.defaults), strict=False),
        *zip(given.kwonlyargs, given.kw_defaults, strict=True),
    ]
    found = {}
    for parameter, default in pairs:
        try:
            found[parameter.arg] = repr(ast.literal_eval(default)) if default else ""
        except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
            continue
    return {name: text for name, text in found.items() if 0 < len(text) < 60}


def _kind(node: _FunctionNode, in_class: bool) -> str:
    if not in_class:
        return "function"
    for decorator in node.decorator_list:
        name = _last_name(decorator)
        if name.endswith("property") or name in ("setter", "getter", "deleter"):
            return "property"
    return "method"


def _last_name(node: ast.expr) -> str:
    if isinstance(node, ast.Call):
        node = node.func
    if isinstance(node, ast.Attribute):
        return node.attr
    return node.id if isinstance(node, ast.Name) else ""


def _is_overload(node: _FunctionNode) -> bool:
    """@overload stubs are for type checkers. They can never run."""
    return any(_last_name(d) == "overload" for d in node.decorator_list)


def _is_generator(node: _FunctionNode) -> bool:
    pending: list[ast.AST] = list(node.body)
    while pending:
        item = pending.pop()
        if isinstance(item, ast.Yield | ast.YieldFrom):
            return True
        if not isinstance(item, _FunctionNode | ast.Lambda | ast.ClassDef):
            pending += ast.iter_child_nodes(item)
    return False
