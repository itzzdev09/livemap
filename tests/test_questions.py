"""The questions that a map answers, on the command line."""

from __future__ import annotations

from pathlib import Path

import pytest

from livemap import paths
from livemap.answers import blame
from livemap.cli import main
from livemap.model import Edge, Failure, Function, Map, Test
from livemap.search import Search
from livemap.suspects import suspects
from livemap.tour import tour


def make_map(edges: list[tuple[int, int]], tests: dict[str, tuple[str, list[int]]]) -> Map:
    count = max(max(e) for e in edges) + 1
    return Map(
        project="p",
        command="c",
        python="3",
        files=["m.py"],
        functions=[Function(0, f"f{i}", i + 1, i + 1) for i in range(count)],
        edges=[Edge(a, b, 1) for a, b in edges],
        tests=[Test(n, status, [(e, 1) for e in calls]) for n, (status, calls) in tests.items()],
    )


def test_tree_puts_each_function_under_its_first_caller() -> None:
    # test -> 0 -> 1, then 0 -> 2, then 1 -> 3 on a later call, then 2 -> 1 again.
    m = make_map([(-2, 0), (0, 1), (0, 2), (1, 3), (2, 1)], {"t": ("passed", [0, 1, 2, 3, 4])})
    (top,) = paths.tree(m, m.tests[0])
    assert [(s.function, s.number, s.count) for s in top.below] == [(1, 2, 2), (2, 3, 1)]
    assert [(s.function, s.number) for s in top.below[0].below] == [(3, 4)]


def test_split_and_closest() -> None:
    m = make_map(
        [(-2, 0), (0, 1), (1, 2), (1, 3), (-2, 4)],
        {
            "a.py::bad": ("failed", [0, 1, 2]),
            "a.py::near": ("passed", [0, 1, 3]),
            "a.py::far": ("passed", [4]),
            "b.py::same": ("failed", [0, 1, 2]),
        },
    )
    bad, near, far, same = m.tests
    assert paths.closest_passing(m, bad) is near
    assert paths.closest_passing(m, far) is None
    s = paths.split(m, bad, near)
    assert (s.shared, s.last, s.next_a, s.next_b, s.only_a, s.only_b) == (2, 1, 2, 3, [2], [3])
    s = paths.split(m, bad, same)
    assert (s.shared, s.next_a, s.next_b) == (3, None, None)


def test_finding_functions(shop: Map) -> None:
    def names(text: str) -> list[str]:
        return [shop.functions[i].name for i in paths.find_functions(shop, text)]

    assert names("amount") == ["Base.amount", "Cart.amount"]
    assert names("Cart.amount") == names("cart.py:Cart.amount") == ["Cart.amount"]
    assert names("money.py:amount") == []
    never = next(f for f in shop.functions if f.name == "never")
    assert names(f"cart.py:{never.line + 2}") == ["never.<locals>.inner"]


def test_commands(shop: Map, capsys: pytest.CaptureFixture[str]) -> None:
    def run(*args: str) -> str:
        assert main(list(args)) == 0
        return capsys.readouterr().out

    assert run("tests").splitlines()[0].startswith("failed")
    checkout = run("path", "test_checkout")
    assert "Cart(items=['1', '2'])" in checkout and "Cart.checkout() returned 3" in checkout
    assert "x2  via re.sub" in run("path", "test_shout")
    who = run("who", "Cart.size")
    assert "Called by Cart.checkout x2" in who and "Reached by 2 tests" in who
    assert "Never ran." in run("who", "never")
    assert "Started by test code" in run("who", "ticks")
    why = run("why", "test_empty")
    assert "test_checkout (passed)" in why
    assert "B  Cart.checkout calls Base.total" in why and "A  makes no new calls" in why
    assert "Failed with ValueError: empty cart" in why
    assert "Most likely to hold the bug:\n  1. Cart.checkout" in why
    everything = run("why")
    assert "1 test failed." in everything and "1 x ValueError: empty cart" in everything
    assert "  1. Cart.checkout" in everything


def test_commands_that_cannot_answer(shop: Map, capsys: pytest.CaptureFixture[str]) -> None:
    for args, message in (
        (["path", "nope"], "no test matches"),
        (["path", "test_s"], "tests match"),
        (["who", "nope"], "no function matches"),
        (["find", "zebra"], "nothing here is about"),
        (["path", "x", "--from", "elsewhere"], "Run `livemap run` first"),
    ):
        assert main(args) == 2
        assert message in capsys.readouterr().err


def test_tour_shows_the_most_with_few_tests(shop: Map, capsys: pytest.CaptureFixture[str]) -> None:
    stops = tour(shop)
    seen: set[int] = set()
    for stop in stops:
        ran = {shop.edges[e].callee for e, _ in shop.tests[stop.test].calls}
        assert set(stop.new) == ran - seen
        seen |= ran
        assert stop.seen == len(seen)
    passing = [t for t in shop.tests if t.status == "passed"]
    assert seen == {shop.edges[e].callee for t in passing for e, _ in t.calls}
    assert main(["tour"]) == 0
    out = capsys.readouterr().out
    assert "def test_checkout():" in out and "returned 3" in out


def test_find_uses_names_docs_code_and_tests(shop: Map, shop_root: Path) -> None:
    search = Search(shop, shop_root)

    def first(text: str) -> str:
        return shop.functions[search(text)[0].function].name

    assert first("cart size") == "Cart.size"
    assert first("adding up items") == "Cart.amount"  # from its docstring
    assert first("raises for an empty cart") == "Cart.checkout"
    # Nothing in the code of `clock` says thread. The test that runs it does.
    assert first("thread") == "clock"
    assert search("zebra") == []


def test_suspects_run_in_failing_tests_and_not_in_passing_ones() -> None:
    m = make_map(
        [(-2, 0), (0, 1), (0, 2), (2, 3)],
        {
            "bad": ("failed", [0, 1, 2, 3]),
            "good": ("passed", [0, 1]),
            "fine": ("passed", [0]),
        },
    )
    order = [s.function for s in suspects(m, [m.tests[0]])]
    # f2 only hands over to f3, which is as suspicious, so f3 is the better guess.
    assert order == [3, 2, 1, 0]
    m.tests[0].failure = Failure("E", "", [(0, 1), (0, 3)])  # lines of f0 and f2
    assert suspects(m, [m.tests[0]])[0].function == 2


def test_two_bugs_at_once() -> None:
    m = make_map(
        [(-2, 0), (0, 1), (0, 2), (0, 3)],
        {
            "bad1": ("failed", [0, 1]),
            "bad2": ("failed", [0, 2]),
            **{f"good{i}": ("passed", [0, 3]) for i in range(5)},
        },
    )
    order = [s.function for s in suspects(m, m.tests[:2])]
    assert set(order[:2]) == {1, 2}  # and not f0, though every failing test runs it


def test_each_type_of_error_gets_its_own_suspects() -> None:
    m = make_map(
        [(-2, 0), (0, 1), (0, 2)],
        {
            "a": ("failed", [0, 1]),
            "b": ("failed", [0, 1]),
            "c": ("failed", [0, 2]),
            "crash": ("error", [0]),
            "good": ("passed", [0]),
        },
    )
    for test, error in zip(m.tests, ["KeyError", "KeyError", "TypeError"], strict=False):
        test.failure = Failure(error, "no\nmore")
    text = blame(m, m.tests[:4])
    assert text.startswith(
        "4 tests failed.\n\n2 x KeyError: no\nMost likely to hold the bug:\n  1. f1"
    )
    assert "\n\n1 x TypeError: no\nMost likely to hold the bug:\n  1. f2" in text
    assert "\n\n1 x failed without an error\nMost likely" in text
