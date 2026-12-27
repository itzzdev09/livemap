"""Comparing two versions, and picking the tests that a change can matter to."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from livemap import changes, source
from livemap.cli import main
from livemap.model import Edge, Function, Map, Test
from tests.conftest import calls, record

Make = Callable[..., Path]
PYTEST = (sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider")

PRICES = """
    import functools

    RATE = 2

    def total(prices):
        return sum(price(p) for p in prices)

    def price(text):
        return int(text) * RATE

    @functools.lru_cache
    def symbol(currency):
        return {"eur": "E"}[currency]

    def label(text, currency="eur"):
        return symbol(currency) + str(price(text))

    def shout(text):
        return text.upper()
"""
FILES = {
    "shop/__init__.py": "",
    "shop/prices.py": PRICES,
    "shop/greet.py": "def hello(name):\n    return 'hello ' + name\n",
    "tests/test_prices.py": """
        import pytest
        from shop import prices

        @pytest.fixture
        def loud():
            return prices.shout("a")

        def test_total():
            assert prices.total(["1", "2"]) == 6
        def test_label():
            assert prices.label("1") == "E2"
        def test_label_again():
            assert prices.label("2") == "E4"
        def test_loud(loud):
            assert loud == "A"
        def test_none():
            assert prices.total([]) == 0
    """,
    "tests/test_greet.py": """
        from shop import greet
        def test_hello():
            assert greet.hello("you") == "hello you"
    """,
    ".gitignore": "livemap-out/\n__pycache__/\n",
}


def git(*args: str) -> None:
    who = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "core.autocrlf=false"]
    subprocess.run(["git", *who, *args], check=True, capture_output=True)


def swap(path: str, old: str, new: str) -> None:
    file = Path(path)
    text = file.read_text(encoding="utf-8")
    assert text.count(old) == 1
    file.write_text(text.replace(old, new), encoding="utf-8")


@pytest.fixture
def shop_with_history(make: Make) -> Path:
    root = make(FILES)
    git("init", "-q", "-b", "main")
    git("add", ".")
    git("commit", "-q", "-m", "first")
    return root


def affected(m: Map | None) -> list[str]:
    assert m is not None
    return [t.partition("::")[2] for t in changes.affected(m, Path.cwd()).tests]


def test_only_tests_that_ran_the_changed_code(make: Make) -> None:
    make(FILES)
    _, m = record(*PYTEST)
    assert affected(m) == []
    swap("shop/greet.py", "'hello '", "'Hello '")
    assert affected(m) == ["test_hello"]
    make({"shop/greet.py": FILES["shop/greet.py"]})
    # Comments, blank lines and docstrings don't count, even when every line moves.
    swap("shop/greet.py", "def hello(name):\n", '# hi\n\ndef hello(name):\n    """Greets."""\n')
    assert affected(m) == []
    # Called in a fixture, not in the test itself.
    swap("shop/prices.py", "text.upper()", "text.upper() + ''")
    assert affected(m) == ["test_loud"]


def test_a_cached_function_can_matter_to_tests_that_never_ran_it(make: Make) -> None:
    make(FILES)
    _, m = record(*PYTEST)
    assert m is not None
    (symbol,) = (i for i, f in enumerate(m.functions) if f.name == "symbol")
    assert m.functions[symbol].cached
    assert sum(symbol in m.reach(t) for t in m.tests) == 1
    swap("shop/prices.py", '"E"', '"X"')
    assert affected(m) == ["test_label", "test_label_again"]


def test_top_level_code_can_matter_to_the_files_that_use_it(make: Make) -> None:
    make({**FILES, "shop/greet.py": """
        from shop import prices
        def hello(name):
            return "hello " + name
    """})  # fmt: skip
    _, m = record(*PYTEST)
    swap("shop/prices.py", "RATE = 2", "RATE = 3")
    assert len(affected(m)) == 6


def test_changed_and_new_tests_run_again(make: Make) -> None:
    make(FILES)
    _, m = record(*PYTEST)
    assert m is not None
    swap("tests/test_greet.py", '== "hello you"', '!= ""')
    with Path("tests/test_greet.py").open("a") as file:
        file.write("def test_bye():\n    pass\n")
    found = changes.affected(m, Path.cwd())
    assert found.tests == ["tests/test_greet.py::test_hello"]
    assert found.new == ["tests/test_greet.py::test_bye"]
    swap("tests/test_prices.py", 'prices.shout("a")', 'prices.shout("A")')
    assert len(changes.affected(m, Path.cwd()).tests) == 6  # that fixture could be anyone's


def test_running_only_those_gives_the_whole_map(
    make: Make, capfd: pytest.CaptureFixture[str]
) -> None:
    make(FILES)
    record(*PYTEST)
    swap("shop/prices.py", "return int(text) * RATE", "return shout(text) and int(text) * RATE")
    swap("shop/greet.py", "return 'hello ' + name", "return 'hello' + name")
    capfd.readouterr()
    assert main(["affected", "--run"]) == 1  # greet is broken now
    out = capfd.readouterr().out
    assert "1 failed, 3 passed" in out and "2 deselected" in out
    pieced = Map.load(Path("livemap-out/livemap.json"))
    _, whole = record(*PYTEST)
    assert whole is not None
    assert calls(pieced) == calls(whole) and ("price", "shout") in calls(whole)
    assert {t.id: t.status for t in pieced.tests} == {t.id: t.status for t in whole.tests}
    for a, b in zip(pieced.tests, whole.tests, strict=True):
        assert pieced.reach(a) == whole.reach(b), a.id
        shown = [(x.given, x.result) for x in (pieced.examples[i] for i in pieced.own(a))]
        assert shown == [(x.given, x.result) for x in (whole.examples[i] for i in whole.own(b))]
    # What failed is tried again until it passes, though nothing else changed.
    capfd.readouterr()
    swap("shop/greet.py", "return 'hello' + name", "return 'hello ' + name")
    assert main(["affected", "--run"]) == 0
    assert "1 passed" in capfd.readouterr().out


def test_diff_shows_what_a_fix_did(
    shop_with_history: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    swap("shop/prices.py", "return int(text) * RATE", "return round(float(text)) * RATE")
    swap("tests/test_prices.py", "def test_none", """def test_cents():
    assert prices.price("1.7") == 4
def test_none""")  # fmt: skip
    note = Path("note.md")
    assert main(["diff", "HEAD", "--markdown", str(note), "--", *PYTEST]) == 0
    out = capfd.readouterr().out
    assert "1 function changed." in out
    assert "failed -> passed  tests/test_prices.py::test_cents" in out
    assert "before  price(text='1.7') raised ValueError" in out
    assert "after   price(text='1.7') returned 4" in out
    assert "price(text='1')" not in out  # the same as it was
    assert "failed → passed" in note.read_text(encoding="utf-8")
    assert '"since":"HEAD"' in Path("livemap-out/livemap.html").read_text(encoding="utf-8")
    # The project's own files and history are as they were.
    status = subprocess.run(["git", "status", "--porcelain"], capture_output=True, text=True)
    assert status.stdout.split() == ["M", "shop/prices.py", "M", "tests/test_prices.py", "??", "note.md"]  # noqa: E501  # fmt: skip
    # Asking again needs no tests.
    assert main(["diff", "HEAD"]) == 0
    assert "Running" not in capfd.readouterr().out


def test_diff_with_tests_that_cannot_load_the_old_code(
    shop_with_history: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    swap("shop/greet.py", "def hello(name):\n    return 'hello ' + name",
         "def hello(name):\n    return 'Hello ' + name\ndef bye():\n    return 'bye'")  # fmt: skip
    swap("tests/test_greet.py", "from shop import greet\n", "from shop.greet import bye\nfrom shop import greet\ndef test_bye():\n    assert bye() == 'bye'\n")  # noqa: E501  # fmt: skip
    main(["diff", "HEAD", "--", *PYTEST])
    out = capfd.readouterr().out
    assert "  added    bye" in out and "  changed  hello" in out
    # test_hello couldn't run on the old code in today's file, but it could in its own.
    assert "passed -> failed  tests/test_greet.py::test_hello" in out
    assert "1 test can only run on the new code." in out


def test_diff_without_a_difference(
    shop_with_history: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    assert main(["diff", "HEAD", "--", *PYTEST]) == 0
    assert "No function has changed" in capfd.readouterr().out
    assert main(["diff", "nowhere"]) == 2


def test_diff_where_only_the_two_commits_were_fetched(
    shop_with_history: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture[str],
) -> None:
    """As on a build server: no history, and the older commit on no branch."""
    swap("shop/greet.py", "'hello '", "'hello  '")
    git("commit", "-qam", "second")
    base = subprocess.run(["git", "rev-parse", "HEAD~1"], capture_output=True, text=True)
    here = shop_with_history.as_uri()
    git("clone", "-q", "--depth=1", here, str(tmp_path / "server"))
    monkeypatch.chdir(tmp_path / "server")
    git("fetch", "-q", "--depth=1", "origin", base.stdout.strip())
    assert main(["diff", base.stdout.strip(), "--", *PYTEST]) == 1
    assert "passed -> failed  tests/test_greet.py::test_hello" in capfd.readouterr().out


def one(name: str, code: str, file: int = 0) -> Function:
    return Function(file, name, 1, 1, hash=code)


def tiny(functions: list[Function], edges: list[tuple[int, int]], files: list[str]) -> Map:
    return Map(
        project="p", command="c", python="3", files=files, functions=functions,
        edges=[Edge(a, b, 1) for a, b in edges],
        tests=[Test("t.py::test", "passed", [(i, 1) for i in range(len(edges))])],
        test_code={"t.py": {"test": "same"}},
    )  # fmt: skip


def test_moving_a_function_is_not_a_change() -> None:
    before = tiny([one("a", "1"), one("b", "2")], [(-2, 0), (0, 1)], ["x.py"])
    after = tiny([one("a", "1"), one("b", "2", 1)], [(-2, 0), (0, 1)], ["x.py", "y.py"])
    d = changes.diff(before, after)
    assert not d.functions and not d.started and not d.stopped and not d.rerouted


def test_calls_that_started_and_stopped() -> None:
    three = [one("a", "1"), one("b", "2"), one("c", "3")]
    before = tiny(three, [(-2, 0), (0, 1)], ["x.py"])
    after = tiny([one("a", "changed"), *three[1:]], [(-2, 0), (0, 2)], ["x.py"])
    d = changes.diff(before, after)
    assert [(a.how, a.after) for a in d.functions] == [("changed", 0)]
    assert [after.edges[e].callee for e in d.started] == [2]
    assert [before.edges[e].callee for e in d.stopped] == [1]
    assert d.rerouted == ["t.py::test"]


def test_what_counts_as_a_change_to_a_function() -> None:
    def hashes(text: str) -> dict[str, str]:
        found = source.functions_in(text, 0)
        assert found
        return {f.name: f.hash for f in found}

    base = hashes('def f(a):\n    """Doc."""\n    return a\ndef g():\n    def h(): return 1\n')
    same = hashes("# hi\ndef f( a ):\n\n    return (a)\ndef g():\n    def h(): return 1\n")
    assert {k: v for k, v in base.items() if k in "fg"} == {k: v for k, v in same.items() if k in "fg"}  # noqa: E501  # fmt: skip
    inner = hashes("def f(a):\n    return a\ndef g():\n    def h(): return 2\n")
    assert inner["g"] == base["g"] and inner["g.<locals>.h"] != base["g.<locals>.h"]
    wrapped = hashes("@cache\ndef f(a):\n    return a\n")
    assert wrapped["f"] != base["f"]
    assert wrapped["f"][: source.BODY] == base["f"][: source.BODY]
