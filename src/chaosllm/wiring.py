"""What stands between the app and the outside world in one run: the AI proxy, the web tools, the recording."""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

from .mcp_http import McpHttpServer
from .proxy import ChaosProxy
from .recording import Player, Recording
from .scenarios import Options, Scenario
from .tool_proxy import Tool, ToolChaos


@dataclass
class Wiring:
    """Set up once per `chaosllm run`; `connect` then starts fresh proxies for every single run."""

    mode: str = "mock"
    upstream: str | None = None
    tools: list[Tool] = field(default_factory=list)
    mcp: list[Tool] = field(default_factory=list)  # MCP servers over HTTP
    recording: Recording | None = None
    recorder: Recording | None = None  # set by `chaosllm record`

    @classmethod
    def build(cls, mode: str, upstream: str | None, tools: list[str] | None, search: list[str] | None,
              replay: str | None, mcp: list[str] | None = None) -> Wiring:
        given = [Tool.parse(t) for t in tools or []] + [Tool.parse(t, "search") for t in search or []]
        servers = [Tool.parse(t, "mcp") for t in mcp or []]
        names = [t.name for t in given + servers]
        if twice := {n for n in names if names.count(n) > 1}:
            raise ValueError(f"given twice in --tool / --search / --mcp: {', '.join(sorted(twice))}")
        if not replay:
            if mode == "replay":
                raise ValueError("replay mode needs --replay FILE")
            return cls(mode, upstream, given, servers)
        recording = Recording.load(replay)
        # A tool that is in the recording and not named on the command line answers from the recording.
        given += [Tool(name, t.get("kind") or "tool", "", t.get("path") or "")
                  for name, t in recording.tools.items() if name not in names]
        return cls("passthrough" if mode == "passthrough" else "replay", upstream, given, servers, recording)

    @contextmanager
    def connect(self, scenario: Scenario | None, options: Options) -> Iterator[tuple[ChaosProxy, ToolChaos]]:
        faults = scenario.faults(options) if scenario else []
        on_tools = scenario is not None and scenario.layer in ("web", "rag") and not scenario.embeddings
        on_embeddings = scenario is not None and scenario.embeddings
        player = Player(self.recording) if self.recording else None
        proxy = ChaosProxy([] if on_tools or on_embeddings else faults, mode=self.mode, upstream=self.upstream,
                           player=player)
        proxy.embedding_faults, proxy.recorder = faults if on_embeddings else [], self.recorder
        with proxy, ToolChaos(self.tools, faults if on_tools else [], player=player, recorder=self.recorder) as tools:
            yield proxy, tools

    def mcp_servers(self, scenario: str | None, log: str, slow: float) -> McpHttpServer:
        return McpHttpServer(self.mcp, scenario, log, slow)

    def to_setup(self, replay: str | None) -> dict[str, object]:
        """For the report, so `chaosllm verify` can test the same way again. A password in an address is left out."""
        def spec(t: Tool) -> str:
            return t.name if "@" in t.origin else f"{t.name}={t.origin}{t.path}"
        live = [t for t in self.tools if t.origin]
        return {"tools": [spec(t) for t in live if t.kind == "tool"],
                "search": [spec(t) for t in live if t.kind == "search"], "mcp": [spec(t) for t in self.mcp],
                "replay": replay}

    def unused(self, called: list[str]) -> list[str]:
        return [t.name for t in self.tools if t.name not in called]


def wait_until_quiet(proxy: ChaosProxy, seconds: float = 3.0) -> None:
    """The app can exit a moment before the proxy has finished writing down its last answer."""
    end = time.monotonic() + seconds
    while time.monotonic() < end and any(r.outcome == "in_progress" for r in list(proxy.records)):
        time.sleep(0.02)
