"""ChaosLLM between your app and its web tools: weather APIs, your own backend, a vector database.

Your app reads the tool's address from an environment variable. ChaosLLM sets that variable to itself, forwards
every call to the real address, and breaks some of them when a scenario says so. In a replay the recorded
replies are used, so the real tool is not called at all.
"""

from __future__ import annotations

import json
import os
import re
import socket
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlsplit

import httpx

from . import net
from ._version import __version__
from .faults import Ctx, Delay, Drop, ErrorReply, Fault, Hang
from .recording import Player, Recording
from .tool_faults import ChangeReply, Reply, is_search

_HOP_BY_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer",
               "transfer-encoding", "upgrade", "host", "content-length", "content-encoding", "accept-encoding"}


@dataclass
class Tool:
    """One web tool: the env var your app reads, and the real address behind it."""

    name: str  # e.g. WEATHER_URL
    kind: str = "tool"  # "tool", "search" or "mcp"
    origin: str = ""  # https://api.example.com ("" when only replayed)
    path: str = ""  # /v1: kept in the address your app gets

    @classmethod
    def parse(cls, spec: str, kind: str = "tool") -> Tool:
        """'WEATHER_URL=https://api.example.com/v1', or just 'WEATHER_URL' when that variable is already set."""
        name, sep, address = spec.partition("=")
        name = name.strip()
        flag = {"search": "--search", "mcp": "--mcp"}.get(kind, "--tool")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise ValueError(f"{flag} needs NAME=https://address, where NAME is the environment variable your app "
                             f"reads. Got {spec!r}")
        if not sep:
            address = os.environ.get(name, "")
            if not address:
                raise ValueError(f"{flag} {name}: that environment variable is not set here. Give the address too: "
                                 f"{flag} {name}=https://...")
        parts = urlsplit(address.strip())
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ValueError(f"{flag} {name}: the address must start with http:// or https://, got {address!r}")
        return cls(name, kind, f"{parts.scheme}://{parts.netloc}", parts.path.rstrip("/"))


@dataclass
class ToolRecord:
    tool: str
    started: float
    finished: float
    fault: str | None
    outcome: str  # "200", "503", "hang", "drop"...
    search: bool = False
    broken: bool = False  # answered, but with a changed reply
    retry_after: float | None = None


class ToolChaos:
    """All web tools of one run, one local address each. Use it with `with ToolChaos(tools, faults) as t:`."""

    def __init__(self, tools: list[Tool], faults: list[Fault] | None = None, *, player: Player | None = None,
                 recorder: Recording | None = None, timeout: float = 120.0):
        self.tools, self.faults = list(tools), list(faults or [])
        self.player, self.recorder, self.timeout = player, recorder, timeout
        self.records: list[ToolRecord] = []
        self._count = 0
        self._lock = threading.Lock()
        self._stopping = threading.Event()
        self._t0 = time.monotonic()
        self._servers: dict[str, ThreadingHTTPServer] = {}

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> ToolChaos:
        for tool in self.tools:
            handler = type("Handler", (_ToolHandler,), {"chaos": self, "tool": tool})
            server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
            server.daemon_threads = True
            threading.Thread(target=server.serve_forever, name=f"chaosllm-{tool.name}", daemon=True).start()
            self._servers[tool.name] = server
        return self

    def stop(self) -> None:
        self._stopping.set()
        for server in self._servers.values():
            server.shutdown()
            server.server_close()
        self._servers = {}

    def __enter__(self) -> ToolChaos:
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()

    def url(self, name: str) -> str:
        """The address your app must use instead of the real one."""
        tool = next(t for t in self.tools if t.name == name)
        return f"http://127.0.0.1:{self._servers[name].server_address[1]}{tool.path}"

    def env(self) -> dict[str, str]:
        return {t.name: self.url(t.name) for t in self.tools}

    # ------------------------------------------------------------------ one call
    def now(self) -> float:
        return round(time.monotonic() - self._t0, 4)

    def begin(self, tool: Tool, search: bool) -> tuple[ToolRecord, float, Any]:
        """Count the call and decide what happens to it: (record, delay, action or None).

        On a search service only the searches count. Creating the index has to work, or there is nothing to test.
        """
        counted = tool.kind == "tool" or search
        with self._lock:
            self._count += counted
            n = self._count
        ctx = Ctx(n=n, model=tool.name, body={"search": search}, stream=False, first_model=tool.name)
        fired = [f for f in self.faults if f.when(ctx)] if counted else []
        delay = sum(f.action.seconds for f in fired if isinstance(f.action, Delay))
        action = next((f.action for f in fired if not isinstance(f.action, Delay)), None)
        rec = ToolRecord(tool.name, self.now(), self.now(), ", ".join(f.name for f in fired) or None, "in_progress",
                         search=search, broken=isinstance(action, ChangeReply))
        with self._lock:
            self.records.append(rec)
        return rec, delay, action

    def finish(self, rec: ToolRecord, outcome: str, retry_after: float | None = None) -> None:
        with self._lock:
            rec.outcome, rec.finished, rec.retry_after = outcome, self.now(), retry_after

    def healthy(self, tool: Tool, method: str, path: str, query: str, headers: list[tuple[str, str]],
                body: bytes) -> tuple[Reply, list[tuple[str, str]]]:
        """The real (or recorded) reply and the headers to pass on."""
        if self.player is not None and not tool.origin:
            found = self.player.reply(tool.name, method, path, query, body)
            if found is None:
                message = f"ChaosLLM replay: {method} {path} was not in the recording. Record again."
                return Reply(502, "application/json", json.dumps({"error": message}).encode()), []
            return Reply(*found), []
        sent = [(k, v) for k, v in headers if k.lower() not in _HOP_BY_HOP]
        r = net.client().request(method, tool.origin + path + (f"?{query}" if query else ""), content=body or None,
                          headers=[*sent, ("Accept-Encoding", "identity")], timeout=self.timeout)
        ctype = r.headers.get("content-type", "application/octet-stream")
        if self.recorder is not None and r.status_code < 500:
            self.recorder.add_http(tool.name, method, path, query, body, r.status_code, ctype, r.content)
        here = f"http://127.0.0.1:{self._servers[tool.name].server_address[1]}"
        back = [(k, v.replace(tool.origin, here) if k.lower() == "location" else v)
                for k, v in r.headers.multi_items() if k.lower() not in _HOP_BY_HOP | {"content-type"}]
        return Reply(r.status_code, ctype, r.content), back

    # ------------------------------------------------------------------ numbers for the report
    def stats(self) -> dict[str, Any]:
        with self._lock:
            recs = sorted(self.records, key=lambda r: r.started)
        given = respected = 0
        for i, r in enumerate(recs):
            if r.retry_after is None:
                continue
            given += 1
            later = next((x for x in recs[i + 1:] if x.tool == r.tool), None)
            respected += later is None or later.started - r.finished >= r.retry_after * 0.8 - 0.05
        outcomes: dict[str, int] = {}
        for r in recs:
            outcomes[r.outcome] = outcomes.get(r.outcome, 0) + 1
        return {"tool_calls": len(recs), "searches": sum(r.search for r in recs),
                "faults_injected": sum(1 for r in recs if r.fault),
                "wasted": sum(1 for r in recs if r.broken or not r.outcome.startswith(("2", "3"))),
                "retry_after_given": given, "retry_after_respected": respected, "outcomes": outcomes,
                "tools": sorted({r.tool for r in recs}),
                "unreachable": sorted({r.tool for r in recs if r.outcome == "unreachable"})}


class _ToolHandler(BaseHTTPRequestHandler):
    """One call from the app to one tool. Subclassed per tool, which sets `chaos` and `tool`."""

    chaos: ToolChaos
    tool: Tool
    protocol_version = "HTTP/1.0"
    server_version = f"ChaosLLM/{__version__}"

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _call(self) -> None:
        path, _, query = self.path.partition("?")
        body = self._body()
        rec, delay, action = self.chaos.begin(
            self.tool, self.tool.kind == "search" and is_search(self.command, path, query))
        try:
            self._sleep(delay)
            if isinstance(action, Hang):
                self._sleep(action.seconds)
                self.chaos.finish(rec, "hang")
                self._drop()
            elif isinstance(action, Drop):
                self.chaos.finish(rec, "drop")
                self._drop()
            elif isinstance(action, ErrorReply):
                self.chaos.finish(rec, str(action.status), action.retry_after)
                raw = json.dumps({"error": action.message}).encode()
                self._send(Reply(action.status, "application/json", raw), list(action.headers().items()))
            else:
                self._pass_on(rec, action, path, query, body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            if rec.outcome == "in_progress":
                self.chaos.finish(rec, "client_closed")

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = _call  # noqa: N815

    def _pass_on(self, rec: ToolRecord, action: Any, path: str, query: str, body: bytes) -> None:
        try:
            reply, headers = self.chaos.healthy(self.tool, self.command, path, query, list(self.headers.items()), body)
        except httpx.HTTPError as e:
            self.chaos.finish(rec, "unreachable")
            message = f"ChaosLLM could not reach {self.tool.name} ({self.tool.origin}): {type(e).__name__}"
            self._send(Reply(502, "application/json", json.dumps({"error": message}).encode()), [])
            return
        if isinstance(action, ChangeReply):
            reply = action.fn(reply)
        self.chaos.finish(rec, str(reply.status))
        self._send(reply, headers)

    def _body(self) -> bytes:
        if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
            parts = []
            while size := int(self.rfile.readline().split(b";")[0].strip() or b"0", 16):
                parts.append(self.rfile.read(size))
                self.rfile.readline()
            self.rfile.readline()
            return b"".join(parts)
        return self.rfile.read(int(self.headers.get("Content-Length") or 0))

    def _send(self, reply: Reply, headers: list[tuple[str, str]]) -> None:
        self.send_response(reply.status)
        self.send_header("Content-Type", reply.ctype)
        self.send_header("Content-Length", str(len(reply.body)))
        for k, v in headers:
            if k.lower() not in ("date", "server"):  # already sent by send_response
                self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(reply.body)

    def _sleep(self, seconds: float) -> None:
        self.chaos._stopping.wait(seconds) if seconds else None

    def _drop(self) -> None:
        self.close_connection = True
        try:
            self.connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
