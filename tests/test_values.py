"""What went into calls and what came out, and that looking at it changes nothing."""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from livemap.answers import example
from livemap.model import Map
from tests.conftest import record

sys.path.insert(0, str(Path(__file__).parents[1] / "src/livemap/_inject"))
from livemap_values import describe

Make = Callable[..., Path]
PYTEST = (sys.executable, "-m", "pytest", "-q")


class Rude:
    """Everything that could run the project's code while being looked at."""

    def __init__(self) -> None:
        self.size = 3
        self.password = "hunter2"

    def __repr__(self) -> str:
        raise AssertionError("ran __repr__")

    __str__ = __len__ = __iter__ = __bool__ = __eq__ = __hash__ = __repr__  # type: ignore

    def __getattr__(self, name: str) -> None:
        raise AssertionError(f"ran __getattr__({name!r})")

    @property
    def broken(self) -> None:
        raise AssertionError("ran a property")


class RudeList(list):  # type: ignore[type-arg]
    __len__ = __iter__ = __getitem__ = __repr__ = Rude.__repr__  # type: ignore


def test_looking_at_a_value_never_runs_its_code() -> None:
    shown = describe(Rude())
    assert "Rude" in shown and "size=3" in shown
    assert "hunter2" not in shown
    assert "RudeList" in describe(RudeList([1, 2]))
    assert "Rude" in describe([Rude(), {"a": Rude()}, (Rude(),)])


def test_values_are_short_and_secrets_are_left_out() -> None:
    assert describe("text") == "'text'"
    assert describe(None) == "None"
    assert describe([1, 2, 3, 4, 5]) == "[1, 2, 3, … 5 in total]"
    assert len(describe("x" * 100_000)) < 130
    assert len(describe({i: list(range(100)) for i in range(1000)})) < 130
    loop: list[object] = []
    loop.append(loop)
    assert len(describe(loop)) < 130
    for name in ("password", "api_key", "SECRET_TOKEN"):
        assert "hunter2" not in describe("hunter2", name)
    assert "hunter2" not in describe({"password": "hunter2"})


FILES = {
    "pkg/__init__.py": """
        def scale(x, by=2, *rest, unit="cm", **more):
            return x * by
        def fail(x):
            raise KeyError(x)
        def count():
            yield 1
            yield 2
        def login(user, password):
            return True
        class Box:
            def __init__(self, size):
                self.size = size
            def grow(self):
                self.size += 1
                return self
    """,
    "tests/test_it.py": """
        import pytest, pkg
        def test_scale():
            for i in range(50):
                assert pkg.scale(i) == i * 2
            pkg.scale(1, 3, 4, unit="m", extra=5)
        def test_rest():
            with pytest.raises(KeyError):
                pkg.fail("k")
            assert list(pkg.count()) == [1, 2]
            assert pkg.login("ann", "hunter2")
            assert pkg.Box(1).grow().size == 2
    """,
}


def said(m: Map, test: str) -> list[str]:
    (found,) = (t for t in m.tests if t.id.endswith(test))
    return [example(m, m.examples[x]) for x in m.own(found)]


def test_what_went_in_and_came_out(make: Make) -> None:
    root = make(FILES)
    _, m = record(*PYTEST)
    assert m is not None
    scale = said(m, "test_scale")
    assert scale[:3] == [
        "scale(x=0) returned 0",
        "scale(x=1) returned 2",
        "scale(x=2) returned 4",
    ]
    assert len(scale) == 30  # enough of them
    assert said(m, "test_rest") == [
        "fail(x='k') raised KeyError('k')",
        "count() yielded 1",
        "login(user='ann', password=(hidden)) returned True",
        "Box(size=1)",
        "Box.grow() returned Box(size=2)",
    ]
    for path in (root / "livemap-out").iterdir():
        # The page shows the test's own code, where the value is in plain sight.
        if path.suffix == ".json":
            assert "hunter2" not in path.read_text(encoding="utf-8")


def test_arguments_with_names_that_vary(make: Make) -> None:
    make({**FILES, "tests/test_it.py": """
        import pkg
        def test_it():
            pkg.scale(1, 3, 4, unit="m", extra=5)
    """})  # fmt: skip
    _, m = record(*PYTEST)
    assert m is not None
    given = "x=1, by=3, *rest=(4,), unit='m', **more={'extra': 5}"
    assert said(m, "test_it") == [f"scale({given}) returned 3"]


def test_values_can_be_left_out(make: Make) -> None:
    root = make(FILES)
    _, m = record(*PYTEST, options=("--no-values",))
    assert m is not None and m.examples == []
    assert "hidden" not in (root / "livemap-out/livemap.json").read_text(encoding="utf-8")


@pytest.mark.parametrize("values", [True, False])
def test_arguments_are_let_go(make: Make, values: bool) -> None:
    """Recording must not keep a project's objects alive."""
    make(
        {
            "pkg/__init__.py": "def use(x):\n    return None\n",
            "tests/test_it.py": """
                import gc, weakref, pkg
                class Thing: pass
                def test_it():
                    thing = Thing()
                    gone = weakref.ref(thing)
                    pkg.use(thing)
                    del thing
                    assert gone() is None
            """,
        }
    )
    code, _ = record(*PYTEST, options=() if values else ("--no-values",))
    assert code == 0
