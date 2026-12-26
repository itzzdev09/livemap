"""Finding the code and the functions in it."""

from __future__ import annotations

import textwrap
from collections.abc import Callable
from pathlib import Path

from livemap.source import find_sources, functions_in


def scan(text: str):
    found = functions_in(textwrap.dedent(text).lstrip("\n"), 0)
    assert found is not None
    return {f.name: f for f in found[1:]}  # the first is the file's top-level code


def test_names_lines_and_kinds() -> None:
    found = scan(
        '''
        @decorated
        def a():
            """First line.

            More."""
            def b():
                yield 1
            return b
        class C:
            @property
            def p(self): ...
            def m(self): ...
        '''
    )
    assert list(found) == ["a", "a.<locals>.b", "C.p", "C.m"]
    a, b = found["a"], found["a.<locals>.b"]
    assert (a.line, a.end, a.own, a.doc, a.lazy) == (1, 8, 6, "First line.", False)
    assert (b.line, b.own, b.lazy) == (6, 2, True)
    assert [found[n].kind for n in ("a", "C.p", "C.m")] == ["function", "property", "method"]


def test_overloads_are_left_out() -> None:
    found = functions_in(
        "from typing import overload\n@overload\ndef f(x: int): ...\ndef f(x): ...\n", 0
    )
    assert found is not None
    assert [f.line for f in found[1:]] == [4]


def test_unreadable_code() -> None:
    assert functions_in("def broken(:", 0) is None


def test_finding_the_package(make: Callable[..., Path]) -> None:
    def names(files: dict[str, str], name: str) -> list[str]:
        root = make(files, name)
        return [p.relative_to(root).as_posix() for p in find_sources(root)]

    flat = {"pkg/__init__.py": "", "tests/__init__.py": "", "docs/conf.py": "", "setup.py": ""}
    assert names(flat, "flat") == ["pkg"]
    assert names({"src/pkg/__init__.py": "", "tools/__init__.py": ""}, "src") == ["src/pkg"]
    assert names({"src/name/space/__init__.py": ""}, "namespace") == ["src/name"]
    assert names({"one.py": "", "test_one.py": "", "conftest.py": ""}, "module") == ["one.py"]
    assert names({"README.md": ""}, "empty") == []
