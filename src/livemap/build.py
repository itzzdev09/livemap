"""Joins what ran (the recorder's files) with what exists (the source)."""

from __future__ import annotations

import json
import re
import subprocess
from collections import Counter
from collections.abc import Iterable
from pathlib import Path, PurePosixPath
from typing import Any

from livemap import source
from livemap.model import OUTSIDE, PROJECT, Edge, Example, Failure, Fixture, Function, Map, Test


class NothingRecorded(Exception):
    """The command ran, but none of the project's functions did."""


class Places:
    """The project's functions, and which of them a running piece of code belongs to."""

    def __init__(self, root: Path, sources: list[Path]) -> None:
        root = root.resolve()
        paths = source.python_files(sources)
        self.files = [p.resolve().relative_to(root).as_posix() for p in paths]
        self.functions: list[Function] = []
        self.unread: list[str] = []
        self._modules: dict[str, int] = {}  # file -> its entry for top-level code
        self._at: dict[tuple[str, int], int] = {}  # (file, first line) -> function
        self._by_file: dict[str, list[int]] = {}
        for number, (path, file) in enumerate(zip(paths, self.files, strict=True)):
            text = source.read(path)
            found = source.functions_in(text, number, file) if text is not None else None
            if found is None:
                self.unread.append(file)
                continue
            self._modules[file] = len(self.functions)
            self.functions.append(found[0])
            for function in found[1:]:
                self._at.setdefault((file, function.line), len(self.functions))
                self.functions.append(function)
        for (file, _), index in self._at.items():
            self._by_file.setdefault(file, []).append(index)

    def exact(self, code: list[Any]) -> int | None:
        return self._at.get((code[0], code[1]))

    def owner(self, code: list[Any]) -> int | None:
        """The function a piece of code belongs to, for lambdas and class bodies too."""
        file, line, name = code
        exact = self._at.get((file, line))
        if exact is not None and self.functions[exact].name == name:
            return exact
        while name := name.rpartition(".<locals>.")[0]:
            for i in self._by_file.get(file, []):
                f = self.functions[i]
                if f.name == name and f.line <= line <= f.end:
                    return i
        return self._modules.get(file)


def build(root: Path, sources: list[Path], recordings: list[Path], command: str) -> Map:
    root = root.resolve()
    places = Places(root, sources)
    joined = _Joined()
    file_number = {file: i for i, file in enumerate(places.files)}
    recorded: list[dict[str, Any]] = [
        json.loads(p.read_text(encoding="utf-8")) for p in sorted(recordings)
    ]
    # The process that ran the most code speaks for the run.
    recorded.sort(key=lambda r: len(r["codes"]), reverse=True)
    problems = {r["problem"] for r in recorded if r["problem"]}
    elsewhere: dict[str, str] = {}
    unplaced = 0
    whole = Test(command, None, [])
    tests: dict[str, Test] = {}
    fixtures: dict[str, Test] = {}  # kept like tests until everything is joined
    uses: dict[str, set[str]] = {}
    for raw in recorded:
        elsewhere.update(raw["elsewhere"])
        owners = [places.owner(code) for code in raw["codes"]]
        exact = [places.exact(code) for code in raw["codes"]]
        numbers: list[int | None] = []
        for caller, callee, via in raw["edges"]:
            target = exact[callee]
            origin = caller if caller in (OUTSIDE, PROJECT) else owners[caller]
            if target is None or origin is None:
                numbers.append(None)  # code that isn't in the source, such as exec's
                unplaced += 1
            else:
                numbers.append(joined.edge(origin, target, via))
        shown: list[int | None] = []
        for code, given, outcome, result in raw["examples"]:
            f = exact[code]
            if f is None:
                shown.append(None)
                continue
            usual = places.functions[f].defaults
            given = [(name, value) for name, value in given if usual.get(name) != value]
            shown.append(joined.example(f, given, outcome, result))
        joined.count(raw["untested"], numbers, shown, whole)
        used = []
        for name, calls in raw["fixtures"]:
            joined.count(calls, numbers, shown, fixtures.setdefault(name, Test(name, None, [])))
            used.append(name)
        for test, status, error, calls, names, again in raw["tests"]:
            entry = tests.setdefault(test, Test(test, None, []))
            entry.status = status or entry.status
            if error:
                where = [(file_number[f], n) for f, n in error[2] if f in file_number]
                entry.failure = Failure(error[0], error[1], where)
            joined.count(calls, numbers, shown, entry)
            for edge, example in again:
                e, x = numbers[edge], shown[example]
                if e is not None and x is not None:
                    entry.again.append((e, x))
            uses.setdefault(test, set()).update(used[n] for n in names)

    # A command that isn't pytest has one story to tell: the whole run.
    listed = sorted(tests.values(), key=lambda t: t.id) if tests else [whole]
    edges = joined.finish([*tests.values(), *fixtures.values(), whole])
    if not edges:
        raise NothingRecorded(_why_nothing(recorded, problems, elsewhere, sources, root))

    def ran(test: Test) -> list[int]:
        return sorted({edges[e].callee for e, _ in test.calls})

    busy = [name for name, f in fixtures.items() if f.calls]
    number = {name: i for i, name in enumerate(busy)}
    for name, names in uses.items():
        tests[name].fixtures = sorted(number[n] for n in names if n in number)

    notes = sorted(problems)
    if elsewhere:
        notes.append(_installed_copy(elsewhere))
    if places.unread:
        some = ", ".join(places.unread[:5])
        notes.append(f"{_n(len(places.unread), 'file')} could not be read: {some}")
    if unplaced:
        notes.append(f"{_n(unplaced, 'call')} left out: that code isn't in the source files")
    if lost := sum(r["lost"] for r in recorded):
        notes.append(f"{_n(lost, 'call')} not recorded, close to the recursion limit")
    return Map(
        project=root.name,
        command=command,
        sources=[s.resolve().relative_to(root).as_posix() for s in sources],
        python=recorded[0]["python"],
        files=places.files,
        functions=places.functions,
        edges=edges,
        tests=listed,
        examples=joined.examples,
        fixtures=[Fixture(name, ran(fixtures[name])) for name in busy],
        loose=ran(whole) if tests else [],
        test_code=test_code(root, tests),
        hashed_by=source.HASHED_BY,
        url=code_url(root),
        notes=notes,
    )


class _Joined:
    """Calls and examples from several processes, numbered as one."""

    def __init__(self) -> None:
        self.edges: list[Edge] = []
        self.examples: list[Example] = []
        self._edge: dict[tuple[int, int], int] = {}
        self._example: dict[tuple[Any, ...], int] = {}

    def edge(self, origin: int, target: int, via: str | None) -> int:
        number = self._edge.setdefault((origin, target), len(self.edges))
        if number == len(self.edges):
            self.edges.append(Edge(origin, target, 0, via))
        elif via is None:
            self.edges[number].via = None
        return number

    def example(
        self, function: int, given: list[tuple[str, str]], outcome: str, result: str
    ) -> int:
        key = (function, tuple(given), outcome, result)
        number = self._example.setdefault(key, len(self.examples))
        if number == len(self.examples):
            self.examples.append(Example(function, given, outcome, result))
        return number

    def count(
        self,
        calls: list[list[int]],
        numbers: list[int | None],
        shown: list[int | None],
        test: Test,
    ) -> None:
        so_far = dict(test.calls)
        for edge, times, example in calls:
            number = numbers[edge]
            if number is None:
                continue
            self.edges[number].count += times
            so_far[number] = so_far.get(number, 0) + times
            if example >= 0 and (known := shown[example]) is not None:
                test.examples.setdefault(number, known)
        test.calls = list(so_far.items())

    def finish(self, tests: list[Test]) -> list[Edge]:
        """Drops connections nothing counted, as left behind in a forked process."""
        kept = [i for i, e in enumerate(self.edges) if e.count]
        if len(kept) < len(self.edges):
            new = {old: i for i, old in enumerate(kept)}
            for test in tests:
                test.calls = [(new[e], n) for e, n in test.calls]
                test.examples = {new[e]: n for e, n in test.examples.items()}
                test.again = [(new[e], n) for e, n in test.again]
        return [self.edges[i] for i in kept]


def test_code(root: Path, tests: Iterable[str], beside: bool = False) -> dict[str, dict[str, str]]:
    """The hash of every function in the tests' files, and in each conftest.py they use.

    With `beside`, test files next to those count too.
    """
    files = {t.partition("::")[0] for t in tests}
    if beside:
        for folder in {root / PurePosixPath(f).parent for f in files}:
            near = [*folder.glob("test_*.py"), *folder.glob("*_test.py")]
            files |= {p.relative_to(root).as_posix() for p in near}
    for file in list(files):
        files |= {(p / "conftest.py").as_posix() for p in PurePosixPath(file).parents}
    found = {}
    for file in sorted(files):
        path = root / file
        text = source.read(path) if path.is_file() else None
        functions = source.functions_in(text, 0) if text is not None else None
        if functions:
            found[file] = {f.name if f.kind != "module" else "": f.hash for f in functions}
    return found


def _n(count: int, thing: str) -> str:
    return f"{count:,} {thing}{'' if count == 1 else 's'}"


def _installed_copy(elsewhere: dict[str, str]) -> str:
    name, folder = next(iter(elsewhere.items()))
    return (
        f"The command imported an installed copy of {name} from {Path(folder).name}, not the "
        "code in this folder. Run `pip install -e .` in the environment it uses."
    )


def _why_nothing(
    recorded: list[dict[str, Any]],
    problems: set[str],
    elsewhere: dict[str, str],
    sources: list[Path],
    root: Path,
) -> str:
    if problems:
        return "livemap " + "; ".join(sorted(problems)) + "."
    if elsewhere:
        return _installed_copy(elsewhere)
    names = ", ".join(s.relative_to(root).as_posix() for s in sources)
    if recorded:
        return f"The command ran, but no function in {names} did. Use --source to pick others."
    return (
        f"The command never started Python, or never used {names}. Tools such as tox clear "
        "the environment: run pytest directly, or use --source to pick other code."
    )


def code_url(root: Path) -> str | None:
    """A GitHub address for this exact commit, if GitHub has it.

    Only the owner and name are taken from the remote, which can contain a password.
    """
    remote = _git(root, "remote", "get-url", "origin")
    match = re.search(r"github\.com[:/]([\w.-]+)/([\w.-]+?)(?:\.git)?/?$", remote or "")
    commit = _git(root, "rev-parse", "HEAD")
    if not match or not commit or not _git(root, "branch", "-r", "--contains", commit):
        return None
    prefix = _git(root, "rev-parse", "--show-prefix") or ""
    return f"https://github.com/{match[1]}/{match[2]}/blob/{commit}/{prefix}"


def _git(root: Path, *args: str) -> str | None:
    try:
        done = subprocess.run(
            ["git", "-C", str(root), *args], capture_output=True, text=True, timeout=10
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def tests_reaching(m: Map) -> Counter[int]:
    """How many tests run each function."""
    reach: Counter[int] = Counter()
    for test in m.tests:
        reach.update({m.edges[e].callee for e, _ in test.calls})
    return reach
