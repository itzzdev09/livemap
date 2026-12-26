"""The `livemap` command."""

from __future__ import annotations

import argparse
import json
import shlex
import shutil
import sys
import webbrowser
from pathlib import Path

from livemap import __version__, graph, page, paths, runner, source
from livemap.build import NothingRecorded, build, tests_reaching
from livemap.model import Map, Test

OUT = "livemap-out"
FAILED = ("failed", "error")


class Stop(Exception):
    """Ends the command with a message."""


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")  # consoles that can't show every character
    args = _parser().parse_args(argv)
    try:
        result: int = args.do(args)
        return result
    except (Stop, NothingRecorded, ValueError) as stop:
        print(f"livemap: {stop}", file=sys.stderr)
        return 2


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="livemap", description="Map what a Python project really does when it runs."
    )
    parser.add_argument("--version", action="version", version=f"livemap {__version__}")
    commands = parser.add_subparsers(required=True, metavar="COMMAND")

    run = commands.add_parser("run", help="run the tests (or any command) and build the map")
    run.add_argument(
        "-s", "--source", action="append", type=Path, help="a package or file to map; repeatable"
    )
    run.add_argument("-o", "--out", type=Path, default=Path(OUT), help=f"default: {OUT}")
    run.add_argument("--no-code", action="store_true", help="leave source code out of the page")
    run.add_argument("--open", action="store_true", help="open the page when it's ready")
    run.add_argument("command", nargs=argparse.REMAINDER, help="default: python -m pytest")
    run.set_defaults(do=_run)

    tests = commands.add_parser("tests", help="list the tests that ran")
    tests.add_argument("text", nargs="?", default="", help="only ids containing this")
    tests.set_defaults(do=_tests)

    path = commands.add_parser("path", help="show what one test runs, in order")
    path.add_argument("test")
    path.set_defaults(do=_path)

    who = commands.add_parser("who", help="show what calls a function, and which tests reach it")
    who.add_argument("function", help="name, Class.name, file.py:name or file.py:line")
    who.set_defaults(do=_who)

    why = commands.add_parser("why", help="show where a test parts ways with a passing one")
    why.add_argument("test")
    why.add_argument("other", nargs="?", help="default: the closest passing test")
    why.set_defaults(do=_why)

    graphify = commands.add_parser("graphify", help="find real calls a graphify graph is missing")
    graphify.add_argument(
        "graph", nargs="?", type=Path, default=Path("graphify-out/graph.json"), help="graph.json"
    )
    graphify.add_argument("--write", action="store_true", help="add them (keeps a .bak copy)")
    graphify.set_defaults(do=_graphify)

    for command in (tests, path, who, why, graphify):
        command.add_argument("--from", dest="out", type=Path, default=Path(OUT), metavar="DIR")
    return parser


def _load(args: argparse.Namespace) -> Map:
    path = args.out / "livemap.json"
    if not path.exists():
        raise Stop(f"{path} doesn't exist. Run `livemap run` first.")
    return Map.load(path)


def _run(args: argparse.Namespace) -> int:
    root = Path.cwd()
    if args.source:
        sources = [s.resolve() for s in args.source]
        for given in sources:
            if not given.exists():
                raise Stop(f"{given} doesn't exist.")
            if not given.is_relative_to(root.resolve()):
                raise Stop(f"{given} is outside this folder. Run livemap from the project's root.")
    else:
        sources = source.find_sources(root)
        if not sources:
            raise Stop("no Python package found here. Say what to map with --source.")
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    command = command or runner.default_command(root)
    try:
        code, recordings, folder = runner.run(root, sources, command)
    except OSError as error:
        raise Stop(f"can't run {command[0]}: {error.strerror or error}") from None
    try:
        # The program's folder says something about this computer. The rest is the user's.
        shown = shlex.join([Path(command[0]).stem, *command[1:]])
        m = build(root, sources, recordings, shown)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / ".gitignore").write_text("*\n", encoding="utf-8")
    m.save(args.out / "livemap.json")
    html = args.out / "livemap.html"
    html.write_text(page.render(m, None if args.no_code else root), encoding="utf-8")
    print(f"\n{summary(m)}")
    for note in m.notes:
        print(f"Note: {note}")
    print(f"Map: {html}")
    failing = [t for t in m.tests if t.status in FAILED and t.calls]
    if failing:
        print(f"Try: livemap why {shlex.quote(failing[0].id)}")
    if args.open:
        webbrowser.open(html.resolve().as_uri())
    return code


def summary(m: Map) -> str:
    total = sum(1 for _ in m.real())
    ran = len(m.ran())
    text = f"{ran:,} of {total:,} functions ran"
    counts = sorted(len({m.edges[e].callee for e, _ in t.calls}) for t in m.tests if t.calls)
    if counts:
        middle = counts[len(counts) // 2]
        text += f", in {len(m.tests):,} tests. A typical test runs {middle:,}."
    else:
        text += "."
    return text


def _tests(args: argparse.Namespace) -> int:
    m = _load(args)
    found = paths.find_tests(m, args.text) if args.text else m.tests
    if not found:
        raise Stop(f"no test matches {args.text!r}.")
    for test in sorted(found, key=lambda t: t.status not in FAILED):
        functions = len({m.edges[e].callee for e, _ in test.calls})
        print(f"{test.status or '?':8} {functions:5,}  {test.id}")
    return 0


def _one_test(m: Map, text: str) -> Test:
    found = paths.find_tests(m, text)
    if not found:
        raise Stop(f"no test matches {text!r}. `livemap tests` lists them.")
    if len(found) > 1:
        shown = "\n  ".join(t.id for t in found[:10])
        more = f"\n  and {len(found) - 10} more" if len(found) > 10 else ""
        raise Stop(f"{len(found)} tests match {text!r}:\n  {shown}{more}")
    return found[0]


def _path(args: argparse.Namespace) -> int:
    m = _load(args)
    test = _one_test(m, args.test)
    print(f"{test.id} ({test.status})")
    if not test.calls:
        print("This test runs none of the mapped functions.")

    def show(steps: list[paths.Step], depth: int) -> None:
        for step in steps:
            times = f" x{step.count:,}" if step.count > 1 else ""
            via = f" via {step.via}" if step.via else ""
            name = m.functions[step.function].name
            print(f"{step.number:4} {'  ' * depth}{name}{times}{via}  {m.place(step.function)}")
            show(step.below, depth + 1)

    show(paths.tree(m, test), 0)
    _show_failure(m, test)
    return 0


def _show_failure(m: Map, test: Test) -> None:
    if test.failure is None:
        return
    first_line = test.failure.message.partition("\n")[0]
    print(f"Failed with {test.failure.type}: {first_line}")
    for file, line in test.failure.at[-3:]:
        print(f"  at {m.files[file]}:{line}")


def _who(args: argparse.Namespace) -> int:
    m = _load(args)
    found = paths.find_functions(m, args.function)
    if not found:
        raise Stop(f"no function matches {args.function!r}.")
    if len(found) > 8:
        places = "\n  ".join(f"{m.place(i)} {m.functions[i].name}" for i in found[:15])
        raise Stop(
            f"{len(found)} functions match {args.function!r}. Add a file or class:\n  {places}"
        )
    reach = tests_reaching(m)
    for index in found:
        f = m.functions[index]
        print(f"{f.name}  {m.place(index)}")
        if f.doc:
            print(f"  {f.doc.splitlines()[0]}")
        callers = [e for e in m.edges if e.callee == index]
        if not callers:
            print("  Never ran.\n")
            continue
        for title, edges, end in (
            ("Started by" if f.lazy else "Called by", callers, "caller"),
            ("Calls", [e for e in m.edges if e.caller == index], "callee"),
        ):
            for edge in sorted(edges, key=lambda e: -e.count)[:10]:
                other = getattr(edge, end)
                place = f"  {m.place(other)}" if other >= 0 else ""
                via = f" via {edge.via}" if edge.via else ""
                print(f"  {title} {m.label(other)} x{edge.count:,}{via}{place}")
            if len(edges) > 10:
                print(f"  {title} {len(edges) - 10} more")
        tests = [t for t in m.tests if any(m.edges[e].callee == index for e, _ in t.calls)]
        # The most focused tests say the most about one function.
        tests.sort(key=lambda t: len(t.calls))
        print(f"  Reached by {reach[index]:,} tests")
        for test in tests[:5]:
            print(f"    {test.id}")
        print()
    return 0


def _why(args: argparse.Namespace) -> int:
    m = _load(args)
    a = _one_test(m, args.test)
    if args.other:
        b = _one_test(m, args.other)
    else:
        closest = paths.closest_passing(m, a)
        if closest is None:
            raise Stop("no passing test runs any of the same code.")
        b = closest
    s = paths.split(m, a, b)

    def call(edge: int | None) -> str:
        if edge is None:
            return "makes no new calls"
        e = m.edges[edge]
        return f"{m.label(e.caller)} calls {m.label(e.callee)}  {m.place(e.callee)}"

    print(f"A  {a.id} ({a.status})")
    print(f"B  {b.id} ({b.status})\n")
    if s.last is None:
        print("They differ from the first call.")
    else:
        print(f"Same for the first {s.shared:,} new calls. The last one they share:")
        print(f"   {call(s.last)}")
    if s.next_a is None and s.next_b is None:
        print("Both make the same calls. The difference is in the values, not the path.")
    else:
        print("Then:")
        print(f"A  {call(s.next_a)}")
        print(f"B  {call(s.next_b)}")
    for name, only in (("A", s.only_a), ("B", s.only_b)):
        if only:
            names = ", ".join(m.functions[i].name for i in only[:8])
            more = f" and {len(only) - 8} more" if len(only) > 8 else ""
            print(f"Only {name} runs {names}{more}")
    if a.failure:
        print()
        _show_failure(m, a)
    return 0


def _graphify(args: argparse.Namespace) -> int:
    m = _load(args)
    if not args.graph.exists():
        raise Stop(f"{args.graph} doesn't exist. Run `graphify update .` first, or give its path.")
    text = args.graph.read_text(encoding="utf-8")
    data = json.loads(text)
    gap = graph.compare(m, data)
    total = len(gap.known) + len(gap.missing)
    if not total:
        raise Stop("none of the mapped functions are in that graph. Is it for this project?")
    share = 100 * len(gap.missing) / total
    print(f"{total:,} real calls between functions that the graph knows.")
    print(f"{len(gap.missing):,} of them ({share:.0f}%) are missing from the graph.")
    for number in sorted(gap.missing, key=lambda n: -m.edges[n].count)[:5]:
        e = m.edges[number]
        via = f" via {e.via}" if e.via else ""
        print(f"  {m.label(e.caller)} calls {m.label(e.callee)}{via} x{e.count:,}")
    if args.write:
        backup = args.graph.with_name(args.graph.name + ".bak")
        if not graph.has_ours(data):  # else the backup would be a copy with our calls in it
            backup.write_text(text, encoding="utf-8")
        graph.add_missing(m, data, gap)
        args.graph.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        print(f"Added them to {args.graph}. The graph without them is {backup.name}.")
    elif gap.missing:
        print("Add them with --write.")
    return 0
