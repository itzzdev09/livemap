"""Builds the demo pages from real runs of rich's and humanize's tests.

    python docs/build.py             # writes docs/site/index.html and change.html
    python docs/build.py --pictures  # also draws the README's pictures and film

Needs git and `pip install -e .[docs]`, and the pictures need Node 22 and Edge or Chrome.
The projects are cloned into docs/work, or the folder that LIVEMAP_WORK names. rich has a
test that fails in a folder with a space in its name.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from livemap.model import Map

DOCS = Path(__file__).resolve().parent
SITE, WORK = DOCS / "site", Path(os.environ.get("LIVEMAP_WORK", DOCS / "work"))
RICH = json.loads((DOCS.parent / "eval/repos.json").read_text())["repos"]["rich"]
# "Fix `intword()` rounding carry for very large numbers", and the commit before it.
FIX = "ca892b368a535a79cc5e2181d052245b94fd6652"
PLAYED = "tests/test_markup.py::test_markup_escape"
QUESTION = "wrap long lines"
BROWSERS = (
    "google-chrome",
    "chromium",
    "msedge",
    "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
)
LIVEMAP = [sys.executable, "-m", "livemap"]


def run(*command: str | Path, cwd: Path = DOCS) -> None:
    subprocess.run([str(part) for part in command], cwd=cwd, check=True)


def clone(name: str, repo: str, commit: str) -> Path:
    root = WORK / name
    if not root.exists():
        root.mkdir(parents=True)
        run("git", "init", "-q", cwd=root)
        # Two commits, to compare the last one with the one before it.
        run("git", "fetch", "-q", "--depth=2", f"https://github.com/{repo}", commit, cwd=root)
    run("git", "checkout", "-q", commit, cwd=root)
    shutil.rmtree(root / "livemap-out", ignore_errors=True)
    return root


def publish(root: Path, license: str, page: str) -> None:
    SITE.mkdir(exist_ok=True)
    shutil.copy(root / "livemap-out/livemap.html", SITE / page)
    # The page shows the project's code, so its license goes along.
    shutil.copy(root / license, SITE / f"{root.name}-LICENSE.txt")


def build_map() -> Map:
    root = clone("rich", RICH["repo"], RICH["commit"])
    shutil.copy(DOCS / "example_test.py", root / "tests/test_livemap_example.py")
    # Ends with 1, because the example fails.
    subprocess.run([*LIVEMAP, "run", "--", sys.executable, "-m", "pytest", "-q"], cwd=root)
    publish(root, "LICENSE", "index.html")
    return Map.load(root / "livemap-out/livemap.json")


def build_change() -> None:
    root = clone("humanize", "python-humanize/humanize", FIX)
    env = WORK / "humanize.env"
    python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.exists():
        run(sys.executable, "-m", "venv", env)
        run(python, "-m", "pip", "install", "-q", "-e", root, "pytest", "freezegun")
    tests = [python, "-m", "pytest", "-q", "--ignore=tests/test_benchmarks.py"]
    run(*LIVEMAP, "diff", "HEAD~1", "--", *tests, cwd=root)
    publish(root, "LICENCE", "change.html")


def draw(m: Map) -> None:
    from PIL import Image

    browser = next(filter(None, map(shutil.which, BROWSERS)), None)
    if browser is None:
        sys.exit("No Edge or Chrome found.")
    (played,) = (i for i, t in enumerate(m.tests) if t.id == PLAYED)
    path = f"#test/{played}"
    plan = {
        "pictures": [
            {"name": "map", "file": "index.html", "view": ""},
            {"name": "path", "file": "index.html", "view": f"{path}/9"},
            {"name": "why", "file": "index.html", "view": "#failing"},
            {"name": "change", "file": "change.html", "view": "#changes"},
        ],
        "question": QUESTION,
        "path": path,
        "steps": 17,
    }
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        (Path(folder) / "pictures.json").write_text(json.dumps(plan))
        run("node", DOCS / "pictures.mjs", browser, folder)
        listed = json.loads((Path(folder) / "frames.json").read_text())
        frames = [Image.open(Path(folder) / name).convert("RGB") for name, _ in listed]
        # Each frame stays until the next one was taken.
        times = [ms for _, ms in listed[1:]] + [2500]
        film = DOCS / "film.webp"
        rest = {"append_images": frames[1:], "duration": times, "loop": 0}
        frames[0].save(film, save_all=True, quality=60, method=2, **rest)
        print(f"{film.name}: {len(frames)} frames, {film.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--pictures", action="store_true")
    parser.add_argument("--only-pictures", action="store_true", help="of the pages already built")
    args = parser.parse_args()
    if args.only_pictures:
        draw(Map.load(WORK / "rich/livemap-out/livemap.json"))
    else:
        result = build_map()
        build_change()
        if args.pictures:
            draw(result)
