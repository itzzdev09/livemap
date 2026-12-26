"""The map: what `livemap run` saves and every other command reads."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

FORMAT = 1
OUTSIDE = -1  # called by a library or the interpreter
PROJECT = -2  # called by project code that isn't mapped, normally a test


@dataclass
class Function:
    """One function in the source. `kind` is "module" for a file's top-level code."""

    file: int
    name: str
    line: int
    end: int
    kind: str = "function"
    doc: str = ""
    own: int = 1  # lines not taken up by functions defined inside it
    lazy: bool = False  # a generator: it starts when first read, not when called


@dataclass
class Edge:
    caller: int
    callee: int
    count: int
    via: str | None = None  # the library function in between, if the call wasn't direct


@dataclass
class Failure:
    type: str
    message: str
    at: list[tuple[int, int]] = field(default_factory=list)  # (file, line), outermost first


@dataclass
class Test:
    __test__ = False  # not a test class, whatever pytest thinks

    id: str
    status: str | None
    calls: list[tuple[int, int]]  # (edge, count), in the order each first happened
    failure: Failure | None = None


@dataclass
class Map:
    project: str
    command: str
    python: str
    files: list[str]
    functions: list[Function]
    edges: list[Edge]
    tests: list[Test]
    url: str | None = None  # where to read the code online, ending just before the path
    notes: list[str] = field(default_factory=list)

    def label(self, function: int) -> str:
        """A name to show for a caller or callee."""
        if function == OUTSIDE:
            return "outside the project"
        if function == PROJECT:
            return "test code"
        f = self.functions[function]
        return f"{self.files[f.file]} (top level)" if f.kind == "module" else f.name

    def place(self, function: int) -> str:
        f = self.functions[function]
        return f"{self.files[f.file]}:{f.line}"

    def real(self) -> Iterator[int]:
        """Every function, leaving out the entries for top-level code."""
        return (i for i, f in enumerate(self.functions) if f.kind != "module")

    def ran(self) -> set[int]:
        return {e.callee for e in self.edges}

    def save(self, path: Path) -> None:
        data = {"format": FORMAT, **asdict(self)}
        path.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> Map:
        data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        if data.pop("format", None) != FORMAT:
            raise ValueError(f"{path} was made by another version of livemap. Run it again.")
        data["functions"] = [Function(**f) for f in data["functions"]]
        data["edges"] = [Edge(**e) for e in data["edges"]]
        tests = []
        for t in data["tests"]:
            failure = t["failure"]
            if failure:
                failure = Failure(
                    failure["type"], failure["message"], [(f, n) for f, n in failure["at"]]
                )
            tests.append(Test(t["id"], t["status"], [(e, n) for e, n in t["calls"]], failure))
        data["tests"] = tests
        return cls(**data)
