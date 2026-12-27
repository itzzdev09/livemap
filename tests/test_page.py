"""The page: what's in it, and that it gives the same answers as the commands."""

from __future__ import annotations

import json
import math
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from livemap import page, paths
from livemap.model import Edge, Function, Map
from livemap.search import Search
from tests.test_questions import make_map


def data_of(html: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(html.split('id="data">')[1].split("</script>")[0])
    return data


def test_data_cannot_break_out_of_the_script(shop: Map, shop_root: Path) -> None:
    shop.notes = ["</script><script>alert(1)</script>", "__DATA__"]
    html = page.render(shop, shop_root)
    assert "alert(1)" in html and "</script><script>alert" not in html
    assert data_of(html)["notes"] == shop.notes
    assert "connect-src" not in html  # only the live page may talk to anything


def test_leaving_the_code_out_leaves_values_and_tests_out(shop: Map, shop_root: Path) -> None:
    everything = page.render(shop, shop_root)
    assert "class Cart" in everything and "def test_checkout" in everything
    assert "['1', '2']" in everything
    bare = page.render(shop, None)
    assert "class Cart" not in bare and "def test_checkout" not in bare
    assert "['1', '2']" not in bare


def test_a_page_has_room_for_only_some_values(
    shop: Map, monkeypatch: pytest.MonkeyPatch, shop_root: Path
) -> None:
    whole = data_of(page.render(shop, shop_root))
    monkeypatch.setattr(page, "MAX_EXAMPLES", 300)
    some = data_of(page.render(shop, shop_root))
    assert 0 < len(some["examples"]) < len(whole["examples"])
    shown = {t[2][i] for t in some["tests"] for i in range(2, len(t[2]), 3)}
    assert max(shown) < len(some["examples"]) and -1 in shown
    # What the failing test did comes first.
    failing = next(t for t in some["tests"] if t[1] == "failed")
    assert failing[2][2] >= 0


NODE = """
const [web, data, question] = process.argv.slice(2), fs = require("fs");
const code = ["model.js", "questions.js"].map(f => fs.readFileSync(`${web}/${f}`, "utf8")).join("");
const run = new Function("data", `${code}\\nload(data);\\n${question}`);
console.log(JSON.stringify(run(JSON.parse(fs.readFileSync(data, "utf8")))));
"""

needs_node = pytest.mark.skipif(not shutil.which("node"), reason="needs Node")


def ask_page(m: Map, root: Path | None, folder: Path, question: str) -> Any:
    """Runs JavaScript with the page's own functions, without a browser."""
    (folder / "data.json").write_text(page.pack(m, root), encoding="utf-8")
    done = subprocess.run(
        ["node", "-", str(page.WEB), str(folder / "data.json"), question],
        input=NODE,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@needs_node
def test_paths_agree_with_the_commands(shop: Map, shop_root: Path, tmp_path: Path) -> None:
    answers = ask_page(
        shop,
        shop_root,
        tmp_path,
        """
        const flat = (items, depth) => items.flatMap(
          s => [[s.f.id, s.n, s.count, depth, s.x?.result ?? null], ...flat(s.below, depth + 1)]);
        return T.map(t => {
          const near = closestPassing(t), s = near && split(t, near);
          return [flat(steps(t).top, 0),
            near && [near.id, s.n, s.a?.id ?? null, s.b?.id ?? null, s.onlyA, s.onlyB]];
        });""",
    )
    expected = []
    for test in shop.tests:
        result = {shop.edges[e].callee: shop.examples[x].result for e, x in test.examples.items()}

        def flat(steps: list[paths.Step], depth: int, seen: dict[int, str]) -> list[list[Any]]:
            rows = []
            for s in steps:
                rows.append([s.function, s.number, s.count, depth, seen.get(s.function)])
                rows += flat(s.below, depth + 1, seen)
            return rows

        near = paths.closest_passing(shop, test)
        s = paths.split(shop, test, near) if near else None
        expected.append(
            [
                flat(paths.tree(shop, test), 0, result),
                [near.id, s.shared, s.next_a, s.next_b, s.only_a, s.only_b] if near and s else None,
            ]
        )
    assert answers == expected


@needs_node
def test_search_agrees_with_the_command(shop: Map, shop_root: Path, tmp_path: Path) -> None:
    questions = ["cart size", "Adding up items!", "thread", "raises for an EMPTY cart", "zebra",
                 "HTTPServer parse_text2int", "re.sub upper-case", ""]  # fmt: skip
    asked = f"return {json.dumps(questions)}.map(q => search(q).map(h => [h.f.id, h.score]));"
    answers = ask_page(shop, shop_root, tmp_path, asked)
    search = Search(shop, shop_root)
    for question, found in zip(questions, answers, strict=True):
        expected = [(h.function, pytest.approx(h.score)) for h in search(question, most=1000)]
        assert [(f, score) for f, score in found] == expected, question


@needs_node
def test_the_web_shows_every_function_and_call(tmp_path: Path) -> None:
    # 40 files of 1 to 40 functions, each calling its neighbor and one in the next file.
    m = make_map([(-2, 0)], {})
    m.files, m.functions = [f"p/m{i}.py" for i in range(40)], []
    for file in range(40):
        m.functions += [Function(file, f"f{i}", i + 1, i + 1) for i in range(file + 1)]
    count = len(m.functions)
    m.edges = [Edge(i, (i + step) % count, 1) for i in range(count) for step in (1, 30)]
    # And some that never ran.
    m.functions += [Function(0, f"idle{i}", 90 + i, 90 + i) for i in range(30)]
    settled = """
        while (heat > .01) settle();
        return [ALL.map(d => [d.f.id, d.g.file, d.x / WIDE, d.y, d.r]), WIRES.length];"""
    dots, wires = ask_page(m, None, tmp_path, settled)
    dots.sort()
    assert wires == len(m.edges)
    assert [d[0] for d in dots] == list(range(count + 30))

    def far(a: list[float], b: list[float]) -> float:
        return math.hypot((a[2] - b[2]) * 1.2, a[3] - b[3])

    # No dot touches another, and what never ran is around the rest.
    pairs = [(a, b) for i, a in enumerate(dots) for b in dots[i + 1 :]]
    assert all(far(a, b) > a[4] + b[4] for a, b in pairs)
    edges = [math.hypot(d[2], d[3]) for d in dots]
    assert min(edges[count:]) > max(edges[:count])
    # Functions of one file are closer to each other than to the rest.
    own = [far(a, b) for a, b in pairs if a[1] == b[1] and b[0] < count]
    other = [far(a, b) for a, b in pairs if a[1] != b[1] and b[0] < count]
    assert sum(own) / len(own) < 0.6 * sum(other) / len(other)
    assert sorted(ask_page(m, None, tmp_path, settled)[0]) == dots
    # Dots keep their place and color when a newer map comes in.
    again = """
        while (heat > .01) settle();
        const before = ALL.map(d => [d.x, d.y, d.g.hue]);
        load(data);
        return ALL.every((d, i) => d.g.hue === before[i][2]
          && Math.hypot(d.x - before[i][0], d.y - before[i][1]) < 1e-6);"""
    assert ask_page(m, None, tmp_path, again) is True
