"""The `livemap` command."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shlex
import shutil
import sys
import tempfile
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from livemap import __version__, answers, changes, graph, page, runner, source
from livemap.build import NothingRecorded, build
from livemap.live import Live
from livemap.mcp import serve
from livemap.model import Map
from livemap.suspects import FAILED

OUT = "livemap-out"


class Stop(Exception):
    """Ends the command with a message."""


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")  # consoles that can't show every character
    argv = sys.argv[1:] if argv is None else argv
    # Only `run` can tell its own options from the command's without a "--".
    end = argv.index("--") if "--" in argv and argv[0] != "run" else len(argv)
    args = _parser().parse_args(argv[:end])
    if argv[end + 1 :]:
        if args.do is not _diff:
            print(f"livemap: `{argv[0]}` doesn't run a command", file=sys.stderr)
            return 2
        args.command = argv[end + 1 :]
    try:
        result: int = args.do(args)
        sys.stdout.flush()
        return result
    except BrokenPipeError:  # such as `livemap find … | head`
        sys.stdout = open(os.devnull, "w")  # noqa: SIM115, so that Python can flush it on exit
        return 0
    except (Stop, answers.NoAnswer, NothingRecorded, ValueError) as stop:
        print(f"livemap: {stop}", file=sys.stderr)
        return 2


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="livemap", description="Map what a Python project really does when it runs."
    )
    parser.add_argument("--version", action="version", version=f"livemap {__version__}")
    commands = parser.add_subparsers(required=True, metavar="COMMAND")

    run = commands.add_parser("run", help="run the tests (or any command) and build the map")
    run.add_argument("--live", action="store_true", help="watch the web grow while it runs")
    run.add_argument("--no-code", action="store_true", help="leave code and values off the page")
    run.set_defaults(do=_run)

    tour = commands.add_parser("tour", help="a few tests that show most of the project, in order")
    tour.add_argument("-n", type=int, default=12, metavar="STOPS", help="default: 12")
    tour.set_defaults(do=_answer(lambda m, args: answers.guide(m, Path.cwd(), args.n)))

    find = commands.add_parser("find", help="find the functions that something is about")
    find.add_argument("words", nargs="+", help='such as: find "wrap long lines"')
    find.set_defaults(do=_answer(lambda m, a: answers.find(m, Path.cwd(), " ".join(a.words))))

    who = commands.add_parser("who", help="show a function: values, callers, calls and tests")
    who.add_argument("function", help="name, Class.name, file.py:name or file.py:line")
    who.set_defaults(do=_answer(lambda m, args: answers.who(m, args.function)))

    path = commands.add_parser("path", help="show what one test runs, in order")
    path.add_argument("test")
    path.set_defaults(do=_answer(lambda m, args: answers.path(m, args.test)))

    tests = commands.add_parser("tests", help="list the tests that ran")
    tests.add_argument("text", nargs="?", default="", help="only ids containing this")
    tests.set_defaults(do=_answer(lambda m, args: answers.tests(m, args.text)))

    why = commands.add_parser("why", help="show what failing tests point to")
    why.add_argument("test", nargs="?", default="", help="default: all that failed")
    why.add_argument("other", nargs="?", default="", help="default: the closest passing test")
    why.set_defaults(do=_answer(lambda m, args: answers.why(m, args.test, args.other)))

    diff = commands.add_parser(
        "diff",
        help="show what a change to the code did",
        epilog='The command to run can follow a "--". By default it\'s that of the last run.',
    )
    diff.add_argument(
        "base", nargs="?", help="a commit or branch; default: where this branch began"
    )
    diff.add_argument("--markdown", type=Path, metavar="FILE", help="also add it to this file")
    diff.set_defaults(do=_diff)

    affected = commands.add_parser("affected", help="list the tests that your edits can break")
    affected.add_argument("--run", action="store_true", help="run them, and update the map")
    affected.set_defaults(do=_affected)

    mcp = commands.add_parser("mcp", help="answer a coding agent's questions about the map")
    mcp.set_defaults(do=_mcp)

    graphify = commands.add_parser("graphify", help="find real calls a graphify graph is missing")
    graphify.add_argument(
        "graph", nargs="?", type=Path, default=Path("graphify-out/graph.json"), help="graph.json"
    )
    graphify.add_argument("--write", action="store_true", help="add them (keeps a .bak copy)")
    graphify.set_defaults(do=_graphify)

    for command in (run, diff):
        command.add_argument("--open", action="store_true", help="open the page when it's ready")
        command.add_argument(
            "-s",
            "--source",
            action="append",
            type=Path,
            help="a package or file to map; repeatable",
        )
        command.add_argument("--no-values", action="store_true", help="don't record any values")
    for command in (run, diff, tour, find, tests, path, who, why, affected, mcp, graphify):
        command.add_argument(
            "-o", "--out", "--from", type=Path, default=Path(OUT), metavar="DIR",
            help=f"where the map is; default: {OUT}",
        )  # fmt: skip
    # The rest of the line, options and all, is the command to run.
    run.add_argument("command", nargs=argparse.REMAINDER, help="default: python -m pytest")
    return parser


def _answer(
    answer: Callable[[Map, argparse.Namespace], str],
) -> Callable[[argparse.Namespace], int]:
    def do(args: argparse.Namespace) -> int:
        print(answer(_load(args), args))
        return 0

    return do


def _load(args: argparse.Namespace) -> Map:
    path = args.out / "livemap.json"
    if not path.exists():
        raise Stop(f"{path} doesn't exist. Run `livemap run` first.")
    return Map.load(path)


@dataclass
class Plan:
    """What to run and what to map, kept so that later commands can do the same again."""

    command: list[str]
    sources: list[Path]
    values: bool = True

    @property
    def shown(self) -> str:
        # The program's folder says something about this computer. The rest is the user's.
        return shlex.join([Path(self.command[0]).stem, *self.command[1:]])

    def save(self, out: Path) -> None:
        data = {
            "command": self.command,
            "sources": [*map(str, self.sources)],
            "values": self.values,
        }
        (out / "last-run.json").write_text(json.dumps(data), encoding="utf-8")

    @classmethod
    def load(cls, out: Path) -> Plan | None:
        try:
            data = json.loads((out / "last-run.json").read_text(encoding="utf-8"))
            return cls(data["command"], [Path(s) for s in data["sources"]], data["values"])
        except (OSError, ValueError, KeyError):
            return None


def _plan(args: argparse.Namespace, root: Path, again: bool = False) -> Plan:
    given = getattr(args, "command", [])
    command = given[1:] if given[:1] == ["--"] else given
    last = Plan.load(args.out) if again else None
    if last and not command and not getattr(args, "source", None):
        return last
    if getattr(args, "source", None):
        sources = [s.resolve() for s in args.source]
        for path in sources:
            if not path.exists():
                raise Stop(f"{path} doesn't exist.")
            if not path.is_relative_to(root.resolve()):
                raise Stop(f"{path} is outside this folder. Run livemap from the project's root.")
    else:
        sources = last.sources if last else source.find_sources(root)
        if not sources:
            raise Stop("no Python package found here. Say what to map with --source.")
    return Plan(
        command or runner.default_command(root), sources, not getattr(args, "no_values", False)
    )


def _record(
    root: Path,
    plan: Plan,
    skip: list[str] | None = None,
    live: Live | None = None,
    old: bool = False,
) -> tuple[int, Map]:
    try:
        done = runner.run(root, plan.sources, plan.command, plan.values, skip or (), live, old)
    except OSError as error:
        raise Stop(f"can't run {plan.command[0]}: {error.strerror or error}") from None
    try:
        return done.code, build(root, plan.sources, done.files, plan.shown)
    finally:
        shutil.rmtree(done.folder, ignore_errors=True)


def _save(
    m: Map,
    plan: Plan,
    args: argparse.Namespace,
    changed: tuple[Map, changes.Diff, str] | None = None,
) -> Path:
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / ".gitignore").write_text("*\n", encoding="utf-8")
    m.save(args.out / "livemap.json")
    plan.save(args.out)
    html: Path = args.out / "livemap.html"
    root = None if getattr(args, "no_code", False) else Path.cwd()
    html.write_text(page.render(m, root, changed), encoding="utf-8")
    return html


def _run(args: argparse.Namespace) -> int:
    root = Path.cwd()
    plan = _plan(args, root)
    live = Live(root, plan.sources, plan.shown) if args.live else None
    if live:
        print(f"Watch it at {live.address}", flush=True)
        webbrowser.open(live.address)
    try:
        code, m = _record(root, plan, live=live)
    except (Stop, NothingRecorded) as stop:
        if live:
            live.finish(None, None, str(stop))
        raise
    html = _save(m, plan, args)
    _report(m, html)
    if live:
        live.finish(m, None if args.no_code else root)
    elif args.open:
        webbrowser.open(html.resolve().as_uri())
    return code


def _report(m: Map, html: Path) -> None:
    print(f"\n{answers.summary(m)}")
    for note in m.notes:
        print(f"Note: {note}")
    print(f"Map: {html}")
    if any(t.status in FAILED for t in m.tests):
        print("Try: livemap why")
    elif m.tested:
        print("Try: livemap tour")


def _affected(args: argparse.Namespace) -> int:
    root = Path.cwd()
    m = _load(args)
    if not m.tested:
        raise Stop("the map has no tests. Run `livemap run` without a command first.")
    found = changes.affected(m, root)
    print(answers.to_run(m, found))
    if not args.run or not (found.functions or found.tests or found.new):
        return 0
    plan = _plan(args, root, again=True)
    # Whatever failed before may pass now, even if this can't tell why.
    wanted = {*found.tests, *(t.id for t in m.tests if t.status in FAILED)}
    skip = [t.id for t in m.tests if t.id not in wanted]
    print(flush=True)
    if not wanted and not found.new:
        return 0
    code, part = _record(root, plan, skip)
    m = changes.merge(m, part)
    _report(m, _save(m, plan, args))
    return code


def _diff(args: argparse.Namespace) -> int:
    root = Path.cwd()
    plan = _plan(args, root, again=True)
    base = args.base or _where_it_began(root)
    commit = runner.git(root, "rev-parse", "--verify", f"{base}^{{commit}}").strip()
    code, after = 0, None
    if (args.out / "livemap.json").exists() and plan == Plan.load(args.out):
        try:
            after = Map.load(args.out / "livemap.json")
            now = changes.affected(after, root)
            if now.functions or now.tests or now.new:
                after = None
        except ValueError:
            after = None  # made by another version
    if after is None:
        print("Running the tests on the code as it is now.", flush=True)
        code, after = _record(root, plan)
        _save(after, plan, args)
    # Good until the commit, the tests or the command are others.
    key = hashlib.sha1(repr((after.test_code, after.sources, plan.command)).encode()).hexdigest()
    saved = args.out / f"before-{commit[:12]}-{key[:8]}.json"
    if saved.exists():
        before = Map.load(saved)
    else:
        print(f"\nRunning the same tests on the code of {base}, in a copy.", flush=True)
        with tempfile.TemporaryDirectory(prefix="livemap-", ignore_cleanup_errors=True) as folder:
            before = _record_old(root, plan, commit, Path(folder), after)
        for earlier in args.out.glob("before-*.json"):
            earlier.unlink()
        before.save(saved)
    d = changes.diff(before, after)
    since = commit[:8] if commit.startswith(base) else base
    print(f"\n{answers.what_changed(before, after, d, since)}")
    html = _save(after, plan, args, (before, d, since))
    print(f"\nMap: {html}")
    if args.markdown:
        with args.markdown.open("a", encoding="utf-8") as file:
            file.write(answers.markdown(before, after, d, since))
    if args.open:
        webbrowser.open(html.resolve().as_uri())
    return code


def _record_old(root: Path, plan: Plan, commit: str, folder: Path, now: Map) -> Map:
    there = runner.old_code(root, commit, plan.sources, folder)
    sources = [there / s.resolve().relative_to(root.resolve()) for s in plan.sources]
    sources = [s for s in sources if s.exists()]
    if not sources:
        raise Stop("none of the mapped code existed at that commit.")
    program = Path(plan.command[0])
    if (root / program).exists() and len(program.parts) > 1:
        program = (root / program).absolute()  # without following links, or a venv is lost
    old = Plan([str(program), *plan.command[1:]], sources, plan.values)
    _, before = _record(there, old, old=True)
    # A test file that uses something new can't load. Its own old version still can.
    missing = {t.id.partition("::")[0] for t in now.tests}
    missing -= {t.id.partition("::")[0] for t in before.tests}
    for file in list(missing):
        try:
            text = runner.git(there, "show", f"{commit}:./{file}")
            (there / file).write_text(text, encoding="utf-8")
        except ValueError:
            missing.remove(file)  # it's new
    if missing:
        try:
            _, part = _record(there, old, [t.id for t in before.tests], old=True)
        except NothingRecorded:
            return before
        before = changes.merge(before, part)
    return before


def _where_it_began(root: Path) -> str:
    """The commit that this branch left the main one at, or the one before the last."""
    changed = runner.git(root, "status", "--porcelain", "--untracked-files=no").strip()
    head = runner.git(root, "rev-parse", "HEAD").strip()
    for main in ("origin/HEAD", "origin/main", "origin/master", "main", "master"):
        try:
            began = runner.git(root, "merge-base", "HEAD", main).strip()
        except ValueError:
            continue
        if began != head:
            return began
    return "HEAD" if changed else "HEAD~1"


def _mcp(args: argparse.Namespace) -> int:
    serve(args.out, Path.cwd())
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
