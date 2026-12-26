"""Comparing with a graphify graph, and adding to it."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from livemap import graph
from livemap.cli import main
from livemap.model import Map


def graph_of(m: Map, prefix: str, links: list[tuple[str, str]]) -> dict[str, Any]:
    """A graph with every function, in the shape graphify writes."""
    nodes = [
        {
            "id": f.name,
            "file_type": "code",
            "source_file": prefix + m.files[f.file],
            # graphify points at the `def`; livemap at the first decorator.
            "source_location": f"L{f.line + (f.kind == 'property' or f.name == 'Cart.checkout')}",
        }
        for f in m.functions
        if f.kind != "module"
    ]
    nodes.append({"id": "Cart", "file_type": "code", "source_file": "x", "source_location": ""})
    edges = [{"source": a, "target": b, "relation": "calls"} for a, b in links]
    edges.append({"source": "Cart", "target": "Cart.__init__", "relation": "method"})
    return {"nodes": nodes, "links": edges}


def named(m: Map, numbers: list[int]) -> set[tuple[str, str]]:
    return {(m.label(m.edges[n].caller), m.label(m.edges[n].callee)) for n in numbers}


@pytest.mark.parametrize("prefix", ["", "shop-project/", "C:\\work\\shop-project\\"])
def test_finds_what_the_graph_is_missing(shop: Map, prefix: str) -> None:
    data = graph_of(shop, prefix, [("shout", "upper"), ("Cart.size", "Cart.checkout")])
    gap = graph.compare(shop, data)
    # Either direction counts as known.
    assert named(shop, gap.known) == {("shout", "upper"), ("Cart.checkout", "Cart.size")}
    missing = named(shop, gap.missing)
    assert ("Base.total", "Cart.amount") in missing
    assert not gap.unmatched
    # Calls to itself, and from tests or top-level code, aren't counted either way.
    assert ("countdown", "countdown") not in missing
    assert all("top level" not in a and a != "test code" for a, _ in missing)


def test_write_adds_them_once(
    shop: Map, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "graph.json"
    original = json.dumps(graph_of(shop, "", [("shout", "upper")]))
    path.write_text(original)
    assert main(["graphify", str(path)]) == 0
    assert path.read_text() == original  # only looks unless told to write
    first = capsys.readouterr().out
    assert main(["graphify", str(path), "--write"]) == 0
    once = path.read_text()
    assert (tmp_path / "graph.json.bak").read_text() == original
    assert main(["graphify", str(path), "--write"]) == 0
    assert json.loads(path.read_text()) == json.loads(once)
    assert (tmp_path / "graph.json.bak").read_text() == original
    # What livemap added doesn't count as something graphify knew.
    assert first.splitlines()[:2] == capsys.readouterr().out.splitlines()[:2]
    added = [e for e in json.loads(once)["links"] if e.get("_origin") == "livemap"]
    assert {"source": "Base.total", "target": "Cart.amount"}.items() <= {
        k: v for e in added if e["target"] == "Cart.amount" for k, v in e.items()
    }.items()


def test_another_projects_graph(
    shop: Map, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "graph.json"
    path.write_text(json.dumps({"nodes": [], "links": []}))
    assert main(["graphify", str(path)]) == 2
    assert "Is it for this project?" in capsys.readouterr().err
