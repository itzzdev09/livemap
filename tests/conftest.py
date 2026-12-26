from __future__ import annotations

import subprocess
import sys
import textwrap
from collections.abc import Callable
from pathlib import Path

import pytest

from livemap.cli import main
from livemap.model import Map

PROJECT = {
    "shop/__init__.py": "",
    "shop/cart.py": '''
        import functools
        import re
        from shop import money

        def logged(f):
            @functools.wraps(f)
            def wrapper(*args):
                return f(*args)
            return wrapper

        class Base:
            def total(self):
                return self.amount()
            def amount(self):
                raise NotImplementedError

        class Cart(Base):
            def __init__(self, items):
                self.items = items
            @property
            def size(self):
                return len(self.items)
            def amount(self):
                """Adds up the items."""
                return sum(money.parse(i) for i in self.items)
            @logged
            def checkout(self):
                if not self.size:
                    raise ValueError("empty cart")
                return self.total()

        def shout(text):
            return re.sub("[a-z]", upper, text)

        def upper(match):
            return match[0].upper()

        def by_price(items):
            return sorted(items, key=lambda i: money.parse(i))

        def countdown(n):
            return n and countdown(n - 1)

        def ticks():
            yield clock()

        def clock():
            return 1

        async def fetch():
            return await answer()

        async def answer():
            return 42

        def never():
            def inner():
                pass
            return inner
    ''',
    "shop/money.py": """
        def parse(text):
            return int(text)
    """,
    "tests/test_shop.py": """
        import asyncio, threading
        from shop import cart

        def test_checkout():
            assert cart.Cart(["1", "2"]).checkout() == 3
        def test_empty():
            assert cart.Cart([]).checkout() == 0
        def test_shout():
            assert cart.shout("ab") == "AB"
        def test_sort():
            assert cart.by_price(["2", "1"]) == ["1", "2"]
        def test_countdown():
            assert cart.countdown(3) == 0
        def test_ticks():
            assert list(cart.ticks()) == [1]
        def test_async():
            assert asyncio.run(cart.fetch()) == 42
        def test_thread():
            t = threading.Thread(target=cart.clock); t.start(); t.join()
        def test_nothing():
            pass
    """,
}


@pytest.fixture
def make(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Path]:
    """Writes a project and moves into it."""

    def write(files: dict[str, str], name: str = "project") -> Path:
        root = tmp_path / name
        for path, text in files.items():
            file = root / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(textwrap.dedent(text).lstrip("\n"), encoding="utf-8")
        monkeypatch.chdir(root)
        return root

    return write


@pytest.fixture(scope="session")
def shop_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The sample project, already recorded once."""
    root = tmp_path_factory.mktemp("sample") / "shop-project"
    for path, text in PROJECT.items():
        file = root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(textwrap.dedent(text).lstrip("\n"), encoding="utf-8")
    done = subprocess.run(
        [sys.executable, "-m", "livemap", "run", "--", sys.executable, "-m", "pytest", "-q"],
        cwd=root,
        capture_output=True,
        text=True,
    )
    assert (root / "livemap-out/livemap.json").exists(), done.stdout + done.stderr
    (root / "exit-code").write_text(str(done.returncode))
    return root


@pytest.fixture
def shop(shop_root: Path, monkeypatch: pytest.MonkeyPatch) -> Map:
    monkeypatch.chdir(shop_root)
    return Map.load(shop_root / "livemap-out/livemap.json")


def calls(m: Map) -> set[tuple[str, str]]:
    return {(m.label(e.caller), m.label(e.callee)) for e in m.edges}


def record(*command: str, options: tuple[str, ...] = ()) -> tuple[int, Map | None]:
    code = main(["run", *options, "--", *command])
    path = Path("livemap-out/livemap.json")
    return code, Map.load(path) if path.exists() else None
