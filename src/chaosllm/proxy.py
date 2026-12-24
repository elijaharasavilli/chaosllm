"""The chaos proxy: an OpenAI-compatible HTTP server that misbehaves on purpose.

Point your app's base URL at `proxy.url` (it ends in /v1). Three modes:
  * mock        - answers come from a built-in fake LLM (free, offline, repeatable)
  * passthrough - healthy requests are forwarded to a real API (your key is passed through)
  * replay      - answers come from a recording of a real run (see recording.py)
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

from . import embeddings as emb
from . import formats as fmts
from . import mock, net, sse
from ._version import __version__
from .dashboard import PAGE as DASHBOARD_PAGE
from .faults import Ctx, Delay, Drop, ErrorReply, Fault, Hang, Mutate, TruncateStream
from .recording import Player, Recording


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
    api: str = "openai"  # which API format the app used: openai, responses, azure, anthropic, gemini
    bytes_in: int = 0  # size of the request body the app sent
    broken: bool = False  # answered 200 but with a broken body on purpose (empty reply, bad tool JSON...)


@dataclass
class Stats:
    requests: int
    faults_injected: int
    healthy_answers: int
    retry_after_given: int
    retry_after_respected: int
    max_requests_per_second: int
    outcomes: dict[str, int] = field(default_factory=dict)
    apis: dict[str, int] = field(default_factory=dict)
    max_request_bytes: int = 0
    wasted_calls: int = 0  # calls with no usable answer: errors, drops, hangs, cut streams, broken bodies
    embeddings: int = 0  # embedding requests (counted apart from the AI answers)
    embedding_faults: int = 0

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
        player: Player | None = None,
    ):
        if mode not in ("mock", "passthrough", "replay"):
            raise ValueError("mode must be 'mock', 'passthrough' or 'replay'")
        if mode == "replay" and player is None:
            raise ValueError("replay mode needs a recording: player=Player(Recording.load(path))")
        if mode == "passthrough" and not upstream:
            raise ValueError("passthrough mode needs an upstream URL, e.g. https://api.openai.com/v1")
        self.faults = list(faults or [])
        self.embedding_faults: list[Fault] = []  # faults for embeddings requests, which are counted apart
        self.player = player
        self.recorder: Recording | None = None  # set it to write down every healthy answer
        self.embedding_records: list[RequestRecord] = []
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

    @property
    def dashboard_url(self) -> str:
        """Open this in a browser to watch requests live."""
        return f"http://{self.host}:{self.port}/_chaos"

    @property
    def root_url(self) -> str:
        """Base URL for the Claude, Gemini and Azure SDKs, which add their own /v1... paths."""
        return f"http://{self.host}:{self.port}"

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
            self.embedding_records.clear()
            self._count = 0
            self._first_model = None
            self._t0 = time.monotonic()

    # ------------------------------------------------------------------ bookkeeping
    def _now(self) -> float:
        return round(time.monotonic() - self._t0, 4)

    def _next_ctx(self, body: dict[str, Any], stream: bool | None = None) -> Ctx:
        """Number the request. `body` is always in OpenAI chat shape (see formats.py)."""
        with self._lock:
            self._count += 1
            model = str(body.get("model") or "")
            if self._first_model is None:
                self._first_model = model
            return Ctx(n=self._count, model=model, body=body,
                       stream=bool(body.get("stream")) if stream is None else stream, first_model=self._first_model)

    def _record(self, rec: RequestRecord) -> None:
        with self._lock:
            self.records.append(rec)

    def stats(self) -> Stats:
        with self._lock:
            recs = list(self.records)
            embedded = list(self.embedding_records)
        outcomes: dict[str, int] = {}
        apis: dict[str, int] = {}
        for r in recs:
            outcomes[r.outcome] = outcomes.get(r.outcome, 0) + 1
            apis[r.api] = apis.get(r.api, 0) + 1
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
            apis=apis,
            wasted_calls=sum(1 for r in recs if r.outcome != "200" or r.broken),
            max_request_bytes=max((r.bytes_in for r in recs), default=0),
            embeddings=len(embedded),
            embedding_faults=sum(1 for r in embedded if r.fault),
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
        resp = net.client().post(f"{self.upstream}/chat/completions", json=body, headers=headers,
                          timeout=self.upstream_timeout)
        try:
            data = resp.json()
        except ValueError:
            data = None
        return resp.status_code, data, resp.content

    def offline_answer(self, chat_body: dict[str, Any]) -> dict[str, Any]:
        """A chat answer without a real API: from the recording if there is one, else from the fake LLM."""
        if self.player is not None and (found := self.player.answer(chat_body)):
            return {**found, "model": chat_body.get("model") or found.get("model")}
        return mock.complete(chat_body, self.mock_answer)

    def record_answer(self, req: _Request, chat: dict[str, Any] | None) -> None:
        if self.recorder is not None and chat and chat.get("choices"):
            self.recorder.add_llm(req.fmt.name, req.ctx.body, chat)

    def embed(self, kind: str, body: dict[str, Any], path: str, query: str,
              headers: dict[str, str]) -> tuple[int, Any]:
        """(status, answer) for one healthy embeddings request."""
        texts = emb.texts_of(kind, body)
        if self.mode == "passthrough":
            keep_path = kind != "openai" or "/openai/deployments/" in path
            url = f"{self.upstream}{path}" + (f"?{query}" if query else "") if keep_path else f"{self.upstream}/embeddings"
            r = net.client().post(url, json=body, headers=headers, timeout=self.upstream_timeout)
            if self.recorder is not None and r.status_code == 200:
                self.recorder.add_embedding(texts, emb.vectors_in(kind, r.json()))
            return r.status_code, r.content
        size = emb.dimensions_of(kind, body) or (self.player.dimensions if self.player else None) or (
            emb.DEFAULT_DIMENSIONS if kind == "openai" else emb.GEMINI_DIMENSIONS)
        vectors = [(self.player.vector(t) if self.player else None) or emb.pack(emb.fake_vector(t, size))
                   for t in texts]
        if self.recorder is not None:
            self.recorder.add_embedding(texts, vectors)
        return 200, emb.reply(kind, body, vectors)


_FORWARD = ("authorization", "api-key", "x-api-key", "openai-organization", "openai-project", "x-goog-api-key",
            "x-goog-api-client")


def _forward_headers(handler: BaseHTTPRequestHandler) -> dict[str, str]:
    out = {"Content-Type": "application/json"}
    for k, v in handler.headers.items():
        lk = k.lower()
        if lk in _FORWARD or lk.startswith("anthropic-"):
            out[k] = v
    return out


@dataclass
class _Request:
    """One faked API call: its format, where it went, its native body, and its chat-shaped context."""

    fmt: fmts.Format
    path: str
    query: str
    body: dict[str, Any]
    ctx: Ctx
    rec: RequestRecord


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
        if path == "/_chaos":
            raw = DASHBOARD_PAGE.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        if path == "/_chaos/state":
            proxy = self.proxy
            with proxy._lock:
                recs = [asdict(r) for r in proxy.records[-200:]]
            self._send_json(200, {"mode": proxy.mode, "upstream": proxy.upstream, "uptime": proxy._now(),
                                  "faults": [f.describe() for f in proxy.faults],
                                  "stats": proxy.stats().to_dict(), "records": recs})
            return
        if path.endswith("/models"):
            if self.proxy.mode == "passthrough":
                try:
                    r = net.client().get(f"{self.proxy.upstream}/models", headers=_forward_headers(self), timeout=30)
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
        path, _, query = self.path.partition("?")
        path = path.rstrip("/")
        if kind := emb.kind_of(path):
            self._embeddings(kind, path, query)
            return
        fmt = fmts.detect(path)
        if fmt is None:
            self._send_json(404, {"error": {"message": f"ChaosLLM does not fake {path}. It speaks OpenAI chat "
                                            "completions, OpenAI Responses, Azure OpenAI, Claude Messages, "
                                            "Gemini generateContent and embeddings.", "type": "not_found"}})
            return
        body = self._read_json_body()
        if body is None:
            return
        proxy = self.proxy
        stream = fmt.is_stream(body, path, query)
        chat_body = fmt.to_chat(body, path, query)
        ctx = proxy._next_ctx(chat_body, stream)
        delay, action, labels = proxy.plan(ctx)
        # Record right away, so a request that is still hanging is already counted.
        rec = RequestRecord(n=ctx.n, started=proxy._now(), finished=proxy._now(), model=ctx.model,
                            stream=ctx.stream, fault=", ".join(labels) or None, outcome="in_progress", api=fmt.name,
                            broken=isinstance(action, Mutate), bytes_in=int(self.headers.get("Content-Length") or 0))
        proxy._record(rec)
        req = _Request(fmt, path, query, body, ctx, rec)
        outcome, retry_after = self._serve(req, delay, action, rec)
        with proxy._lock:
            rec.outcome, rec.retry_after, rec.finished = outcome, retry_after, proxy._now()

    def _embeddings(self, kind: str, path: str, query: str) -> None:
        """Embeddings requests are counted apart, so 'the first call' of a scenario is always an AI answer."""
        body = self._read_json_body()
        if body is None:
            return
        proxy = self.proxy
        model = str(body.get("model") or path.rpartition("/")[2].partition(":")[0])
        with proxy._lock:
            n = len(proxy.embedding_records) + 1
            rec = RequestRecord(n=n, started=proxy._now(), finished=proxy._now(), model=model, stream=False,
                                fault=None, outcome="in_progress", api="embeddings")
            proxy.embedding_records.append(rec)
        ctx = Ctx(n=n, model=model, body=body, stream=False, first_model=model)
        hit = next((f for f in proxy.embedding_faults if f.when(ctx)), None)
        try:
            if hit is not None and isinstance(hit.action, ErrorReply):
                fmt = fmts.BY_NAME["openai" if kind == "openai" else "gemini"]
                status, answer, extra = fmt.error(hit.action, model)
                rec.fault = hit.name
            else:
                status, answer = proxy.embed(kind, body, path, query, _forward_headers(self))
                extra = {}
        except httpx.HTTPError as e:
            status, answer, extra = 502, {"error": {"message": f"upstream error: {e}", "type": "proxy_error"}}, {}
        rec.outcome, rec.finished = str(status), proxy._now()
        try:
            self._send_json(status, answer, extra)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            rec.outcome = "client_closed"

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

    def _serve(self, req: _Request, delay: float, action: Any, rec: RequestRecord) -> tuple[str, float | None]:
        """Apply the planned delay and fault, answer the request, return (outcome, retry_after)."""
        outcome = "200"
        retry_after = None
        try:
            if delay:
                self._sleep(delay)
            if isinstance(action, ErrorReply):
                status, payload, headers = req.fmt.error(action, req.ctx.model)
                outcome = str(status)
                retry_after = action.retry_after
                self._mark(req, outcome, retry_after)
                self._send_json(status, payload, headers)
            elif isinstance(action, Hang):
                outcome = rec.outcome = "hang"
                self._sleep(action.seconds)
                self._mark(req, outcome)
                self._drop()
            elif isinstance(action, Drop):
                outcome = "drop"
                self._mark(req, outcome)
                self._drop()
            else:
                outcome = self._answer(req, action)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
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

    def _mark(self, req: _Request, outcome: str, retry_after: float | None = None) -> None:
        """Record the outcome before the last byte goes out, so stats() right after a reply already sees it."""
        with self.proxy._lock:
            req.rec.outcome, req.rec.finished = outcome, self.proxy._now()
            if retry_after is not None:
                req.rec.retry_after = retry_after

    def _answer(self, req: _Request, action: Any) -> str:
        proxy, fmt = self.proxy, req.fmt
        mutate = action if isinstance(action, Mutate) else None
        truncate = action if isinstance(action, TruncateStream) else None
        stream = req.ctx.stream
        if proxy.mode == "passthrough":
            chat, done = self._from_upstream(req, mutate, truncate)
            if done:
                return done
        else:
            chat = proxy.offline_answer(req.ctx.body)
            proxy.record_answer(req, chat)
        if mutate:
            chat = mutate.fn(chat, req.ctx.body)
        if not stream:
            self._mark(req, "200")
            self._send_json(200, fmt.from_chat(chat, req.body))
            return "200"
        return self._stream_chat(req, chat, truncate)

    def _from_upstream(self, req: _Request, mutate: Mutate | None,
                       truncate: TruncateStream | None) -> tuple[dict[str, Any] | None, str]:
        """Ask the real API. Returns (chat, "") to keep going, or (None, status) when the reply was already sent."""
        proxy, fmt, stream = self.proxy, req.fmt, req.ctx.stream
        headers = _forward_headers(self)
        url = fmt.upstream_url(proxy.upstream, req.path, req.query, stream and not mutate)
        if stream and not mutate:  # stream straight through from the real API, cutting it if asked
            return None, self._pipe_stream(req, url, headers, truncate)
        resp = net.client().post(url, json=fmt.non_stream_body(req.body), headers=headers, timeout=proxy.upstream_timeout)
        try:
            native = resp.json()
        except ValueError:
            native = None
        if resp.status_code != 200 or not isinstance(native, dict):
            self._mark(req, str(resp.status_code))
            self._send_json(resp.status_code, resp.content)
            return None, str(resp.status_code)
        proxy.record_answer(req, fmt.chat_from_native(native))
        if not mutate and not stream:
            self._mark(req, "200")
            self._send_json(200, resp.content)
            return None, "200"
        return fmt.chat_from_native(native), ""

    def _stream_chat(self, req: _Request, chat: dict[str, Any], truncate: TruncateStream | None) -> str:
        """Send the answer as server-sent events, cutting the stream early if the scenario says so."""
        self._start_sse()
        events = req.fmt.stream_events(chat, req.body)
        for i, event in enumerate(events):
            if truncate and i >= truncate.after_chunks:
                self._mark(req, "truncated")
                self._drop()
                return "truncated"
            if i == len(events) - 1:
                self._mark(req, "200")
            self.wfile.write(event)
            self.wfile.flush()
        return "200"

    def _pipe_stream(self, req: _Request, url: str, headers: dict[str, str], truncate: Any) -> str:
        seen: list[str] = []
        with net.client().stream("POST", url, json=req.body, headers=headers, timeout=self.proxy.upstream_timeout) as r:
            if r.status_code != 200:
                self._send_json(r.status_code, r.read())
                return str(r.status_code)
            self._start_sse()
            events = 0
            for line in r.iter_lines():
                if truncate and line.startswith("data:") and events >= truncate.after_chunks:
                    self._drop()
                    return "truncated"
                seen.append(line)
                self.wfile.write((line + "\n").encode())
                if line.startswith("data:"):
                    events += 1
                if not line:
                    self.wfile.flush()
            self.wfile.flush()
        if self.proxy.recorder is not None and (native := sse.rebuild(req.fmt.name, seen)):
            self.proxy.record_answer(req, req.fmt.chat_from_native(native))
        return "200"


def _make_handler(proxy: ChaosProxy) -> type[BaseHTTPRequestHandler]:
    """A request handler class bound to one proxy."""
    return type("Handler", (_Handler,), {"proxy": proxy})
