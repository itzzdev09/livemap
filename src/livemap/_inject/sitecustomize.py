"""Starts the recorder in every Python process that `livemap run` launches.

`livemap run` puts this folder on PYTHONPATH. Python imports `sitecustomize` at
startup, before any of the project's code.
"""

import importlib.machinery
import importlib.util
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))


def _run_the_one_we_hide():
    """Some systems (Debian, for one) ship their own sitecustomize. Run that too."""
    paths = [os.path.abspath(p or os.curdir) for p in sys.path]
    # Only what comes after this one. Another that does the same would find this one again.
    after = sys.path[paths.index(_HERE) + 1 :] if _HERE in paths else []
    spec = importlib.machinery.PathFinder.find_spec("sitecustomize", after)
    if spec is not None and spec.loader is not None:
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)


try:
    _run_the_one_we_hide()
finally:
    if os.environ.get("LIVEMAP_OUT"):
        import livemap_recorder

        livemap_recorder.start()
