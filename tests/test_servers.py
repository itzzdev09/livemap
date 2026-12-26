"""The page that grows while tests run, and the server that agents ask."""

from __future__ import annotations

import http.client
import io
import json
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from livemap import mcp
from livemap.model import Map
from tests.conftest import PROJECT
from tests.test_page import data_of

Make = Callable[..., Path]


def get(address: str, path: str = "", host: str | None = None) -> tuple[int, bytes]:
    where, _, secret = address.removeprefix("http://").partition("/")
    connection = http.client.HTTPConnection(where, timeout=30)
    connection.request("GET", f"/{secret}{path}", headers={"Host": host or where})
    answer = connection.getresponse()
    return answer.status, answer.read()


def test_the_live_page_ends_up_with_the_same_calls(make: Make) -> None:
    root = make(PROJECT)
    command = [sys.executable, "-m", "livemap", "run", "--live", "--", sys.executable, "-m"]
    env_free = subprocess.Popen(
        [*command, "pytest", "-q"], stdout=subprocess.PIPE, text=True, encoding="utf-8",
        env={**__import__("os").environ, "BROWSER": f"{sys.executable} -c pass %s"},
    )  # fmt: skip
    assert env_free.stdout is not None
    try:
        address = ""
        for line in env_free.stdout:
            if found := re.search(r"http://127\.0\.0\.1:\d+/[\w-]+/", line):
                address = found[0]
                break
        assert address
        status, page = get(address)
        assert status == 200
        functions = data_of(page.decode())["functions"]
        assert get(address, host="evil.example")[0] == 404  # another site, renamed
        assert get(address[:-2] + "x/")[0] == 404  # not the secret
        assert get(address, "../livemap.json")[0] == 404

        seen: set[tuple[int, int]] = set()
        tests: dict[str, str] = {}
        start, done = 0, False
        while not done:
            status, body = get(address, f"events?from={start}")
            news = json.loads(body)
            start, done = news["next"], news["done"]
            for event in news["events"]:
                seen |= {(a, b) for a, b, _ in event["edges"]}
                if event["test"]:
                    tests[event["test"]] = event["status"]
        status, body = get(address, "map")
        assert status == 200 and json.loads(body)["functions"] == functions
    finally:
        env_free.stdout.read()
        assert env_free.wait(30) == 1  # what pytest itself ends with: one test fails
    m = Map.load(root / "livemap-out/livemap.json")
    assert seen == {(e.caller, e.callee) for e in m.edges}
    assert tests == {t.id: t.status for t in m.tests}


def ask(out: Path, *messages: Any) -> list[dict[str, Any]]:
    lines = [m if isinstance(m, str) else json.dumps({"jsonrpc": "2.0", **m}) for m in messages]
    answers = io.StringIO()
    mcp.serve(out, out.parent, io.StringIO("\n".join(lines) + "\n"), answers)
    return [json.loads(line) for line in answers.getvalue().splitlines()]


def call(tool: str, **arguments: str) -> dict[str, Any]:
    params = {"name": tool, "arguments": arguments}
    return {"id": tool, "method": "tools/call", "params": params}


def test_agents_can_ask(shop: Map, shop_root: Path) -> None:
    hello = {"protocolVersion": "2025-06-18", "capabilities": {}}
    first, listed, *answers = ask(
        shop_root / "livemap-out",
        {"id": 1, "method": "initialize", "params": hello},
        {"method": "notifications/initialized"},
        {"id": 2, "method": "tools/list"},
        call("overview"),
        call("function", name="Cart.size"),
        call("test_path", test="test_checkout"),
        call("why"),
        call("find", question="cart size"),
        call("tests", text="shout"),
        call("affected"),
    )
    assert first["result"]["protocolVersion"] == "2025-06-18"
    tools = {t["name"]: t for t in listed["result"]["tools"]}
    assert set(tools) == {a["id"] for a in answers}
    assert all(t["annotations"]["readOnlyHint"] for t in tools.values())
    said = {a["id"]: a["result"]["content"][0]["text"] for a in answers}
    assert not any(a["result"]["isError"] for a in answers)
    assert "16 of 19 functions ran" in said["overview"]
    assert "Called by Cart.checkout" in said["function"]
    assert "Cart(items=['1', '2'])" in said["test_path"]
    assert "ValueError: empty cart" in said["why"]
    assert said["find"].startswith("Cart.size")
    assert "test_shout" in said["tests"]
    assert "Nothing has changed" in said["affected"]


def test_bad_questions_get_answers_too(shop: Map, shop_root: Path, tmp_path: Path) -> None:
    out = shop_root / "livemap-out"
    broken, unknown, tool, missing, nothing, ping = ask(
        out,
        "{not json",
        {"id": 1, "method": "nope"},
        call("nope"),
        call("function"),
        call("function", name="nope"),
        {"id": 2, "method": "ping"},
    )
    assert broken["error"]["code"] == -32700
    assert unknown["error"]["code"] == -32601
    assert tool["error"]["code"] == -32602
    assert missing["result"]["isError"] and "name is missing" in missing["result"]["content"][0]["text"]  # noqa: E501  # fmt: skip
    assert nothing["result"]["isError"]
    assert ping["result"] == {}
    (no_map,) = ask(tmp_path / "livemap-out", call("overview"))
    assert no_map["result"]["isError"] and "livemap run" in no_map["result"]["content"][0]["text"]


@pytest.mark.parametrize("text", ["{}", '{"format": 1}', "[]", "{"])
def test_maps_from_other_versions(tmp_path: Path, text: str) -> None:
    (tmp_path / "livemap.json").write_text(text)
    with pytest.raises(ValueError):
        Map.load(tmp_path / "livemap.json")
