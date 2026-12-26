"""Joins what ran (the recorder's files) with what exists (the source)."""

from __future__ import annotations

import json
import re
import subprocess
from collections import Counter
from pathlib import Path
from typing import Any

from livemap import source
from livemap.model import OUTSIDE, PROJECT, Edge, Failure, Function, Map, Test


class NothingRecorded(Exception):
    """The command ran, but none of the project's functions did."""


def build(root: Path, sources: list[Path], recordings: list[Path], command: str) -> Map:
    root = root.resolve()
    paths = source.python_files(sources)
    files = [p.resolve().relative_to(root).as_posix() for p in paths]
    functions: list[Function] = []
    modules: dict[str, int] = {}  # file -> its entry for top-level code
    at: dict[tuple[str, int], int] = {}  # (file, first line) -> function
    unread: list[str] = []
    for number, (path, file) in enumerate(zip(paths, files, strict=True)):
        text = source.read(path)
        found = source.functions_in(text, number) if text is not None else None
        if found is None:
            unread.append(file)
            continue
        modules[file] = len(functions)
        functions.append(Function(number, file, 1, 1, kind="module"))
        for function in found:
            at.setdefault((file, function.line), len(functions))
            functions.append(function)

    by_file: dict[str, list[int]] = {}
    for (file, _), index in at.items():
        by_file.setdefault(file, []).append(index)

    def owner(file: str, line: int, name: str) -> int | None:
        """The function a piece of code belongs to, for lambdas and class bodies too."""
        exact = at.get((file, line))
        if exact is not None and functions[exact].name == name:
            return exact
        while name := name.rpartition(".<locals>.")[0]:
            around = [
                i
                for i in by_file.get(file, [])
                if functions[i].name == name and functions[i].line <= line <= functions[i].end
            ]
            if around:
                return around[0]
        return modules.get(file)

    edges: list[Edge] = []
    known: dict[tuple[int, int], int] = {}
    tests: dict[str, Test] = {}
    test_calls: dict[str, dict[int, int]] = {}
    file_number = {file: i for i, file in enumerate(files)}
    python = ""
    problems: set[str] = set()
    elsewhere: dict[str, str] = {}
    lost = 0
    unplaced = 0
    recorded: list[dict[str, Any]] = [
        json.loads(p.read_text(encoding="utf-8")) for p in sorted(recordings)
    ]
    # The process that ran the most code speaks for the run.
    recorded.sort(key=lambda r: len(r["codes"]), reverse=True)
    for raw in recorded:
        python = python or raw["python"]
        lost += raw["lost"]
        elsewhere.update(raw["elsewhere"])
        if raw["problem"]:
            problems.add(raw["problem"])
        code_owner = [owner(*code) for code in raw["codes"]]
        numbers: list[int | None] = []
        for caller, callee, via in raw["edges"]:
            target = at.get((raw["codes"][callee][0], raw["codes"][callee][1]))
            origin = caller if caller in (OUTSIDE, PROJECT) else code_owner[caller]
            if target is None or origin is None:
                numbers.append(None)  # code that isn't in the source, such as exec's
                unplaced += 1
                continue
            if (origin, target) not in known:
                known[origin, target] = len(edges)
                edges.append(Edge(origin, target, 0, via))
            elif via is None:
                edges[known[origin, target]].via = None
            numbers.append(known[origin, target])

        _count(raw["untested"], numbers, edges, {})
        for test, status, error, calls in raw["tests"]:
            entry = tests.setdefault(test, Test(test, None, []))
            entry.status = status or entry.status
            if error:
                where = [(file_number[f], n) for f, n in error[2] if f in file_number]
                entry.failure = Failure(error[0], error[1], where)
            _count(calls, numbers, edges, test_calls.setdefault(test, {}))

    for test, calls_made in test_calls.items():
        tests[test].calls = list(calls_made.items())
    if any(e.count == 0 for e in edges):
        edges, tests = _renumber(edges, tests)
    if not edges:
        raise NothingRecorded(_why_nothing(recorded, problems, elsewhere, sources, root))

    notes = sorted(problems)
    if elsewhere:
        notes.append(_installed_copy(elsewhere))
    if unread:
        notes.append(f"{_n(len(unread), 'file')} could not be read: {', '.join(unread[:5])}")
    if unplaced:
        notes.append(f"{_n(unplaced, 'call')} left out: that code isn't in the source files")
    if lost:
        notes.append(f"{_n(lost, 'call')} not recorded, close to the recursion limit")
    return Map(
        project=root.name,
        command=command,
        python=python,
        files=files,
        functions=functions,
        edges=edges,
        tests=sorted(tests.values(), key=lambda t: t.id),
        url=code_url(root),
        notes=notes,
    )


def _count(
    calls: list[list[int]], numbers: list[int | None], edges: list[Edge], into: dict[int, int]
) -> None:
    for edge, times in calls:
        number = numbers[edge]
        if number is not None:
            edges[number].count += times
            into[number] = into.get(number, 0) + times


def _renumber(edges: list[Edge], tests: dict[str, Test]) -> tuple[list[Edge], dict[str, Test]]:
    """Drops connections nothing counted, as left behind in a forked process."""
    kept = [i for i, e in enumerate(edges) if e.count]
    new = {old: i for i, old in enumerate(kept)}
    for test in tests.values():
        test.calls = [(new[e], n) for e, n in test.calls]
    return [edges[i] for i in kept], tests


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
