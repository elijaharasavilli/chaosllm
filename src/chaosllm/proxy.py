"""The chaos proxy: an OpenAI-compatible HTTP server that misbehaves on purpose.

Point your app's base URL at `proxy.url` (it ends in /v1). Two modes:
  * mock        - answers come from a built-in fake LLM (free, offline, repeatable)
  * passthrough - healthy requests are forwarded to a real API (your key is passed through)
"""

from __future__ import annotations

import json
import socket
import threading
import time
from dataclasses import asdict, dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import httpx

from . import mock
from ._version import __version__
from .faults import Ctx, Delay, Drop, ErrorReply, Fault, Hang, Mutate, TruncateStream


@dataclass
class RequestRecord:
    n: int
    started: float  # seconds since the proxy started
    finished: float
    model: str
    stream: bool
    fault: str | None  # e.g. "rate_limit (429)"; None when healthy
    outcome: str  # "200", "429", "hang", "drop", "truncated"...
    retry_after: float | None = None


@dataclass
class Stats:
    requests: int
    faults_injected: int
    healthy_answers: int
    retry_after_given: int
    retry_after_respected: int
    max_requests_per_second: int
    outcomes: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ChaosProxy:
    """Start with `with ChaosProxy(faults) as p:` or call start()/stop() yourself."""

    def __init__(
        self,
        faults: list[Fault] | None = None,
        *,
        mode: str = "mock",
        upstream: str | None = None,
        host: str = "127.0.0.1",
        port: int = 0,
        mock_answer: str = mock.DEFAULT_ANSWER,
        upstream_timeout: float = 120.0,
    ):
        if mode not in ("mock", "passthrough"):
            raise ValueError("mode must be 'mock' or 'passthrough'")
        if mode == "passthrough" and not upstream:
            raise ValueError("passthrough mode needs an upstream URL, e.g. https://api.openai.com/v1")
        self.faults = list(faults or [])
        self.mode = mode
        self.upstream = (upstream or "").rstrip("/")
        self.host, self._port = host, port
        self.mock_answer = mock_answer
        self.upstream_timeout = upstream_timeout
        self.records: list[RequestRecord] = []
        self._lock = threading.Lock()
        self._count = 0
        self._first_model: str | None = None
        self._t0 = time.monotonic()
        self._stopping = threading.Event()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------------ lifecycle
    @property
    def port(self) -> int:
        if not self._server:
            raise RuntimeError("proxy is not running")
        return self._server.server_address[1]

    @property
    def url(self) -> str:
        """Base URL for OpenAI-compatible clients (ends with /v1)."""
        return f"http://{self.host}:{self.port}/v1"

    def start(self) -> ChaosProxy:
        if self._server:
            return self
        handler = _make_handler(self)
        self._server = ThreadingHTTPServer((self.host, self._port), handler)
        self._server.daemon_threads = True
        self._t0 = time.monotonic()
        self._thread = threading.Thread(target=self._server.serve_forever, name="chaosllm-proxy", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stopping.set()
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    def __enter__(self) -> ChaosProxy:
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()

    def reset(self) -> None:
        with self._lock:
            self.records.clear()
            self._count = 0
            self._first_model = None
            self._t0 = time.monotonic()

    # ------------------------------------------------------------------ bookkeeping
    def _now(self) -> float:
        return round(time.monotonic() - self._t0, 4)

    def _next_ctx(self, body: dict[str, Any]) -> Ctx:
        with self._lock:
            self._count += 1
            model = str(body.get("model") or "")
            if self._first_model is None:
                self._first_model = model
            return Ctx(n=self._count, model=model, body=body, stream=bool(body.get("stream")),
                       first_model=self._first_model)

    def _record(self, rec: RequestRecord) -> None:
        with self._lock:
            self.records.append(rec)

    def stats(self) -> Stats:
        with self._lock:
            recs = list(self.records)
        outcomes: dict[str, int] = {}
        for r in recs:
            outcomes[r.outcome] = outcomes.get(r.outcome, 0) + 1
        given = respected = 0
        by_start = sorted(recs, key=lambda r: r.started)
        for i, r in enumerate(by_start):
            if r.retry_after is None:
                continue
            given += 1
            # Rate limits are per model on real APIs, so switching to another model right away is fine.
            later = [x for x in by_start[i + 1:] if x.model == r.model]
            if not later:
                respected += 1  # the app gave up instead of retrying: that's allowed
                continue
            gap = later[0].started - r.finished
            if gap >= r.retry_after * 0.8 - 0.05:
                respected += 1
        starts = [r.started for r in by_start]
        burst = 0
        j = 0
        for i, s in enumerate(starts):
            while starts[j] < s - 1.0:
                j += 1
            burst = max(burst, i - j + 1)
        return Stats(
            requests=len(recs),
            faults_injected=sum(1 for r in recs if r.fault),
            healthy_answers=sum(1 for r in recs if not r.fault and r.outcome == "200"),
            retry_after_given=given,
            retry_after_respected=respected,
            max_requests_per_second=burst,
            outcomes=outcomes,
        )

    # ------------------------------------------------------------------ fault selection
    def plan(self, ctx: Ctx) -> tuple[float, Any, list[str]]:
        """Return (total delay, terminal action or None, labels of faults that fired)."""
        delay = 0.0
        terminal = None
        labels: list[str] = []
        for f in self.faults:
            if not f.when(ctx):
                continue
            if isinstance(f.action, Delay):
                delay += f.action.seconds
                labels.append(f.name)
            elif terminal is None:
                if isinstance(f.action, TruncateStream) and not ctx.stream:
                    continue
                terminal = f.action
                labels.append(f.name)
        return delay, terminal, labels

    # ------------------------------------------------------------------ healthy answers
    def healthy(self, body: dict[str, Any], headers: dict[str, str]) -> tuple[int, dict[str, Any] | None, bytes]:
        """Non-streaming answer: (status, parsed JSON or None, raw bytes)."""
        if self.mode == "mock":
            data = mock.complete(body, self.mock_answer)
            return 200, data, json.dumps(data).encode()
        resp = httpx.post(f"{self.upstream}/chat/completions", json=body, headers=headers,
                          timeout=self.upstream_timeout)
        try:
            data = resp.json()
        except ValueError:
            data = None
        return resp.status_code, data, resp.content


_FORWARD = ("authorization", "api-key", "openai-organization", "openai-project", "x-goog-api-key")


def _forward_headers(handler: BaseHTTPRequestHandler) -> dict[str, str]:
    out = {"Content-Type": "application/json"}
    for k, v in handler.headers.items():
        lk = k.lower()
        if lk in _FORWARD or lk.startswith("anthropic-"):
            out[k] = v
    return out


class _Handler(BaseHTTPRequestHandler):
    """Serves one request. Subclassed per proxy by _make_handler, which sets `proxy`."""

    proxy: ChaosProxy
    protocol_version = "HTTP/1.0"  # one response per connection: simple and robust
    server_version = f"ChaosLLM/{__version__}"

    def log_message(self, format: str, *args: Any) -> None:  # silence default stderr logging
        return

    # -------------------------------------------------------------- helpers
    def _send_json(self, status: int, payload: Any, extra: dict[str, str] | None = None) -> None:
        raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def _start_sse(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()

    def _sse(self, obj: Any) -> None:
        data = obj if isinstance(obj, str) else json.dumps(obj)
        self.wfile.write(f"data: {data}\n\n".encode())
        self.wfile.flush()

    def _drop(self) -> None:
        self.close_connection = True
        try:
            self.wfile.flush()
        except OSError:
            pass
        try:
            self.connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    # -------------------------------------------------------------- routes
    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?")[0].rstrip("/")
        if path.endswith("/models"):
            if self.proxy.mode == "passthrough":
                try:
                    r = httpx.get(f"{self.proxy.upstream}/models", headers=_forward_headers(self), timeout=30)
                    self._send_json(r.status_code, r.content)
                except httpx.HTTPError as e:
                    self._send_json(502, {"error": {"message": f"upstream error: {e}", "type": "proxy_error"}})
                return
            self._send_json(200, mock.models_list())
            return
        if path in ("", "/health", "/v1"):
            self._send_json(200, {"ok": True, "name": "chaosllm", "mode": self.proxy.mode,
                                  "faults": [f.describe() for f in self.proxy.faults]})
            return
        self._send_json(404, {"error": {"message": f"unknown path {self.path}", "type": "not_found"}})

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?")[0].rstrip("/")
        if not path.endswith("/chat/completions"):
            self._send_json(404, {"error": {"message": f"ChaosLLM only fakes /chat/completions, not {path}",
                                            "type": "not_found"}})
            return
        body = self._read_json_body()
        if body is None:
            return
        proxy = self.proxy
        ctx = proxy._next_ctx(body)
        delay, action, labels = proxy.plan(ctx)
        # Record right away, so a request that is still hanging is already counted.
        rec = RequestRecord(n=ctx.n, started=proxy._now(), finished=proxy._now(), model=ctx.model,
                            stream=ctx.stream, fault=", ".join(labels) or None, outcome="in_progress")
        proxy._record(rec)
        outcome, retry_after = self._serve(ctx, body, delay, action, rec)
        with proxy._lock:
            rec.outcome, rec.retry_after, rec.finished = outcome, retry_after, proxy._now()

    def _read_json_body(self) -> dict[str, Any] | None:
        """Parse the request body, or answer 400 and return None."""
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw or b"{}")
            if isinstance(body, dict):
                return body
        except ValueError:
            pass
        self._send_json(400, {"error": {"message": "request body is not a JSON object",
                                        "type": "invalid_request_error"}})
        return None

    def _serve(self, ctx: Ctx, body: dict[str, Any], delay: float, action: Any,
               rec: RequestRecord) -> tuple[str, float | None]:
        """Apply the planned delay and fault, answer the request, return (outcome, retry_after)."""
        outcome = "200"
        retry_after = None
        try:
            if delay:
                self._sleep(delay)
            if isinstance(action, ErrorReply):
                outcome = str(action.status)
                retry_after = action.retry_after
                self._send_json(action.status, action.body(), action.headers())
            elif isinstance(action, Hang):
                outcome = rec.outcome = "hang"
                self._sleep(action.seconds)
                self._drop()
            elif isinstance(action, Drop):
                outcome = "drop"
                self._drop()
            else:
                outcome = self._answer(ctx, body, action)
        except (BrokenPipeError, ConnectionResetError):
            outcome = outcome if outcome != "200" else "client_closed"
        except httpx.HTTPError as e:
            outcome = "502"
            try:
                self._send_json(502, {"error": {"message": f"upstream error: {e}", "type": "proxy_error"}})
            except OSError:
                pass
        return outcome, retry_after

    def _sleep(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end and not self.proxy._stopping.is_set():
            time.sleep(min(0.05, max(0.0, end - time.monotonic())))

    def _answer(self, ctx: Ctx, body: dict[str, Any], action: Any) -> str:
        headers = _forward_headers(self)
        mutate = action if isinstance(action, Mutate) else None
        truncate = action if isinstance(action, TruncateStream) else None

        # Streaming straight through to a real API (no mutation needed): pipe the bytes.
        if ctx.stream and self.proxy.mode == "passthrough" and not mutate:
            return self._pipe_stream(body, headers, truncate)

        fetch = dict(body)
        if ctx.stream:
            fetch["stream"] = False
            fetch.pop("stream_options", None)
        status, data, raw = self.proxy.healthy(fetch, headers)
        if status != 200 or data is None:
            self._send_json(status, raw)
            return str(status)
        if mutate:
            data = mutate.fn(data, body)
        if not ctx.stream:
            self._send_json(200, data)
            return "200"
        chunks = mock.to_stream_chunks(data)
        self._start_sse()
        for i, ch in enumerate(chunks):
            if truncate and i >= truncate.after_chunks:
                self._drop()
                return "truncated"
            self._sse(ch)
        if (body.get("stream_options") or {}).get("include_usage") and data.get("usage"):
            self._sse({"id": data.get("id"), "object": "chat.completion.chunk", "created": data.get("created"),
                       "model": data.get("model"), "choices": [], "usage": data["usage"]})
        self._sse("[DONE]")
        return "200"

    def _pipe_stream(self, body: dict[str, Any], headers: dict[str, str], truncate: Any) -> str:
        with httpx.stream("POST", f"{self.proxy.upstream}/chat/completions", json=body, headers=headers,
                          timeout=self.proxy.upstream_timeout) as r:
            if r.status_code != 200:
                self._send_json(r.status_code, r.read())
                return str(r.status_code)
            self._start_sse()
            events = 0
            for line in r.iter_lines():
                if truncate and line.startswith("data:") and events >= truncate.after_chunks:
                    self._drop()
                    return "truncated"
                self.wfile.write((line + "\n").encode())
                if line.startswith("data:"):
                    events += 1
                if not line:
                    self.wfile.flush()
            self.wfile.flush()
        return "200"


def _make_handler(proxy: ChaosProxy) -> type[BaseHTTPRequestHandler]:
    """A request handler class bound to one proxy."""
    return type("Handler", (_Handler,), {"proxy": proxy})
