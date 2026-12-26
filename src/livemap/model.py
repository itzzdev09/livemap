"""The map: what `livemap run` saves and every other command reads."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

FORMAT = 2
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
    cached: bool = False  # its decorator remembers results, so not every call runs it
    defaults: dict[str, str] = field(default_factory=dict)  # parameter -> value, if it's plain
    hash: str = ""  # changes with the code, but not with comments, layout or docstrings


@dataclass
class Edge:
    caller: int
    callee: int
    count: int
    via: str | None = None  # the library function in between, if the call wasn't direct


@dataclass
class Example:
    """What went into one call, and what came out."""

    function: int
    given: list[tuple[str, str]]  # (parameter, value in a few words), leaving out defaults
    outcome: str  # "returned", "yielded", "raised", or "" if it was still running
    result: str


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
    examples: dict[int, int] = field(default_factory=dict)  # edge -> what its first call did
    fixtures: list[int] = field(default_factory=list)  # those that ran mapped functions
    again: list[tuple[int, int]] = field(default_factory=list)  # its own later calls, the same way


@dataclass
class Fixture:
    """What setting up a test and cleaning up after it ran, which its own calls leave out."""

    name: str
    functions: list[int]


@dataclass
class Map:
    project: str
    command: str
    python: str
    files: list[str]
    functions: list[Function]
    edges: list[Edge]
    tests: list[Test]  # or one entry for the whole run, if the command wasn't pytest
    examples: list[Example] = field(default_factory=list)
    fixtures: list[Fixture] = field(default_factory=list)
    loose: list[int] = field(default_factory=list)  # functions that ran outside tests, as on import
    sources: list[str] = field(default_factory=list)  # the folders or files that were mapped
    test_code: dict[str, dict[str, str]] = field(default_factory=dict)  # file -> name -> hash
    hashed_by: str = ""  # hashes from another version of Python can't be compared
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

    @property
    def tested(self) -> bool:
        return any(t.status for t in self.tests)

    def reach(self, test: Test) -> set[int]:
        """Every function behind a test, with those that its fixtures ran."""
        found = {self.edges[e].callee for e, _ in test.calls}
        return found.union(*(self.fixtures[f].functions for f in test.fixtures))

    def own(self, test: Test) -> list[int]:
        """The examples of what a test called itself."""
        own = [x for e, x in test.examples.items() if self.edges[e].caller == PROJECT]
        return [*own, *(x for _, x in test.again)]

    def real(self) -> Iterator[int]:
        """Every function, leaving out the entries for top-level code."""
        return (i for i, f in enumerate(self.functions) if f.kind != "module")

    def ran(self) -> set[int]:
        return {e.callee for e in self.edges}

    def save(self, path: Path) -> None:
        data = {"format": FORMAT, **asdict(self)}
        for test in data["tests"]:
            test["examples"] = list(test["examples"].items())  # JSON keys can't be numbers
        path.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> Map:
        try:
            data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
            if data.pop("format", None) == FORMAT:
                return cls._read(data)
        except (KeyError, TypeError, IndexError):
            pass
        raise ValueError(f"{path} was made by another version of livemap. Run it again.")

    @classmethod
    def _read(cls, data: dict[str, Any]) -> Map:
        data["functions"] = [Function(**f) for f in data["functions"]]
        data["edges"] = [Edge(**e) for e in data["edges"]]
        data["fixtures"] = [Fixture(**f) for f in data["fixtures"]]
        data["examples"] = [
            Example(x["function"], [(n, v) for n, v in x["given"]], x["outcome"], x["result"])
            for x in data["examples"]
        ]
        for test in data["tests"]:
            # JSON has no tuples, and its keys are never numbers.
            test["calls"] = [(e, n) for e, n in test["calls"]]
            test["again"] = [(e, x) for e, x in test["again"]]
            test["examples"] = {e: x for e, x in test["examples"]}
            if failure := test["failure"]:
                failure["at"] = [(f, n) for f, n in failure["at"]]
                test["failure"] = Failure(**failure)
        data["tests"] = [Test(**t) for t in data["tests"]]
        return cls(**data)
