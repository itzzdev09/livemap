"""Builds the demo page from a real run of rich's tests.

    python docs/build.py             # writes docs/site/index.html
    python docs/build.py --pictures  # also draws the README's pictures, with Edge or Chrome

Needs git and `pip install -e .[docs]`. The commit is the one pinned in eval/repos.json.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from livemap import paths
from livemap.model import Map

DOCS = Path(__file__).resolve().parent
SITE = DOCS / "site"
CLONE = DOCS / "work/rich"
RICH = json.loads((DOCS.parent / "eval/repos.json").read_text())["repos"]["rich"]
EXAMPLE = "::test_typo_in_a_color"
PLAYED = "test_console.py::test_status"
BROWSERS = (
    "google-chrome",
    "chromium",
    "msedge",
    "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
)


def git(*args: str) -> None:
    subprocess.run(["git", *args], check=True)


def build() -> Map:
    if not CLONE.exists():
        git("clone", "-q", f"https://github.com/{RICH['repo']}", str(CLONE))
    git("-C", str(CLONE), "checkout", "-q", RICH["commit"])
    shutil.copy(DOCS / "example_test.py", CLONE / "tests/test_livemap_example.py")
    out = CLONE / "livemap-out"
    shutil.rmtree(out, ignore_errors=True)
    # Exits with 1, because the example fails.
    livemap = [sys.executable, "-m", "livemap", "run", "--"]
    subprocess.run([*livemap, sys.executable, "-m", "pytest", "-q"], cwd=CLONE)
    SITE.mkdir(exist_ok=True)
    shutil.copy(out / "livemap.html", SITE / "index.html")
    # The page shows rich's code, so its license goes along.
    shutil.copy(CLONE / "LICENSE", SITE / "rich-LICENSE.txt")
    return Map.load(out / "livemap.json")


def pictures(m: Map) -> None:
    browser = next(filter(None, map(shutil.which, BROWSERS)), None)
    if browser is None:
        sys.exit("No Edge or Chrome found.")
    (path_test,) = (t for t in m.tests if t.id.endswith(PLAYED))
    (failed,) = (t for t in m.tests if t.id.endswith(EXAMPLE))
    passing = paths.closest_passing(m, failed)
    assert passing is not None
    for name, view in {
        "map": "",
        "path": f"#test/{m.tests.index(path_test)}/15",
        "why": f"#compare/{m.tests.index(failed)}/{m.tests.index(passing)}",
    }.items():
        picture = DOCS / f"{name}.png"
        picture.unlink(missing_ok=True)
        # A fresh profile, or an Edge that is still closing would take the job and drop it.
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
            draw(browser, profile, picture, (SITE / "index.html").as_uri() + view)


def draw(browser: str, profile: str, picture: Path, address: str) -> None:
    process = subprocess.Popen(
        [
            browser,
            "--headless",
            "--disable-gpu",
            "--hide-scrollbars",
            "--no-first-run",
            "--force-device-scale-factor=1.5",
            "--force-dark-mode",
            "--window-size=1280,760",
            f"--user-data-dir={profile}",
            "--virtual-time-budget=6000",
            f"--screenshot={picture}",
            address,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(180):  # Edge can stay open after it has saved the picture
        time.sleep(0.5)
        if process.poll() is not None or picture.exists():
            break
    time.sleep(1)
    if os.name == "nt":
        stop = ["taskkill", "/T", "/F", "/PID", str(process.pid)]
        subprocess.run(stop, capture_output=True)
    elif process.poll() is None:
        process.kill()
    if not picture.exists():
        sys.exit(f"The browser didn't draw {picture.name}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pictures", action="store_true")
    args = parser.parse_args()
    result = build()
    if args.pictures:
        pictures(result)
