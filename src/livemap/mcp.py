"""Lets a coding agent ask the map questions, over the Model Context Protocol.

One JSON message per line on standard input and output. Every tool only reads.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TextIO

from livemap import __version__, answers, changes
from livemap.model import Map

VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
LONGEST = 24_000  # characters in one answer
ABOUT = """\
livemap has recorded what this Python project's tests really ran: which function called which, \
with what values, in which test. Answers are facts from that recording, not guesses from \
reading the code. Start with `overview` in a project that's new to you, or with `find` if you \
know what you're after. After an edit, `affected` lists the tests that can notice it. The \
recording is as old as the last `livemap run`. Run that in a terminal to refresh it."""


@dataclass
class Tool:
    about: str
    parameters: dict[str, str]  # name -> what it is; one ending in "?" can be left out
    answer: Callable[[Map, Path, dict[str, str]], str]


TOOLS = {
    "overview": Tool(
        "How much of the project ran, and a tour: a few tests that together show most of it, "
        "with their code, real values, and the functions each one adds.",
        {},
        lambda m, root, _: f"{answers.summary(m)}\n\n{answers.guide(m, root, 8)}",
    ),
    "find": Tool(
        "Find the functions that do something, from plain words. Uses the code and also which "
        "tests ran what, so it can find a function whose own name doesn't say it.",
        {"question": 'What it does, such as "wrap long lines"'},
        lambda m, root, a: answers.find(m, root, a["question"], 12),
    ),
    "function": Tool(
        "What a function was really given and returned, what calls it, what it calls, and the "
        "tests that reach it. Includes calls made through libraries, which searching can't see.",
        {"name": "name, Class.name, file.py:name or file.py:line"},
        lambda m, _, a: answers.who(m, a["name"]),
    ),
    "test_path": Tool(
        "Every function that one test runs, in order, with the values of each first call.",
        {"test": "The test's id, or enough of it to tell it apart"},
        lambda m, _, a: answers.path(m, a["test"]),
    ),
    "tests": Tool(
        "List the recorded tests, with their results and how many functions each one runs.",
        {"text?": "Only tests whose id contains this"},
        lambda m, _, a: answers.tests(m, a.get("text", ""), 200),
    ),
    "why": Tool(
        "Why tests fail: the functions most likely to hold the bug. For one test, also where it "
        "leaves the path of the closest test that passes.",
        {"test?": "One failing test; all of them if left out", "other?": "A test to compare with"},
        lambda m, _, a: answers.why(m, a.get("test", ""), a.get("other", "")),
    ),
    "affected": Tool(
        "The tests that can notice the edits made since the map was recorded. Run "
        "`livemap affected --run` in a terminal to run just those.",
        {},
        lambda m, root, _: answers.to_run(m, changes.affected(m, root)),
    ),
}


def serve(
    out: Path, root: Path, incoming: TextIO | None = None, outgoing: TextIO | None = None
) -> None:
    if incoming is None or outgoing is None:
        for stream in (sys.stdin, sys.stdout):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", newline="\n")
        incoming, outgoing = sys.stdin, sys.stdout
    maps = _Maps(out / "livemap.json")
    for line in incoming:
        if not line.strip():
            continue
        reply = _reply(line, maps, root)
        if reply is not None:
            outgoing.write(json.dumps({"jsonrpc": "2.0", **reply}) + "\n")
            outgoing.flush()


class _Maps:
    """The map, read again whenever a new run has replaced it."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._read: tuple[int, Map] | None = None

    def get(self) -> Map:
        if not self._path.exists():
            raise answers.NoAnswer("there is no map yet. Run `livemap run` in a terminal first.")
        when = self._path.stat().st_mtime_ns
        if self._read is None or self._read[0] != when:
            self._read = (when, Map.load(self._path))
        return self._read[1]


def _reply(line: str, maps: _Maps, root: Path) -> dict[str, Any] | None:
    try:
        message = json.loads(line)
    except ValueError:
        return {"id": None, "error": {"code": -32700, "message": "not JSON"}}
    if not isinstance(message, dict) or "method" not in message:
        return {"id": None, "error": {"code": -32600, "message": "not a request"}}
    if "id" not in message:
        return None  # a notification
    given = message.get("params") or {}
    try:
        return {"id": message["id"], "result": _result(message["method"], given, maps, root)}
    except _Unknown as unknown:
        return {"id": message["id"], "error": {"code": unknown.code, "message": str(unknown)}}


class _Unknown(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


def _result(method: str, given: dict[str, Any], maps: _Maps, root: Path) -> dict[str, Any]:
    if method == "initialize":
        asked = given.get("protocolVersion")
        return {
            "protocolVersion": asked if asked in VERSIONS else VERSIONS[0],
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "livemap", "version": __version__},
            "instructions": ABOUT,
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [_describe(name, tool) for name, tool in TOOLS.items()]}
    if method == "tools/call":
        return _call(given, maps, root)
    raise _Unknown(-32601, f"unknown method {method}")


def _describe(name: str, tool: Tool) -> dict[str, Any]:
    return {
        "name": name,
        "description": tool.about,
        "inputSchema": {
            "type": "object",
            "properties": {
                p.removesuffix("?"): {"type": "string", "description": about}
                for p, about in tool.parameters.items()
            },
            "required": [p for p in tool.parameters if not p.endswith("?")],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    }


def _call(given: dict[str, Any], maps: _Maps, root: Path) -> dict[str, Any]:
    tool = TOOLS.get(str(given.get("name")))
    if tool is None:
        raise _Unknown(-32602, f"unknown tool {given.get('name')}")
    arguments = given.get("arguments") or {}
    missing = [p for p in tool.parameters if not p.endswith("?") and not arguments.get(p)]
    failed = True
    if missing:
        text = f"{missing[0]} is missing: {tool.parameters[missing[0]]}"
    else:
        try:
            text = tool.answer(maps.get(), root, {k: str(v) for k, v in arguments.items()})
            failed = False
        except (answers.NoAnswer, ValueError) as error:
            text = str(error)
        except Exception as error:  # one bad question shouldn't end the server
            text = f"livemap failed: {type(error).__name__}: {error}"
    if len(text) > LONGEST:
        text = text[:LONGEST].rpartition("\n")[0] + "\n(cut here: ask about something narrower)"
    return {"content": [{"type": "text", "text": text}], "isError": failed}
