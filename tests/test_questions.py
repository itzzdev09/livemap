"""The commands, and that the page gives the same answers."""

from __future__ import annotations

import json
import math
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from livemap import page, paths
from livemap.cli import main
from livemap.model import Edge, Function, Map, Test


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
    assert "Cart.size" in run("path", "test_checkout")
    assert "upper x2 via re.sub" in run("path", "test_shout")
    who = run("who", "Cart.size")
    assert "Called by Cart.checkout x2" in who and "Reached by 2 tests" in who
    assert "Never ran." in run("who", "never")
    assert "Started by test code" in run("who", "ticks")
    why = run("why", "test_empty")
    assert "test_checkout (passed)" in why
    assert "B  Cart.checkout calls Base.total" in why and "A  makes no new calls" in why
    assert "Failed with ValueError: empty cart" in why


def test_commands_that_cannot_answer(shop: Map, capsys: pytest.CaptureFixture[str]) -> None:
    for args, message in (
        (["path", "nope"], "no test matches"),
        (["path", "test_s"], "tests match"),
        (["who", "nope"], "no function matches"),
        (["path", "x", "--from", "elsewhere"], "Run `livemap run` first"),
    ):
        assert main(args) == 2
        assert message in capsys.readouterr().err


def test_page_data_cannot_break_out_of_the_script(shop: Map, shop_root: Path) -> None:
    shop.notes = ["</script><script>alert(1)</script>"]
    html = page.render(shop, shop_root)
    assert "alert(1)" in html and "</script><script>alert" not in html
    data = json.loads(html.split('id="data">')[1].split("</script>")[0])
    assert data["notes"] == shop.notes
    assert any("class Cart" in text for text in data["code"].values())
    assert "class Cart" not in page.render(shop, None)


NODE = """
const fs = require("fs"), html = fs.readFileSync(process.argv[2], "utf8");
const data = html.split('id="data">')[1].split("</script>")[0];
globalThis.document = { getElementById: () => ({ textContent: data }) };
const code = html.split('"use strict";')[1].split("// ---- What's on screen ----")[0];
console.log(JSON.stringify(new Function(code + process.argv[3])()));
"""


def ask_page(html: Path, question: str) -> Any:
    """Runs JavaScript with the page's own functions, without a browser."""
    done = subprocess.run(
        ["node", "-", str(html), question],
        input=NODE,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


needs_node = pytest.mark.skipif(not shutil.which("node"), reason="needs Node")


@needs_node
def test_the_page_agrees_with_the_commands(shop: Map, shop_root: Path) -> None:
    answers = ask_page(
        shop_root / "livemap-out/livemap.html",
        """
        const flat = (items, depth) => items.flatMap(
          s => [[s.f.id, s.n, s.count, depth], ...flat(s.below, depth + 1)]);
        return T.map(t => {
          const near = closestPassing(t), s = near && split(t, near);
          return [flat(steps(t).top, 0),
            near && [near.id, s.n, s.a?.id ?? null, s.b?.id ?? null, s.onlyA, s.onlyB]];
        });""",
    )

    def flat(steps: list[paths.Step], depth: int) -> list[list[int]]:
        rows = []
        for s in steps:
            rows += [[s.function, s.number, s.count, depth], *flat(s.below, depth + 1)]
        return rows

    expected = []
    for test in shop.tests:
        near = paths.closest_passing(shop, test)
        s = paths.split(shop, test, near) if near else None
        expected.append(
            [
                flat(paths.tree(shop, test), 0),
                [near.id, s.shared, s.next_a, s.next_b, s.only_a, s.only_b] if near and s else None,
            ]
        )
    assert answers == expected


@needs_node
def test_the_web_shows_every_function_and_call(tmp_path: Path) -> None:
    # 40 files of 1 to 40 functions, each calling its neighbor and one in the next file.
    m = make_map([(-2, 0)], {})
    m.files, m.functions = [f"p/m{i}.py" for i in range(40)], []
    for file in range(40):
        m.functions += [Function(file, f"f{i}", i + 1, i + 1) for i in range(file + 1)]
    count = len(m.functions)
    m.edges = [Edge(i, (i + step) % count, 1) for i in range(count) for step in (1, 30)]
    html = tmp_path / "map.html"
    html.write_text(page.render(m, None), encoding="utf-8")
    question = """
        placeGroups();
        while (heat > .01) settle();
        return [GROUPS.map(g => [g.x, g.y, g.r]), WIRES.length,
          ALL.map(d => [d.f.id, Math.hypot(d.x - d.g.x, d.y - d.g.y) / d.g.r])];"""
    groups, wires, dots = ask_page(html, question)
    assert wires == len(m.edges)
    assert sorted(i for i, _ in dots) == list(range(count))
    # Each dot stays with its file, and no two files overlap.
    assert max(far for _, far in dots) < 1.1
    for i, (x1, y1, r1) in enumerate(groups):
        for x2, y2, r2 in groups[i + 1 :]:
            assert math.hypot(x1 - x2, y1 - y2) > r1 + r2
    assert ask_page(html, question) == [groups, wires, dots]
