"""Runs the project's command with the recorder loaded."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from livemap import source

if TYPE_CHECKING:
    from livemap.live import Live

INJECT = Path(__file__).parent / "_inject"


def default_command(root: Path) -> list[str]:
    """pytest, in the project's own environment if it has one."""
    for folder in (".venv", "venv"):
        for python in ("Scripts/python.exe", "bin/python"):
            path = root / folder / python
            if path.exists():
                return [str(path), "-m", "pytest"]
    return ["python", "-m", "pytest"]


@dataclass
class Recording:
    code: int  # the command's exit code
    files: list[Path]
    folder: Path  # to delete afterwards


def run(
    root: Path,
    sources: list[Path],
    command: list[str],
    values: bool = True,
    skip: Iterable[str] = (),
    live: Live | None = None,
    old: bool = False,
) -> Recording:
    """Runs the command in `root`, without the tests in `skip`.

    `old` is for running old code: its folder has to win from an installed copy, and tests
    that can't even be loaded with it are expected.
    """
    folder = Path(tempfile.mkdtemp(prefix="livemap-"))
    env = dict(os.environ)
    env["LIVEMAP_OUT"] = str(folder)
    env["LIVEMAP_ROOT"] = str(root)
    env["LIVEMAP_SOURCES"] = os.pathsep.join(map(str, sources))
    env["LIVEMAP_TESTS"] = source.TESTS
    env["LIVEMAP_VALUES"] = str(int(values))
    if skip := list(skip):
        (folder / "skip").write_text("\n".join(skip), encoding="utf-8")
        env["LIVEMAP_SKIP"] = str(folder / "skip")
    if live is not None:
        env["LIVEMAP_LIVE"] = "1"
        live.folder = folder
    ahead = list(dict.fromkeys(str(s.parent) for s in sources)) if old else []
    paths = [str(INJECT), *ahead, env.get("PYTHONPATH")]
    env["PYTHONPATH"] = os.pathsep.join(filter(None, paths))
    env["PYTEST_PLUGINS"] = ",".join(filter(None, [env.get("PYTEST_PLUGINS"), "livemap_pytest"]))
    if old:
        options = [env.get("PYTEST_ADDOPTS"), "--continue-on-collection-errors"]
        env["PYTEST_ADDOPTS"] = " ".join(filter(None, options))
    silent = subprocess.DEVNULL if old else None
    program = shutil.which(command[0]) or command[0]
    try:
        code = subprocess.run(
            [program, *command[1:]], cwd=root, env=env, stdout=silent, stderr=silent
        ).returncode
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    finally:
        if live is not None:
            live.ended()
    return Recording(code, sorted(folder.glob("*.json")), folder)


def git(root: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if done.returncode:
        raise ValueError(f"git {args[0]} failed: {done.stderr.strip() or done.stdout.strip()}")
    return done.stdout


def old_code(root: Path, commit: str, sources: list[Path], into: Path) -> Path:
    """A copy of the project as it is, tests and all, with only the mapped code from a commit.

    So today's tests can run on yesterday's code. The project's own folder isn't touched.
    """
    clone = into / root.name
    clone.mkdir()
    kind = git(root, "rev-parse", "--show-object-format").strip()
    git(clone, "init", "-q", f"--object-format={kind}")
    # It borrows the project's own objects. Cloning would lose a commit that no branch has,
    # which is all there is on a build server.
    where = git(root, "rev-parse", "--path-format=absolute", "--git-path", "objects").strip()
    (clone / ".git/objects/info/alternates").write_bytes(f"{where}\n".encode())
    shallow = Path(where).with_name("shallow")
    if shallow.exists():
        shutil.copy(shallow, clone / ".git/shallow")
    git(clone, "-c", "advice.detachedHead=false", "checkout", "-q", commit)
    there = clone / git(root, "rev-parse", "--show-prefix").strip()
    inside = [s.resolve().relative_to(root.resolve()).as_posix() for s in sources]

    def listed(*args: str) -> list[str]:
        return [f for f in git(root, *args).split("\0") if f and "__pycache__" not in f]

    changed = listed("diff", "--name-only", "--relative", "--no-renames", "-z", commit)
    changed += listed("ls-files", "--others", "--exclude-standard", "-z")
    wanted = [f for f in changed if not _is_code(f, inside)]
    # Files that a build makes, such as _version.py or a compiled module, aren't in git.
    built = listed("ls-files", "--others", "--ignored", "--exclude-standard", "-z", "--", *inside)
    wanted += [f for f in built if not (there / f).exists()]
    for file in wanted:
        now, then = root / file, there / file
        if now.is_file():
            then.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(now, then)
        elif not now.exists():
            then.unlink(missing_ok=True)
    return there


def _is_code(file: str, sources: list[str]) -> bool:
    for folder in sources:
        if file == folder:
            return True
        if file.startswith(f"{folder}/"):
            return not re.search(source.TESTS, file.removeprefix(f"{folder}/"))
    return False
