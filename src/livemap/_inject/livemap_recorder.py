"""Records which of the project's functions call which. Standard library only.

This file runs inside the project's own environment, so it must not import livemap.

It uses `sys.monitoring` (Python 3.12+). The first time a function outside the
project starts, its event is switched off for good, so library code runs at close
to full speed.
"""

import atexit
import json
import os
import sys
import threading

OUTSIDE = -1  # called by a library or the interpreter, with no project code above it
PROJECT = -2  # called by project code that isn't being mapped, normally a test

_MAX_FRAMES = 200
_CO_OPTIMIZED = 0x1  # set for functions, not for module and class bodies

_getframe = sys._getframe
_DISABLE = sys.monitoring.DISABLE if hasattr(sys, "monitoring") else None

_active = False
_out = ""
_root = ""
_sources: list = []
_file_kinds: dict = {}  # co_filename -> path relative to the root, OUTSIDE or PROJECT
_codes: list = []  # [relative path, first line, qualified name]
_kinds: dict = {}  # id(code) -> (code, index in _codes or OUTSIDE/PROJECT, is a function)
_edges: dict = {}  # (caller, callee) -> edge number
_edge_list: list = []  # [caller, callee, name of the library function in between or None]
_tests: dict = {}  # test id -> {"calls": {edge: count}, "status": ..., "error": ...}
_untested: dict = {}  # calls made while no test was running
_now: dict = _untested  # where calls are being counted
_elsewhere: dict = {}  # mapped package name -> installed copy that ran instead
_lost = 0
_problem = None
_tool = None


def _norm(path):
    return os.path.normcase(os.path.realpath(path))


def start():
    global _active, _out, _root, _tool, _problem
    _out = os.path.join(os.environ["LIVEMAP_OUT"], f"{os.getpid()}-{os.urandom(4).hex()}.json")
    _root = _norm(os.environ["LIVEMAP_ROOT"])
    sources = os.environ["LIVEMAP_SOURCES"].split(os.pathsep)
    _sources.extend(_norm(s) for s in sources)
    # Lets a src/ layout be imported without installing it. Last, so an install wins.
    for source in sources:
        parent = os.path.dirname(source)
        if parent not in sys.path:
            sys.path.append(parent)
    atexit.register(_finish)
    if sys.version_info < (3, 12):  # noqa: UP036 - this runs on the project's Python
        _problem = "needs Python 3.12 or later, but the command ran Python {}.{}".format(
            *sys.version_info[:2]
        )
        return
    monitoring = sys.monitoring
    _tool = next((i for i in (4, 3, 5, 2, 1, 0) if monitoring.get_tool(i) is None), None)
    if _tool is None:
        _problem = "every sys.monitoring slot is in use by another tool"
        return
    monitoring.use_tool_id(_tool, "livemap")
    monitoring.register_callback(_tool, monitoring.events.PY_START, _on_start)
    monitoring.set_events(_tool, monitoring.events.PY_START)
    if hasattr(os, "register_at_fork"):
        os.register_at_fork(after_in_child=_after_fork)
    _active = True


def _after_fork():
    """A forked child starts empty, so the parent's calls aren't counted twice."""
    global _out
    _out = os.path.join(os.path.dirname(_out), f"{os.getpid()}-{os.urandom(4).hex()}.json")
    _untested.clear()
    for test in _tests.values():
        test["calls"].clear()


def _file_kind(filename):
    if filename.startswith("<"):
        return OUTSIDE
    path = _norm(filename)
    for source in _sources:
        if path == source or path.startswith(source + os.sep):
            return os.path.relpath(os.path.realpath(filename), _real_root()).replace(os.sep, "/")
    if "site-packages" in path:
        for source in _sources:
            name = os.path.basename(source)
            if f"{os.sep}site-packages{os.sep}{name}{os.sep}" in path:
                _elsewhere[name] = path.partition(f"{os.sep}{name}{os.sep}")[0]
        return OUTSIDE
    return PROJECT if path.startswith(_root + os.sep) else OUTSIDE


def _real_root():
    return os.path.realpath(os.environ["LIVEMAP_ROOT"])


def _kind(code):
    """(index in _codes or OUTSIDE/PROJECT, whether calls to it are worth recording)"""
    known = _kinds.get(id(code))
    if known is not None:
        return known[1], known[2]
    filename = code.co_filename
    if filename.startswith("<"):
        return OUTSIDE, False  # exec'd code; not kept, or a loop of exec would leak
    kind = _file_kinds.get(filename)
    if kind is None:
        kind = _file_kinds[filename] = _file_kind(filename)
    function = False
    if isinstance(kind, str):
        _codes.append([kind, code.co_firstlineno, code.co_qualname])
        kind = len(_codes) - 1
        function = bool(code.co_flags & _CO_OPTIMIZED) and not code.co_name.startswith("<")
    # Holding the code object keeps its id from being reused.
    _kinds[id(code)] = (code, kind, function)
    return kind, function


def _on_start(code, _offset):
    # The hot path: runs on every call of a mapped function.
    global _lost
    try:
        known = _kinds.get(id(code))
        me, function = _kind(code) if known is None else (known[1], known[2])
        if not function:
            return _DISABLE
        frame = _getframe(1).f_back
        caller = OUTSIDE
        nearest = between = None
        frames = 0
        while frame is not None and frames < _MAX_FRAMES:
            above = frame.f_code
            known = _kinds.get(id(above))
            kind = _kind(above)[0] if known is None else known[1]
            if kind != OUTSIDE:
                caller = kind
                break
            between = frame
            if nearest is None:
                nearest = frame
            frame = frame.f_back
            frames += 1
        edge = _edges.get((caller, me))
        if edge is None:
            edge = len(_edge_list)
            # Between two of the project's functions, name what the caller called.
            # With no project code above, name what called this function.
            _edge_list.append([caller, me, _name(nearest if caller == OUTSIDE else between)])
            _edges[caller, me] = edge
        elif between is None:
            _edge_list[edge][2] = None  # seen as a direct call, which says more
        _now[edge] = _now.get(edge, 0) + 1
    except RecursionError:
        _lost += 1
    except Exception as error:
        # An error here would surface inside the project's code. Stop recording instead.
        _stop(f"stopped early: {type(error).__name__}: {error}")
    return None


def _name(frame):
    if frame is None:
        return None
    return f"{frame.f_globals.get('__name__', '?')}.{frame.f_code.co_qualname}"


def begin(test):
    """Counts calls towards this test. False if a test is already running."""
    global _now
    if _now is not _untested:
        return False  # a test that runs pytest itself
    _now = _tests.setdefault(test, {"calls": {}, "status": None, "error": None})["calls"]
    return True


def end():
    global _now
    _now = _untested


def result(test, status, error):
    if _now is not _untested:
        return
    entry = _tests.setdefault(test, {"calls": {}, "status": None, "error": None})
    entry["status"] = status
    if error is not None:
        name, message, where = error
        inside = [[_file_kinds.get(p) or _file_kind(p), line] for p, line in where]
        entry["error"] = [name, message, [w for w in inside if isinstance(w[0], str)]]


def _stop(problem=None):
    global _active, _problem
    if _active:
        _active = False
        sys.monitoring.set_events(_tool, 0)
        sys.monitoring.free_tool_id(_tool)
    if problem is not None:
        _problem = problem


_saving = threading.Lock()


def _finish():
    _stop()
    save()


def save():
    """Writes what has been recorded so far. Later calls replace the file."""
    if not _codes and not _tests and not _problem and not _elsewhere:
        return  # a helper process that ran none of the project's code
    with _saving:
        data = {
            "python": "{}.{}.{}".format(*sys.version_info[:3]),
            "problem": _problem,
            "lost": _lost,
            "elsewhere": _elsewhere,
            "codes": _codes,
            "edges": _edge_list,
            "untested": list(_untested.items()),
            "tests": [
                [test, t["status"], t["error"], list(t["calls"].items())]
                for test, t in list(_tests.items())
            ],
        }
        temporary = _out + ".part"
        with open(temporary, "w", encoding="utf-8") as file:
            json.dump(data, file, separators=(",", ":"))
        os.replace(temporary, _out)
