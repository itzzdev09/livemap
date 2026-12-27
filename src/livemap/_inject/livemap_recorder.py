"""Records which of the project's functions call which. Standard library only.

This file runs inside the project's own environment, so it must not import livemap.

It uses `sys.monitoring` (Python 3.12+). The first time a function outside the
project starts, its event is switched off for good, so library code runs at close
to full speed.

Calls are counted every time. What went in and came out is described only the first
time a test makes a call, which is enough to show what a function does.
"""

import atexit
import gc
import json
import os
import re
import sys
import threading
import time

from livemap_values import describe

OUTSIDE = -1  # called by a library or the interpreter, with no project code above it
PROJECT = -2  # called by project code that isn't being mapped, normally a test

_MAX_FRAMES = 200
_CO_OPTIMIZED = 0x1  # set for functions, not for module and class bodies
_CO_VARARGS, _CO_VARKEYWORDS, _CO_COROUTINE, _CO_ASYNC_GENERATOR = 0x4, 0x8, 0x80, 0x200
_MAX_EXAMPLES = 300  # different ones per function
_MAX_PER_TEST = 400
_MAX_OWN = 3000  # the same, for calls that a test makes itself
_MAX_DIRECT = 30  # calls from a test itself to the same function
_MAX_PARAMETERS = 8
_IDLE = 50  # returns in a row that nothing waited for, before a function's are ignored

_getframe = sys._getframe
_DISABLE = sys.monitoring.DISABLE if hasattr(sys, "monitoring") else None

_active = False
_out = ""
_root = ""
_sources: list = []
_tests: object = None  # says whether a path inside a source is a test
_file_kinds: dict = {}  # co_filename -> path relative to the root, OUTSIDE or PROJECT
_codes: list = []  # [relative path, first line, qualified name]
# id(code) -> [code, index in _codes or OUTSIDE/PROJECT, is a function, {direct caller: edge
# number}, how many returns in a row nothing waited for or None while they're ignored]
_kinds: dict = {}
_edges: dict = {}  # (caller, callee) -> edge number
_edge_list: list = []  # [caller, callee, name of the library function in between or None]
_results: dict = {}  # test id -> {"calls": {edge: count}, "examples": {edge: example}, ...}
_fixtures: dict = {}  # fixture -> {"calls": ..., "examples": ...}, from setting up and tearing down
_untested: dict = {}  # calls made outside both, such as on import
_untested_examples: dict = {}  # edge -> the example of its first call
_now: dict = _untested  # where calls are being counted
_now_examples: dict = _untested_examples
_values = True
_examples: dict = {}  # (function, ((parameter, value), ...), outcome, result) -> number
_kept: dict = {}  # function -> how many different examples it has
_open: dict = {}  # id of a running frame -> [where its example goes, edge, function, arguments]
_parameters: dict = {}  # function -> ((name to show, name), ...)
_live = None  # the file that `livemap run --live` reads while this runs
_told = [0, 0, 0.0]  # how many codes and edges it has been told about, and when
_fresh: list = []  # edges seen for the first time outside a test, not told yet
_elsewhere: dict = {}  # mapped package name -> installed copy that ran instead
_lost = 0
_problem = None
_tool = None
_exits = 0  # the events for a function's return and yield


def _norm(path):
    return os.path.normcase(os.path.realpath(path))


def start():
    global _active, _out, _root, _tool, _problem, _values, _live, _tests, _exits
    if _out:
        return  # livemap runs inside livemap, so this process has two startup files
    _out = os.path.join(os.environ["LIVEMAP_OUT"], f"{os.getpid()}-{os.urandom(4).hex()}.json")
    _root = _norm(os.environ["LIVEMAP_ROOT"])
    _values = os.environ.get("LIVEMAP_VALUES") != "0"
    if os.environ.get("LIVEMAP_TESTS"):
        _tests = re.compile(os.environ["LIVEMAP_TESTS"]).search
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
    if os.environ.get("LIVEMAP_LIVE"):
        _live = _out + "l"
    events = monitoring.events
    monitoring.use_tool_id(_tool, "livemap")
    monitoring.register_callback(_tool, events.PY_START, _on_start)
    wanted = events.PY_START
    if _values:
        monitoring.register_callback(_tool, events.PY_RETURN, _on_return)
        monitoring.register_callback(_tool, events.PY_YIELD, _on_yield)
        monitoring.register_callback(_tool, events.PY_UNWIND, _on_unwind)
        wanted |= events.PY_UNWIND
        _exits = events.PY_RETURN | events.PY_YIELD
    monitoring.set_events(_tool, wanted)
    if hasattr(os, "register_at_fork"):
        os.register_at_fork(after_in_child=_after_fork)
    _active = True


def _after_fork():
    """A forked child starts empty, so the parent's calls aren't counted twice."""
    global _out, _live
    _out = os.path.join(os.path.dirname(_out), f"{os.getpid()}-{os.urandom(4).hex()}.json")
    if _live:
        _live = _out + "l"
        _told[:] = [0, 0, 0.0]
    _untested.clear()
    _untested_examples.clear()
    _open.clear()
    for entry in (*_results.values(), *_fixtures.values()):
        entry["calls"].clear()
        entry["examples"].clear()


def _file_kind(filename):
    if filename.startswith("<"):
        return OUTSIDE
    path = _norm(filename)
    for source in _sources:
        if path == source or path.startswith(source + os.sep):
            if _tests and path != source and _tests(path[len(source) + 1 :].replace(os.sep, "/")):
                return PROJECT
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
    _kinds[id(code)] = [code, kind, function, {}, None]
    return kind, function


def _on_start(code, _offset):
    # The hot path: runs on every call of a mapped function.
    global _lost
    try:
        known = _kinds.get(id(code))
        if not (_kind(code)[1] if known is None else known[2]):
            return _DISABLE
        if known is None:
            known = _kinds[id(code)]
        else:
            # Nearly every call is a direct one that this test made before.
            try:
                above = _kinds.get(id(_getframe(2).f_code))
            except ValueError:
                above = None  # called from C, such as the first function of a thread
            if above is not None:
                caller = above[1]
                edge = known[3].get(caller)
                count = _now.get(edge)
                if count is not None and (caller != PROJECT or count >= _MAX_DIRECT):
                    _now[edge] = count + 1
                    return None
        me = known[1]
        mine = _getframe(1)
        _open.pop(id(mine), None)  # left by an earlier frame at the same address
        frame = mine.f_back
        caller = OUTSIDE
        nearest = between = None
        frames = 0
        while frame is not None and frames < _MAX_FRAMES:
            above = frame.f_code
            seen = _kinds.get(id(above))
            kind = _kind(above)[0] if seen is None else seen[1]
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
            if _live and _now is _untested:
                _fresh.append(edge)
                if time.monotonic() - _told[2] > 0.1:
                    _tell(None, None, _fresh)
        if between is None and caller != OUTSIDE:
            _edge_list[edge][2] = None  # seen as a direct call, which says more
            # Async ones can be dropped while they wait, which leaves something to clean up.
            if not code.co_flags & (_CO_COROUTINE | _CO_ASYNC_GENERATOR):
                known[3][caller] = edge
        count = _now.get(edge)
        if count is not None:
            _now[edge] = count + 1
            # What a test calls itself is what it is about, so more of that is kept.
            if caller != PROJECT or count >= _MAX_DIRECT:
                return None
            edge = (edge, count)
        else:
            _now[edge] = 1
        most = _MAX_OWN if caller == PROJECT else _MAX_EXAMPLES
        if _values and len(_now_examples) < _MAX_PER_TEST and _kept.get(me, 0) < most:
            if known[4] is None:
                sys.monitoring.set_local_events(_tool, code, _exits)
            known[4] = 0
            _open[id(mine)] = [_now_examples, edge, me, _arguments(mine, code, me)]
    except RecursionError:
        _lost += 1
    except Exception as error:
        # An error here would surface inside the project's code. Stop recording instead.
        _stop(f"stopped early: {type(error).__name__}: {error}")
    return None


def _arguments(frame, code, me):
    wanted = _parameters.get(me)
    if wanted is None:
        names, flags = code.co_varnames, code.co_flags
        fixed = code.co_argcount
        rest = fixed + code.co_kwonlyargcount
        extra = rest + bool(flags & _CO_VARARGS)
        wanted = [(n, n) for n in names[:fixed]]
        wanted += [("*" + n, n) for n in names[rest:extra]]
        wanted += [(n, n) for n in names[fixed:rest]]
        if flags & _CO_VARKEYWORDS:
            wanted.append(("**" + names[extra], names[extra]))
        _parameters[me] = wanted = tuple(wanted[:_MAX_PARAMETERS])
    values = frame.f_locals
    found = tuple(
        (shown, describe(values[name], name))
        for shown, name in wanted
        if name in values and (shown[0] != "*" or values[name])
    )
    if type(values) is dict:
        values.clear()  # Python 3.12 makes a copy, which would keep the arguments alive
    return found


def _on_return(code, _offset, value):
    _came_out(code, "returned", value)


def _on_yield(code, _offset, value):
    if code.co_flags & _CO_COROUTINE:
        return _DISABLE  # only its event loop sees these
    if code.co_flags & _CO_ASYNC_GENERATOR:
        if type(value).__name__ != "async_generator_wrapped_value":
            return None  # an `await` in it, which only its event loop sees
        value = gc.get_referents(value)[0]
    _came_out(code, "yielded", value)
    return None


def _on_unwind(code, _offset, error):
    if _open:
        _came_out(code, "raised", error)


def _came_out(code, outcome, value):
    try:
        known = _kinds.get(id(code))
        if known is None or known[4] is None:
            return
        waiting = _open.pop(id(_getframe(2)), None)
        if waiting is not None:
            if waiting[2] == known[1]:
                _keep(waiting, outcome, describe(value))
            return
        known[4] += 1
        if known[4] >= _IDLE:
            known[4] = 0
            if all(waiting[2] != known[1] for waiting in list(_open.values())):
                known[4] = None
                sys.monitoring.set_local_events(_tool, code, 0)
    except RecursionError:
        pass
    except Exception as error:
        _stop(f"stopped early: {type(error).__name__}: {error}")


def _keep(waiting, outcome, result):
    into, edge, me, arguments = waiting
    example = (me, arguments, outcome, result)
    number = _examples.get(example)
    if number is None:
        number = _examples[example] = len(_examples)
        _kept[me] = _kept.get(me, 0) + 1
    into[edge] = number


def _keep_unfinished(into):
    """Functions still running have no result yet, but what went in is known."""
    for key, waiting in list(_open.items()):
        if waiting[0] is into:
            _open.pop(key, None)
            _keep(waiting, "", "")


def _name(frame):
    if frame is None:
        return None
    return f"{frame.f_globals.get('__name__', '?')}.{frame.f_code.co_qualname}"


def begin(test):
    """Counts calls towards this test. False if a test is already running."""
    global _now, _now_examples
    if _now is not _untested:
        return False  # a test that runs pytest itself
    entry = _results.setdefault(test, _new())
    _now, _now_examples = entry["calls"], entry["examples"]
    return True


def _new():
    return {"calls": {}, "examples": {}, "status": None, "error": None, "fixtures": ()}


def begin_fixture(name):
    """Counts calls towards a fixture until end_fixture gets back what this returns."""
    global _now, _now_examples
    before = _now, _now_examples
    entry = _fixtures.setdefault(name, {"calls": {}, "examples": {}})
    _now, _now_examples = entry["calls"], entry["examples"]
    return before


def end_fixture(before):
    global _now, _now_examples
    _keep_unfinished(_now_examples)
    _now, _now_examples = before


def end():
    global _now, _now_examples
    _keep_unfinished(_now_examples)
    _now, _now_examples = _untested, _untested_examples


def result(test, status, error, fixtures=()):
    if _now is not _untested:
        return
    entry = _results.setdefault(test, _new())
    entry["status"] = status
    entry["fixtures"] = fixtures
    if error is not None:
        name, message, where = error
        inside = [[_file_kinds.get(p) or _file_kind(p), line] for p, line in where]
        entry["error"] = [name, message, [w for w in inside if isinstance(w[0], str)]]
    if _live:
        _tell(test, status, entry["calls"])


def _tell(test, status, calls):
    """Appends what just happened for the page to draw. Codes and edges are sent once."""
    line = {
        "codes": _codes[_told[0] :],
        "edges": _edge_list[_told[1] :],
        "test": test,
        "status": status,
        "calls": list(calls),
    }
    _told[:] = [len(_codes), len(_edge_list), time.monotonic()]
    if test is None:
        _fresh.clear()
    try:
        with open(_live, "a", encoding="utf-8") as file:
            file.write(json.dumps(line, separators=(",", ":")) + "\n")
    except OSError:
        pass  # the page misses a beat, and the map is still complete


def _stop(problem=None):
    global _active, _problem
    if _active:
        _active = False
        sys.monitoring.set_events(_tool, 0)
        for known in list(_kinds.values()):
            if known[4] is not None:
                sys.monitoring.set_local_events(_tool, known[0], 0)
        sys.monitoring.free_tool_id(_tool)
    if problem is not None:
        _problem = problem


_saving = threading.Lock()


def _finish():
    _stop()
    save()


def save():
    """Writes what has been recorded so far. Later calls replace the file."""
    if not _codes and not _results and not _problem and not _elsewhere:
        return  # a helper process that ran none of the project's code
    if _live and _fresh:
        _tell(None, None, _fresh)
    with _saving:
        _keep_unfinished(_untested_examples)
        fixtures = {name: number for number, name in enumerate(_fixtures)}
        data = {
            "python": "{}.{}.{}".format(*sys.version_info[:3]),
            "problem": _problem,
            "lost": _lost,
            "elsewhere": _elsewhere,
            "codes": _codes,
            "edges": _edge_list,
            "examples": list(_examples),
            "untested": _with_examples(_untested, _untested_examples),
            "fixtures": [
                [name, _with_examples(f["calls"], f["examples"])] for name, f in _fixtures.items()
            ],
            "tests": [
                [
                    test,
                    t["status"],
                    t["error"],
                    _with_examples(t["calls"], t["examples"]),
                    [fixtures[name] for name in t["fixtures"] if name in fixtures],
                    _again(t["examples"]),
                ]
                for test, t in list(_results.items())
            ],
        }
        temporary = _out + ".part"
        with open(temporary, "w", encoding="utf-8") as file:
            json.dump(data, file, separators=(",", ":"))
        os.replace(temporary, _out)


def _with_examples(calls, examples):
    return [[edge, count, examples.get(edge, -1)] for edge, count in list(calls.items())]


def _again(examples):
    """The later calls that a test made itself: [edge, example]."""
    return [[key[0], n] for key, n in list(examples.items()) if type(key) is tuple]
