"""Runs the project's command with the recorder loaded."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

INJECT = Path(__file__).parent / "_inject"


def default_command(root: Path) -> list[str]:
    """pytest, in the project's own environment if it has one."""
    for folder in (".venv", "venv"):
        for python in ("Scripts/python.exe", "bin/python"):
            path = root / folder / python
            if path.exists():
                return [str(path), "-m", "pytest"]
    return ["python", "-m", "pytest"]


def run(root: Path, sources: list[Path], command: list[str]) -> tuple[int, list[Path], Path]:
    """Returns the command's exit code, the recordings, and the folder to delete after."""
    folder = Path(tempfile.mkdtemp(prefix="livemap-"))
    env = dict(os.environ)
    env["LIVEMAP_OUT"] = str(folder)
    env["LIVEMAP_ROOT"] = str(root)
    env["LIVEMAP_SOURCES"] = os.pathsep.join(map(str, sources))
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(INJECT), env.get("PYTHONPATH")]))
    env["PYTEST_PLUGINS"] = ",".join(filter(None, [env.get("PYTEST_PLUGINS"), "livemap_pytest"]))
    program = shutil.which(command[0]) or command[0]
    try:
        code = subprocess.run([program, *command[1:]], cwd=root, env=env).returncode
    except OSError:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return code, sorted(folder.glob("*.json")), folder
