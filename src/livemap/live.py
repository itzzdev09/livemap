"""Serves the page while the tests run, so that the web can grow as they do.

Only this computer can reach it, and only with the address that `livemap run --live`
opens: the first part of the path is a secret.
"""

from __future__ import annotations

import json
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from livemap import page
from livemap.build import Places
from livemap.model import Map

LINGER = 20  # seconds to wait at the end for a page that was watching
PAUSE = 0.12  # seconds between looks at the files


class Live:
    def __init__(self, root: Path, sources: list[Path], command: str) -> None:
        self._root = root
        self._places = Places(root, sources)
        files, functions = self._places.files, self._places.functions
        self._empty = Map(root.name, command, "", files, functions, [], [])
        self.folder: Path | None = None  # where the recorder writes
        self._events: list[dict[str, Any]] = []
        self._read: dict[Path, int] = {}
        self._known: dict[Path, tuple[list[Any], list[int]]] = {}
        self._edges: dict[tuple[int, int], int] = {}
        self._lock = threading.Lock()
        self._done = False
        self._final: tuple[int, bytes] | None = None
        self._ready = threading.Event()
        self._watched = self._seen_end = False
        self._secret = secrets.token_urlsafe(16)
        live = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                live._answer(self)

            def log_message(self, *_: object) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        self.address = f"http://127.0.0.1:{self._server.server_port}/{self._secret}/"

    def _answer(self, request: BaseHTTPRequestHandler) -> None:
        host = f"127.0.0.1:{self._server.server_port}"
        _, secret, *rest = [*request.path.split("/"), "", ""][:3]
        # Checking the host stops other websites from reading this through a renamed address.
        allowed = secrets.compare_digest(secret.encode(), self._secret.encode())
        if request.headers.get("Host") != host or not allowed:
            return _send(request, 404, "text/plain", b"Not here.")
        what, _, query = rest[0].partition("?")
        if what == "":
            self._watched = True
            body = page.render(self._empty, None, live=True).encode()
            return _send(request, 200, "text/html; charset=utf-8", body)
        if what == "events":
            start = query.removeprefix("from=")
            return self._news(request, int(start) if start.isdecimal() else 0)
        if what == "map":
            self._ready.wait()
            assert self._final is not None
            status, body = self._final
            _send(request, status, "application/json" if status == 200 else "text/plain", body)
            self._seen_end = True
            return None
        return _send(request, 404, "text/plain", b"Not here.")

    def _news(self, request: BaseHTTPRequestHandler, start: int) -> None:
        for _ in range(100):  # answers as soon as something happens, or after a while
            with self._lock:
                done = self._done  # before reading, or the last lines could be missed
                self._collect()
                events = self._events[start : start + 400]
                more = len(self._events) > start + 400
            if events or done:
                break
            time.sleep(PAUSE)
        news = {"events": events, "next": start + len(events), "done": done and not more}
        body = json.dumps(news, separators=(",", ":")).encode()
        _send(request, 200, "application/json", body)

    def _collect(self) -> None:
        if self.folder is None:
            return
        for path in sorted(self.folder.glob("*.jsonl")):
            with path.open("rb") as file:
                file.seek(self._read.get(path, 0))
                new = file.read()
            end = new.rfind(b"\n") + 1  # the last line may still be on its way
            self._read[path] = self._read.get(path, 0) + end
            for line in new[:end].splitlines():
                self._events.append(self._translate(path, json.loads(line)))

    def _translate(self, path: Path, line: dict[str, Any]) -> dict[str, Any]:
        """Numbers functions and calls the way the page does, whichever process they're from."""
        codes, edges = self._known.setdefault(path, ([], []))
        codes += line["codes"]
        added = []
        for caller, callee, via in line["edges"]:
            target = self._places.exact(codes[callee])
            origin = caller if caller < 0 else self._places.owner(codes[caller])
            if target is None or origin is None:
                edges.append(-1)
                continue
            if (origin, target) not in self._edges:
                self._edges[origin, target] = len(self._edges)
                added.append([origin, target, via])
            edges.append(self._edges[origin, target])
        calls = [edges[n] for n in line["calls"] if edges[n] >= 0]
        return {"edges": added, "test": line["test"], "status": line["status"], "calls": calls}

    def ended(self) -> None:
        """The tests are over. The map takes a moment more."""
        with self._lock:
            self._collect()
            self._done = True
            self.folder = None

    def finish(self, m: Map | None, root: Path | None, problem: str = "") -> None:
        """Hands over the map, and waits for a page that is watching to fetch it."""
        self._final = (200, page.pack(m, root).encode()) if m else (500, problem.encode())
        self._ready.set()
        for _ in range(LINGER * 10):
            if self._seen_end or not self._watched:
                break
            time.sleep(0.1)
        self._server.shutdown()
        self._server.server_close()


def _send(request: BaseHTTPRequestHandler, status: int, kind: str, body: bytes) -> None:
    try:
        request.send_response(status)
        for name, value in (
            ("Content-Type", kind),
            ("Content-Length", str(len(body))),
            ("Cache-Control", "no-store"),
            ("Referrer-Policy", "no-referrer"),
            ("X-Content-Type-Options", "nosniff"),
        ):
            request.send_header(name, value)
        request.end_headers()
        request.wfile.write(body)
    except ConnectionError:
        pass  # the page was closed
