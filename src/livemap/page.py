"""Writes the map as one HTML file that needs no network."""

from __future__ import annotations

import json
from pathlib import Path

from livemap import source
from livemap.model import Map

MAX_FILE = 400_000  # characters; longer files are usually generated


def render(m: Map, root: Path | None) -> str:
    """`root` is where to read the source from, or None to leave it out."""
    code: dict[int, str] = {}
    if root is not None:
        for number, file in enumerate(m.files):
            text = source.read(root / file)
            if text is not None and len(text) <= MAX_FILE:
                code[number] = text
    data = {
        "project": m.project,
        "command": m.command,
        "url": m.url,
        "notes": m.notes,
        "files": m.files,
        "code": code,
        # Short rows: a big project has tens of thousands of these.
        "functions": [
            [f.file, f.name, f.line, f.end, f.own, f.kind, f.doc, int(f.lazy)] for f in m.functions
        ],
        "edges": [[e.caller, e.callee, e.count, e.via] for e in m.edges],
        "tests": [
            [
                t.id,
                t.status,
                [n for call in t.calls for n in call],
                [t.failure.type, t.failure.message, t.failure.at] if t.failure else None,
            ]
            for t in m.tests
        ],
    }
    # "<" can't appear in the page's data, so no string in it can close the script tag.
    packed = json.dumps(data, separators=(",", ":"), ensure_ascii=False).replace("<", "\\u003c")
    template = (Path(__file__).parent / "page.html").read_text(encoding="utf-8")
    before, after = template.split("__DATA__")
    return before + packed + after
