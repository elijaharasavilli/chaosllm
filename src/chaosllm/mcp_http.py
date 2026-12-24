"""MCP chaos for servers behind a web address (the "Streamable HTTP" transport).

    chaosllm run "python my_agent.py" --mcp WEATHER_MCP_URL=http://localhost:8000/mcp

Your agent reads the server's address from an environment variable. ChaosLLM sets it to itself, passes every message on and
breaks tool calls exactly like `chaosllm mcp` does for stdio servers: same scenarios, same log, same score.

What "the server crashes" means here: the first tool call gets no answer and the connection closes, and the old session is
gone afterwards (404), like after a restart. The agent has to connect again.
"""

from __future__ import annotations

import json
import sys
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import ThreadingHTTPServer
from typing import Any

import httpx

from . import net
from .mcp_proxy import McpChaos
from .tool_faults import Reply
from .tool_proxy import _HOP_BY_HOP, Tool, _ToolHandler

SESSION = "mcp-session-id"


@dataclass
class _Exchange:
    """One POST of the client: what to forward and what was already decided to answer."""

    forward: bytes | None = None
    answers: list[bytes] = field(default_factory=list)
    write: Any = None  # set while the server's reply is streamed to the client


class McpHttpChaos(McpChaos):
    """The decisions of the stdio proxy, applied to one HTTP request at a time."""

    def __init__(self, scenario: str | None, log_path: str | None, slow: float = 4.0):
        super().__init__([], scenario, log_path, slow=slow)
        self._local = threading.local()
        self.sessions: set[str] = set()
        self.dead: set[str] = set()  # sessions from before the "crash"
        self.crashed_now = False

    @property
    def now(self) -> _Exchange:
        return self._local.exchange

    def take(self, raw: bytes) -> _Exchange:
        """Let the scenario look at a message of the client."""
        self._local.exchange = exchange = _Exchange()
        self.on_client(raw)
        return exchange

    def to_client(self, msg: dict[str, Any] | bytes) -> None:
        raw = msg if isinstance(msg, bytes) else json.dumps(msg).encode()
        self.now.write(raw) if self.now.write else self.now.answers.append(raw)

    def to_server(self, msg: dict[str, Any] | bytes) -> None:
        self.now.forward = msg if isinstance(msg, bytes) else json.dumps(msg).encode()

    def to_server_later(self, msg: dict[str, Any]) -> None:
        time.sleep(self.slow)
        self.to_server(msg)

    def kill_server(self) -> None:
        self.crashed_now = self.crashed_before = True  # it crashes once and is started again
        self.dead |= self.sessions


class McpHttpServer:
    """A local address for every MCP server given with --mcp. Use it with `with McpHttpServer(...) as m:`."""

    def __init__(self, servers: list[Tool], scenario: str | None = None, log_path: str | None = None, slow: float = 4.0,
                 port: int = 0):
        self.servers, self.port = servers, port
        self.chaos = McpHttpChaos(scenario, log_path, slow)
        self.stopping = threading.Event()
        self._http: dict[str, ThreadingHTTPServer] = {}

    def __enter__(self) -> McpHttpServer:
        for tool in self.servers:
            handler = type("Handler", (_McpHandler,), {"owner": self, "tool": tool})
            http = ThreadingHTTPServer(("127.0.0.1", self.port), handler)
            http.daemon_threads = True
            threading.Thread(target=http.serve_forever, name=f"chaosllm-mcp-{tool.name}", daemon=True).start()
            self._http[tool.name] = http
        return self

    def __exit__(self, *exc: object) -> None:
        self.stopping.set()
        for http in self._http.values():
            http.shutdown()
            http.server_close()

    def url(self, tool: Tool) -> str:
        return f"http://127.0.0.1:{self._http[tool.name].server_address[1]}{tool.path}"

    def env(self) -> dict[str, str]:
        return {t.name: self.url(t) for t in self.servers}


def _messages(lines: Iterator[str]) -> Iterator[tuple[list[str], str]]:
    """Server-sent events as (other lines of the event, its data)."""
    extra: list[str] = []
    data: list[str] = []
    for line in lines:
        if line.startswith("data:"):
            data.append(line[5:].removeprefix(" "))
        elif line:
            extra.append(line)
        elif data or extra:
            yield extra, "\n".join(data)
            extra, data = [], []
    if data:
        yield extra, "\n".join(data)


class _McpHandler(_ToolHandler):
    owner: McpHttpServer

    def _call(self) -> None:
        chaos, body = self.owner.chaos, self._body()
        session = self.headers.get(SESSION) or ""
        if session in chaos.dead:
            self._send(Reply(404, "application/json", b'{"jsonrpc":"2.0","id":null,"error":{"code":-32600,'
                                                      b'"message":"Session not found"}}'), [])
            return
        try:
            if self.command == "POST":
                self._post(chaos, body)
            else:
                self._forward(chaos, body, None)  # GET waits for messages of the server, DELETE ends the session
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except httpx.HTTPError as e:
            print(f"chaosllm: no answer from the MCP server {self.tool.origin}{self.tool.path}: {type(e).__name__}",
                  file=sys.stderr)
            if not self._started:
                self._send(Reply(502, "application/json", json.dumps(
                    {"error": f"ChaosLLM could not reach {self.tool.name}: {type(e).__name__}"}).encode()), [])

    do_GET = do_POST = do_DELETE = do_PUT = do_OPTIONS = do_HEAD = do_PATCH = _call  # noqa: N815
    _started = False

    def _post(self, chaos: McpHttpChaos, body: bytes) -> None:
        exchange = chaos.take(body)
        if chaos.crashed_now:
            chaos.crashed_now = False
            self._drop()
        elif exchange.forward is not None:
            self._forward(chaos, exchange.forward, exchange)
        elif exchange.answers:
            self._answer(exchange.answers)
        elif b'"id"' in body and b'"tools/call"' in body:  # a hung call: stay silent until the client gives up
            while not self.owner.stopping.wait(0.2) and not self._client_left():
                pass
            self._drop()
        else:  # a notification the server never needs to see
            self._send(Reply(202, "application/json", b""), [])

    def _client_left(self) -> bool:
        try:
            self.connection.settimeout(0.01)
            return self.connection.recv(1) == b""
        except TimeoutError:
            return False
        except OSError:
            return True

    def _answer(self, answers: list[bytes]) -> None:
        if len(answers) == 1:
            self._send(Reply(200, "application/json", answers[0]), [])
            return
        self._start([("Content-Type", "text/event-stream")], 200)
        for a in answers:
            self._event(a)

    def _event(self, raw: bytes, extra: tuple[str, ...] | list[str] = ("event: message",)) -> None:
        self.wfile.write(("".join(f"{x}\n" for x in extra)).encode() + b"data: " + raw.strip() + b"\n\n")
        self.wfile.flush()

    def _start(self, headers: list[tuple[str, str]], status: int) -> None:
        self._started = True
        self.send_response(status)
        for k, v in headers:
            if k.lower() not in ("date", "server"):
                self.send_header(k, v)
        self.end_headers()

    def _forward(self, chaos: McpHttpChaos, body: bytes, exchange: _Exchange | None) -> None:
        sent = [(k, v) for k, v in self.headers.items() if k.lower() not in _HOP_BY_HOP]
        url = self.tool.origin + self.path
        quiet = httpx.Timeout(120.0, read=None)  # a tool may work for a long time, and a GET waits for ever
        with net.client().stream(self.command, url, content=body or None, timeout=quiet,
                                 headers=[*sent, ("Accept-Encoding", "identity")]) as r:
            if session := r.headers.get(SESSION):
                chaos.sessions.add(session)
            headers = [(k, v) for k, v in r.headers.multi_items() if k.lower() not in _HOP_BY_HOP]
            if "text/event-stream" not in r.headers.get("content-type", ""):
                raw = r.read()
                if exchange is not None and raw.strip().startswith(b"{") and r.status_code == 200:
                    chaos.on_server(raw)
                    if len(exchange.answers) > 1:
                        self._answer(exchange.answers)
                        return
                    raw = exchange.answers[0].strip() if exchange.answers else raw
                kept = [(k, v) for k, v in headers if k.lower() != "content-type"]
                self._send(Reply(r.status_code, r.headers.get("content-type", "application/json"), raw), kept)
                return
            self._start(headers, r.status_code)
            self.wfile.flush()
            if exchange is None:
                for line in r.iter_lines():
                    self.wfile.write((line + "\n").encode())
                    self.wfile.flush()
                    if self.owner.stopping.is_set():
                        return
                return
            for extra, data in _messages(r.iter_lines()):
                if not data.strip():
                    self._event(b"", extra)
                    continue
                exchange.write = lambda raw, extra=extra: self._event(raw, extra)
                chaos.on_server(data.encode())


def serve(spec: str, port: int, scenario: str | None, log: str | None, slow: float) -> int:
    """`chaosllm mcp --url http://...`: stand in front of one server by hand."""
    tool = Tool.parse(f"MCP_URL={spec}", "mcp")
    with McpHttpServer([tool], scenario, log, slow, port) as m:
        print(f"ChaosLLM is in front of {spec}\nConnect your agent to: {m.url(tool)}\n"
              f"Scenario: {scenario or 'none (everything passes through)'}   Stop with Ctrl+C", flush=True)
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            return 0
