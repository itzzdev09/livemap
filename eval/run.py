"""Measures livemap on real projects, at the commits pinned in repos.json.

    python -m eval.run           # everything; needs git and uv
    python -m eval.run rich      # only some
    python -m eval.run --speed   # what recording costs

For each project: clone, install in its own environment, run its tests under livemap,
build a graphify graph of the same commit from the code alone, and compare the two.
Results go to eval/results/. A project that can't be measured is recorded as such.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from livemap import graph
from livemap.model import Map

HERE = Path(__file__).parent
WORK = Path(os.environ.get("LIVEMAP_WORK", HERE / "work"))
RESULTS = HERE / "results"
PLAN = json.loads((HERE / "repos.json").read_text())
LIVEMAP = [sys.executable, "-m", "livemap", "run", "--no-code", "--"]
LIMIT = 170  # seconds for one project's tests under livemap
PYTEST = ["-m", "pytest", "-q", "-p", "no:cacheprovider", "-o", "addopts="]
# On one core each, because laptops mix fast and slow ones.
TIMED = """
import ctypes, os, sys, time, pytest
core = int(sys.argv.pop(1))
if os.name == "nt":
    windows = ctypes.windll.kernel32
    windows.GetCurrentProcess.restype = ctypes.c_void_p
    mask = ctypes.c_size_t(1 << core)
    assert windows.SetProcessAffinityMask(ctypes.c_void_p(windows.GetCurrentProcess()), mask)
elif hasattr(os, "sched_setaffinity"):
    os.sched_setaffinity(0, {core})
code = pytest.main(sys.argv[1:])
print("processor time:", round(time.process_time(), 2))
sys.exit(code)
"""
SPEED = ["boltons", "jmespath.py", "rich", "sqlparse"]
BIN = "Scripts" if os.name == "nt" else "bin"


def sh(*args: str | Path, cwd: Path | None = None, limit: int = 300) -> str:
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "VIRTUAL_ENV")}
    env |= {"PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    process = subprocess.Popen(
        [str(a) for a in args], cwd=cwd, env=env, text=True, encoding="utf-8", errors="replace",
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        start_new_session=os.name != "nt",
    )  # fmt: skip
    try:
        return process.communicate(timeout=limit)[0]
    except subprocess.TimeoutExpired:
        # Its children too: they hold the output open, so waiting would never end.
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True)
        else:
            os.killpg(process.pid, signal.SIGKILL)
        process.communicate()
        raise


def python_in(env: Path) -> Path:
    return env / BIN / "python"


def prepare(name: str, plan: dict[str, Any] | None = None) -> tuple[Path, Path]:
    """The project at its pinned commit, and the Python to test it with."""
    plan = plan or PLAN["repos"][name]
    slug, commit, extras = plan["repo"], plan["commit"], plan["install"]
    root, env = WORK / name / plan.get("folder", ""), WORK / f"{name}.env"
    if not (root / ".git").exists():
        root.mkdir(parents=True, exist_ok=True)
        sh("git", "init", "-q", cwd=root)
        sh("git", "remote", "add", "origin", f"https://github.com/{slug}", cwd=root)
    if sh("git", "rev-parse", "HEAD", cwd=root).split()[:1] != [commit]:
        sh("git", "fetch", "-q", "--depth=1", "origin", commit, cwd=root)
        sh("git", "checkout", "-q", "FETCH_HEAD", cwd=root)
    if not env.exists():
        sh("uv", "venv", "-q", "--python", "3.12", env)
        out = sh("uv", "pip", "install", "-q", "--python", env, "-e", root, "pytest", *extras)
        if "error" in out.lower():
            raise RuntimeError(f"install failed: {out.strip()[-300:]}")
    return root, python_in(env)


def tests_of(name: str, root: Path, python: Path) -> list[str | Path]:
    folder = next((t for t in ("tests", "test") if (root / t).is_dir()), ".")
    return [python, *PYTEST, *PLAN["repos"][name].get("pytest", []), folder]


def outcome(out: str) -> dict[str, int]:
    """The counts in pytest's last line, such as 3 failed, 40 passed."""
    lines = [line for line in out.splitlines() if re.search(r"\bin [\d.]+s", line)]
    found = re.findall(r"(\d+) (failed|passed|skipped|errors?)", lines[-1] if lines else "")
    return {word.rstrip("s"): int(n) for n, word in found}


def kind(m: Map, edge: int) -> str:
    f = m.functions[m.edges[edge].callee]
    last = f.name.rpartition(".")[2]
    return "special" if last.startswith("__") and last.endswith("__") else f.kind


def measure(name: str) -> dict[str, Any]:
    alone = True
    try:
        root, python = prepare(name)
        command = tests_of(name, root, python)
        without = outcome(sh(*command, cwd=root, limit=LIMIT))
        alone = False
        out = sh(*LIVEMAP, *command, cwd=root, limit=LIMIT)
        if not without.get("passed"):
            return {"error": f"its tests don't run: {out.strip()[-300:]}"}
        saved = root / "livemap-out/livemap.json"
        if not saved.exists():
            return {"error": out.strip()[-300:]}
        m = Map.load(saved)
        # Code only, so no model is involved and the result can be repeated.
        built = WORK / f"{name}.graph"
        made = sh(
            python_in(WORK / "graphify.env").with_name("graphify"), "extract", ".",
            "--code-only", "--no-cluster", "--force", "--out", built, cwd=root,
        )  # fmt: skip
        found = built / "graphify-out/graph.json"
        if not found.exists():
            return {"error": made.strip()[-300:]}
        gap = graph.compare(m, json.loads(found.read_text(encoding="utf-8")))
    except subprocess.TimeoutExpired:
        how = "without" if alone else "with"
        return {"error": f"left out: tests take over {LIMIT} seconds {how} livemap"}
    except (RuntimeError, ValueError, OSError) as error:
        return {"error": str(error)}
    sizes = sorted(len({m.edges[e].callee for e, _ in t.calls}) for t in m.tests if t.calls)
    status = [t.status for t in m.tests]
    return {
        "functions": sum(1 for _ in m.real()),
        "ran": len(m.ran()),
        "tests": len(m.tests),
        "failed": status.count("failed"),
        "same_results": outcome(out) == without,
        "functions_per_test": sizes[len(sizes) // 2] if sizes else 0,
        "calls_known": len(gap.known),
        "calls_missing": len(gap.missing),
        "calls_unmatched": len(gap.unmatched),
        "missing_kinds": dict(Counter(kind(m, n) for n in gap.missing).most_common()),
    }


def speed(name: str, core: int) -> dict[str, Any]:
    """Processor time, because the time on the clock depends on what else is running."""
    root, python = prepare(name)
    pytest, folder = tests_of(name, root, python)[3:-1], tests_of(name, root, python)[-1]
    command = [python, "-c", TIMED, str(core), *pytest, folder]
    plain, recorded = [], []
    for _ in range(3):
        for times, before in ((plain, []), (recorded, LIVEMAP)):
            found = re.search(r"processor time: ([\d.]+)", sh(*before, *command, cwd=root))
            assert found, f"{name} didn't finish"
            times.append(float(found[1]))
    return {"plain": min(plain), "recorded": min(recorded), "all": [plain, recorded]}


def save(name: str, data: Any) -> None:
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / name).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("names", nargs="*")
    parser.add_argument("--speed", action="store_true")
    args = parser.parse_args()
    if args.speed:
        names = args.names or SPEED
        with ThreadPoolExecutor(4) as pool:
            # Every other one, because a core often counts as two.
            times = pool.map(speed, names, range(0, 2 * len(names), 2))
            results = dict(zip(names, times, strict=True))
        print(*results.items(), sep="\n")
        save("speed.json", results)
        return
    env = WORK / "graphify.env"
    if not env.exists():
        sh("uv", "venv", "-q", "--python", "3.12", env)
        sh("uv", "pip", "install", "-q", "--python", env, f"graphifyy=={PLAN['graphify']}")
    names = args.names or list(PLAN["repos"])
    started = time.time()
    path = RESULTS / "projects.json"
    results = json.loads(path.read_text()) if args.names and path.exists() else {}
    with ThreadPoolExecutor(min(6, (os.cpu_count() or 2) // 2 or 1)) as pool:
        for name, result in zip(names, pool.map(measure, names), strict=True):
            results[name] = result
            print(name, result, flush=True)
    save("projects.json", dict(sorted(results.items())))
    print(f"{time.time() - started:.0f} seconds")


if __name__ == "__main__":
    main()
