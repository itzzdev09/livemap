"""Adds the calls that really happened to a graphify graph."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from livemap.model import Map

ORIGIN = "livemap"


@dataclass
class Gap:
    """Calls between two of the project's functions, compared with a graph."""

    known: list[int] = field(default_factory=list)  # edges the graph has in some form
    missing: list[int] = field(default_factory=list)
    unmatched: list[int] = field(default_factory=list)  # one end isn't in the graph at all


def _links(graph: dict[str, Any]) -> list[dict[str, Any]]:
    links: list[dict[str, Any]] = graph["links"] if "links" in graph else graph["edges"]
    return links


def match(m: Map, graph: dict[str, Any]) -> dict[int, str]:
    """The graph node for each function, found by file and line."""
    nodes: dict[tuple[str, int], str] = {}
    prefixes: Counter[str] = Counter()
    for node in graph["nodes"]:
        file = str(node.get("source_file") or "").replace("\\", "/")
        place = str(node.get("source_location") or "")
        if node.get("file_type") != "code" or not place[1:].isdigit():
            continue
        nodes.setdefault((file, int(place[1:])), node["id"])
        for known in m.files:
            if file == known or file.endswith("/" + known):
                prefixes[file[: len(file) - len(known)]] += 1
    if not prefixes:
        return {}
    # graphify writes paths relative to wherever it was started.
    prefix = prefixes.most_common(1)[0][0]
    found: dict[int, str] = {}
    for i in m.real():
        f = m.functions[i]
        # We point at the first decorator; graphify may point at the `def` below it.
        for line in range(f.line, f.end + 1):
            node_id = nodes.get((prefix + m.files[f.file], line))
            if node_id is not None:
                found[i] = node_id
                break
            if line - f.line > 30:
                break
    return found


def compare(m: Map, graph: dict[str, Any]) -> Gap:
    """Generous to the graph: any link between the two, either way round, counts as known.

    So does a link to the class when the call was to `__init__` or the like.
    """
    ids = match(m, graph)
    linked = {(e["source"], e["target"]) for e in _links(graph) if e.get("_origin") != ORIGIN}
    linked |= {(b, a) for a, b in linked}
    owner = {}  # method node -> its class's node
    for e in _links(graph):
        if e.get("relation") == "method":
            owner[e["target"]] = e["source"]
    gap = Gap()
    for number, edge in enumerate(m.edges):
        if edge.caller < 0 or edge.caller == edge.callee:
            continue
        if m.functions[edge.caller].kind == "module":
            continue
        a, b = ids.get(edge.caller), ids.get(edge.callee)
        if a is None or b is None:
            gap.unmatched.append(number)
            continue
        special = m.functions[edge.callee].name.rpartition(".")[2].startswith("__")
        home = owner.get(b)
        by_class = special and home is not None and ((a, home) in linked or owner.get(a) == home)
        (gap.known if (a, b) in linked or by_class else gap.missing).append(number)
    return gap


def has_ours(graph: dict[str, Any]) -> bool:
    return any(e.get("_origin") == ORIGIN for e in _links(graph))


def add_missing(m: Map, graph: dict[str, Any], gap: Gap) -> None:
    """Puts the missing calls in the graph, replacing any from an earlier run."""
    ids = match(m, graph)
    links = _links(graph)
    links[:] = [e for e in links if e.get("_origin") != ORIGIN]
    for number in gap.missing:
        edge = m.edges[number]
        caller = m.functions[edge.caller]
        link = {
            "source": ids[edge.caller],
            "target": ids[edge.callee],
            "relation": "calls",
            "_origin": ORIGIN,
            "confidence": "EXTRACTED",
            "confidence_score": 1.0,
            "context": "seen while running",
            "source_file": m.files[caller.file],
            "source_location": f"L{caller.line}",
            "weight": 1.0,
        }
        if edge.via:
            link["via"] = edge.via
        links.append(link)
