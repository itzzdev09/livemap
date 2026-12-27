"""The answers in words, for the terminal and for coding agents."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from livemap import changes, paths
from livemap.model import Edge, Example, Map, Test
from livemap.search import Search, tests_code
from livemap.suspects import FAILED, KINDS, by_error, suspects
from livemap.tour import tour


class NoAnswer(Exception):
    """The question can't be answered. The message says what to try instead."""


def plural(count: int, thing: str) -> str:
    return f"{count:,} {thing}{'' if count == 1 else 's'}"


def example(m: Map, x: Example, short: bool = True) -> str:
    """Such as `parse(text='1') returned 1`. Arguments that are the default are left out."""
    name = m.functions[x.function].name
    made = name.endswith(".__init__")
    given = [(n, v) for n, v in x.given if n not in ("self", "cls")]
    shown = ", ".join(f"{n}={_cut(v, 60) if short else v}" for n, v in given)
    if made and x.outcome == "returned":
        return f"{name.removesuffix('.__init__')}({shown})"
    result = _cut(x.result, 90) if short else x.result
    return f"{name}({shown}) {x.outcome or 'was still running'} {result}".rstrip()


def _cut(text: str, most: int) -> str:
    return text if len(text) <= most else text[: most - 1] + "…"


def summary(m: Map) -> str:
    total = sum(1 for _ in m.real())
    text = f"{len(m.ran()):,} of {total:,} functions ran"
    if not m.tested:
        return text + "."
    counts = sorted(len({m.edges[e].callee for e, _ in t.calls}) for t in m.tests if t.calls)
    middle = counts[len(counts) // 2] if counts else 0
    return f"{text}, in {plural(len(m.tests), 'test')}. A typical test runs {middle:,}."


def tests(m: Map, text: str = "", most: int | None = None) -> str:
    found = paths.find_tests(m, text) if text else m.tests
    if not found:
        raise NoAnswer(f"no test matches {text!r}.")
    lines = [
        f"{t.status or '?':8} {len({m.edges[e].callee for e, _ in t.calls}):5,}  {t.id}"
        for t in sorted(found, key=lambda t: t.status not in FAILED)
    ]
    if most and len(lines) > most:
        lines[most:] = [f"and {len(lines) - most:,} more"]
    return "\n".join(lines)


def one_test(m: Map, text: str) -> Test:
    found = paths.find_tests(m, text)
    if not found:
        raise NoAnswer(f"no test matches {text!r}. `livemap tests` lists them.")
    if len(found) > 1:
        shown = "\n  ".join(t.id for t in found[:10])
        more = f"\n  and {len(found) - 10} more" if len(found) > 10 else ""
        raise NoAnswer(f"{len(found)} tests match {text!r}:\n  {shown}{more}")
    return found[0]


def guide(m: Map, root: Path, stops: int) -> str:
    found = tour(m, stops)
    if not found:
        raise NoAnswer("a tour is made of passing tests, and this map has none.")
    ran = len({m.edges[e].callee for t in m.tests for e, _ in t.calls})
    code = tests_code(m, root)
    lines = [f"{plural(len(found), 'test')} that show {found[-1].seen * 100 // ran}% of what runs."]
    for number, stop in enumerate(found, 1):
        test = m.tests[stop.test]
        lines.append(f"\n{number}. {test.id}")
        for line in code.get(test.id, "").splitlines()[:12]:
            lines.append(f"   | {line}")
        shown = [example(m, m.examples[x]) for x in m.own(test)][:3]
        lines += [f"   {x}" for x in shown]
        by_file: dict[int, list[str]] = {}
        for f in stop.new:
            by_file.setdefault(m.functions[f].file, []).append(m.functions[f].name)
        lines.append(f"   New here ({found[number - 1].seen * 100 // ran}% seen so far):")
        for file, names in by_file.items():
            more = f" and {len(names) - 6} more" if len(names) > 6 else ""
            lines.append(f"     {m.files[file]}: {', '.join(names[:6])}{more}")
    lines.append("\nFollow one with `livemap path TEST`.")
    return "\n".join(lines)


def find(m: Map, root: Path, text: str, most: int = 10) -> str:
    found = Search(m, root)(text, most)
    if not found:
        raise NoAnswer(f"nothing here is about {text!r}.")
    lines = []
    for hit in found:
        f = m.functions[hit.function]
        lines.append(f"{f.name}  {m.place(hit.function)}")
        if f.doc:
            lines.append(f"  {_cut(f.doc.splitlines()[0], 100)}")
        if hit.tests:
            lines.append(f"  runs in {m.tests[hit.tests[0]].id}")
    return "\n".join(lines)


def path(m: Map, text: str) -> str:
    test = one_test(m, text)
    lines = [f"{test.id} ({test.status or 'the whole run'})"]
    if not test.calls:
        lines.append("This test runs none of the mapped functions.")
    first: dict[int, int | None] = {}
    for e, _ in test.calls:
        first.setdefault(m.edges[e].callee, test.examples.get(e))

    def show(steps: list[paths.Step], depth: int) -> None:
        for step in steps:
            x = first.get(step.function)
            name = m.functions[step.function].name if x is None else example(m, m.examples[x])
            times = f"  x{step.count:,}" if step.count > 1 else ""
            via = f"  via {step.via}" if step.via else ""
            lines.append(
                f"{step.number:4} {'  ' * depth}{name}{times}{via}  [{m.place(step.function)}]"
            )
            show(step.below, depth + 1)

    show(paths.tree(m, test), 0)
    return "\n".join(lines + _failure(m, test))


def _failure(m: Map, test: Test) -> list[str]:
    if test.failure is None:
        return []
    first_line = test.failure.message.partition("\n")[0]
    return [f"Failed with {test.failure.type}: {first_line}"] + [
        f"  at {m.files[file]}:{line}" for file, line in test.failure.at[-3:]
    ]


def who(m: Map, text: str) -> str:
    found = paths.find_functions(m, text)
    if not found:
        raise NoAnswer(f"no function matches {text!r}.")
    if len(found) > 8:
        places = "\n  ".join(f"{m.place(i)} {m.functions[i].name}" for i in found[:15])
        raise NoAnswer(f"{len(found)} functions match {text!r}. Add a file or class:\n  {places}")
    lines: list[str] = []
    for index in found:
        f = m.functions[index]
        lines.append(f"{f.name}  {m.place(index)}")
        if f.doc:
            lines.append(f"  {f.doc.splitlines()[0]}")
        callers = [e for e in m.edges if e.callee == index]
        if not callers:
            lines += ["  Never ran.", ""]
            continue
        usual = Counter(
            x
            for t in m.tests
            for x in {*t.examples.values(), *(x for _, x in t.again)}
            if m.examples[x].function == index
        )
        lines += [f"  {example(m, m.examples[x])}" for x in telling(m, usual, 4)]
        for title, edges, end in (
            ("Started by" if f.lazy else "Called by", callers, "caller"),
            ("Calls", [e for e in m.edges if e.caller == index], "callee"),
        ):
            for edge in sorted(edges, key=lambda e: -e.count)[:10]:
                other = getattr(edge, end)
                place = f"  {m.place(other)}" if other >= 0 else ""
                via = f" via {edge.via}" if edge.via else ""
                lines.append(f"  {title} {m.label(other)} x{edge.count:,}{via}{place}")
            if len(edges) > 10:
                lines.append(f"  {title} {len(edges) - 10} more")
        if m.tested:
            reached = [t for t in m.tests if any(m.edges[e].callee == index for e, _ in t.calls)]
            # The most focused tests say the most about one function.
            reached.sort(key=lambda t: len(t.calls))
            lines.append(f"  Reached by {plural(len(reached), 'test')}")
            lines += [f"    {t.id}" for t in reached[:5]]
        lines.append("")
    return "\n".join(lines).rstrip()


def telling(m: Map, usual: Counter[int], most: int) -> list[int]:
    """The examples of one function that say the most: with different results, and short."""
    order = sorted(usual, key=lambda x: (_dull(m.examples[x]), -usual[x], x))
    by_result: dict[str, int] = {}
    for x in order:
        by_result.setdefault(m.examples[x].result, x)
    fresh = list(by_result.values())
    return (fresh + [x for x in order if x not in set(fresh)])[:most]


def _dull(x: Example) -> int:
    """0 for an example that is easy to read, more for one with little or too much in it."""
    size = sum(len(v) for n, v in x.given if n != "self") + len(x.result)
    return (size > 160) + (x.result in ("", "None")) + ("…" in x.result) + (not x.given)


def why(m: Map, text: str = "", other: str = "") -> str:
    failing = [t for t in m.tests if t.status in FAILED]
    if not text:
        if not failing:
            raise NoAnswer("no test failed. Give two tests to see where they part ways.")
        return blame(m, failing)
    a = one_test(m, text)
    if other:
        b = one_test(m, other)
    else:
        closest = paths.closest_passing(m, a)
        if closest is None:
            raise NoAnswer("no passing test runs any of the same code.")
        b = closest
    s = paths.split(m, a, b)

    def call(edge: int | None, test: Test) -> str:
        if edge is None:
            return "makes no new calls"
        e = m.edges[edge]
        what = m.label(e.callee)
        if edge in test.examples:
            what = example(m, m.examples[test.examples[edge]])
        return f"{m.label(e.caller)} calls {what}  [{m.place(e.callee)}]"

    lines = [f"A  {a.id} ({a.status})", f"B  {b.id} ({b.status})", ""]
    if s.last is None:
        lines.append("They differ from the first call.")
    else:
        lines.append(f"Same for the first {plural(s.shared, 'new call')}. The last one they share:")
        lines.append(f"   {call(s.last, a)}")
    if s.next_a is None and s.next_b is None:
        lines.append("Both make the same calls. The difference is in the values, not the path.")
    else:
        lines += ["Then:", f"A  {call(s.next_a, a)}", f"B  {call(s.next_b, b)}"]
    for name, only in (("A", s.only_a), ("B", s.only_b)):
        if only:
            names = ", ".join(m.functions[i].name for i in only[:8])
            more = f" and {len(only) - 8} more" if len(only) > 8 else ""
            lines.append(f"Only {name} runs {names}{more}")
    if a.status in FAILED:
        lines += ["", *_failure(m, a), "", _suspects(m, [a])]
    return "\n".join(lines)


def blame(m: Map, failing: list[Test]) -> str:
    """What the failing tests say, and which functions they point to, for each type of error."""
    groups = by_error(failing)
    lines = [f"{plural(len(failing), 'test')} failed."]
    for group in groups[:KINDS]:
        messages = Counter(_error(t, 90) for t in group)
        lines += ["", *(f"{n} x {message}" for message, n in messages.most_common(3))]
        if len(messages) > 3:
            lines.append(f"and {plural(len(messages) - 3, 'other message')}")
        lines += [
            _suspects(m, group, 8 if len(groups) == 1 else 5),
            f"See `livemap why {group[0].id}`",
        ]
    if len(groups) > KINDS:
        lines += ["", f"And {plural(len(groups) - KINDS, 'more type')} of error."]
    return "\n".join(lines)


def _error(t: Test, most: int) -> str:
    if t.failure is None:
        return "failed without an error"
    return f"{t.failure.type}: {_cut(t.failure.message.partition(chr(10))[0], most)}"


def _suspects(m: Map, failing: list[Test], most: int = 8) -> str:
    found = suspects(m, failing)[:most]
    if not found:
        return "None of the mapped functions ran."
    lines = ["Most likely to hold the bug:"]
    for number, s in enumerate(found, 1):
        among = f"runs in {s.failing} of {plural(len(failing), 'failing test')}"
        blamed = ", the error came through it" if s.blamed else ""
        name = m.functions[s.function].name
        passing = plural(s.passing, "passing test")
        lines.append(f"{number:3}. {name}  {m.place(s.function)}")
        lines.append(f"     {among} and {passing}{blamed}")
    return "\n".join(lines)


def what_changed(before: Map, after: Map, d: changes.Diff, since: str) -> str:
    if not d.functions:
        return f"No function has changed since {since}."
    lines = [f"Since {since}, {plural(len(d.functions), 'function')} changed."]
    for a in d.functions[:20]:
        m, i = (after, a.after) if a.after is not None else (before, a.before)
        assert i is not None
        lines.append(f"  {a.how:8} {m.label(i)}  {m.place(i)}")
    if len(d.functions) > 20:
        lines.append(f"  and {len(d.functions) - 20} more")
    if d.untested:
        names = ", ".join(after.functions[i].name for i in d.untested[:10])
        lines += ["", f"No test runs {names}."]
    if d.results:
        lines += ["", "Tests with another result:"]
        lines += [f"  {b} -> {a}  {t}" for t, b, a in d.results[:15]]
    for title, m, edges in (
        ("Calls that now happen", after, d.started),
        ("Calls that no longer happen", before, d.stopped),
    ):
        if edges:
            lines += ["", f"{title}:"]
            for n in edges[:12]:
                e = m.edges[n]
                lines.append(f"  {m.label(e.caller)} calls {m.label(e.callee)}")
            if len(edges) > 12:
                lines.append(f"  and {len(edges) - 12} more")
    if d.shifts:
        lines += ["", "The same call in the same test, going differently:"]
        for s in d.shifts[:10]:
            lines.append(f"  before  {example(before, s.before)}")
            lines.append(f"  after   {example(after, s.after)}")
            more = f" and {len(s.tests) - 1} more" if len(s.tests) > 1 else ""
            lines.append(f"          in {s.tests[0]}{more}")
        if len(d.shifts) > 10:
            lines.append(f"  and {len(d.shifts) - 10} more")
    if not (d.started or d.stopped or d.shifts or d.results):
        lines += ["", "No test can tell the difference."]
    if d.new_tests:
        lines += ["", f"{plural(len(d.new_tests), 'test')} can only run on the new code."]
    return "\n".join(lines)


def to_run(m: Map, a: changes.Affected) -> str:
    if not (a.functions or a.tests or a.new):
        return "Nothing has changed since the map was made."
    lines = [f"Changed: {', '.join(a.names[:8])}"] if a.names else []
    if len(a.names) > 8:
        lines[0] += f" and {len(a.names) - 8} more"
    lines.append(
        f"{len(a.tests):,} of {plural(len(m.tests), 'test')} can notice{':' if a.tests else '.'}"
    )
    lines += [f"  {t}" for t in a.tests[:40]]
    if len(a.tests) > 40:
        lines.append(f"  and {len(a.tests) - 40:,} more")
    if a.new:
        lines += ["New tests:", *(f"  {t}" for t in a.new[:20])]
    return "\n".join(lines)


def markdown(before: Map, after: Map, d: changes.Diff, since: str) -> str:
    """What changed, for a pull request or a job summary."""

    def code(text: str) -> str:
        return f"`{_cut(text, 160).replace('`', chr(39))}`"

    def part(title: str, lines: list[str], most: int = 15) -> list[str]:
        if not lines:
            return []
        more = [f"- and {len(lines) - most} more"] if len(lines) > most else []
        return [f"**{title}**", "", *(f"- {line}" for line in lines[:most]), *more, ""]

    def where(a: changes.Altered) -> str:
        m, i = (after, a.after) if a.after is not None else (before, a.before)
        assert i is not None
        runs = "" if a.after is None else f", {plural(reach.get(i, 0), 'test')}"
        return f"{code(m.label(i))} {a.how}{runs}"

    reach: dict[int, int] = {}
    for test in after.tests:
        for f in after.reach(test):
            reach[f] = reach.get(f, 0) + 1
    new = [after.edges[e] for e in d.started]
    gone = [before.edges[e] for e in d.stopped]
    lines = [f"### What this change did, since {code(since)}", ""]
    if not d.functions:
        return "\n".join([*lines, "No function has changed.", ""])
    lines += part("No test runs", [code(after.functions[i].name) for i in d.untested])
    lines += part("Tests with another result", [f"{b} → {a} {code(t)}" for t, b, a in d.results])
    lines += part(
        "The same call in the same test, going differently",
        [
            f"before {code(example(before, s.before))}<br>after {code(example(after, s.after))}"
            for s in d.shifts
        ],
        8,
    )
    lines += part("Calls that now happen", _arrows(after, new))
    lines += part("Calls that no longer happen", _arrows(before, gone))
    if not (d.results or d.shifts or new or gone):
        lines += ["No test can tell the difference.", ""]
    lines += part(plural(len(d.functions), "function") + " changed", [*map(where, d.functions)])
    return "\n".join(lines) + "\n"


def _arrows(m: Map, edges: list[Edge]) -> list[str]:
    return [f"`{m.label(e.caller)}` → `{m.label(e.callee)}`" for e in edges]
