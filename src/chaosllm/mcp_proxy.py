"""MCP chaos: a stdio proxy that sits between an agent and any MCP server and breaks tool calls on purpose.

Put it in front of your server by changing the command your agent starts:

    python my_server.py           ->   chaosllm mcp -- python my_server.py

Servers behind a web address are handled by mcp_http.py with the same rules. With no scenario set it passes every message through unchanged, so it is safe to leave in place.
`chaosllm run` picks the scenario and reads what happened from a log file (one JSON line per tool call).
It tells the proxy both through CHAOSLLM_MCP_* variables and through a session file in ~/.chaosllm,
because many MCP clients (the official Python SDK among them) start servers with almost no environment.

Only `tools/call` is touched. The handshake, tools/list (except in mcp_tools_changed), resources,
prompts and server-to-client requests all pass through as they are. No third party packages needed.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from typing import Any

# Every MCP fault, keyed by scenario name (the scenarios themselves live in scenarios.py).
MCP_FAULTS = {
    "mcp_slow_tool": "every tool call answers {slow:g} s late",
    "mcp_tool_error": "the first 2 tool calls return isError: 'upstream service unavailable'",
    "mcp_rpc_error": "the first tool call fails with JSON-RPC error -32603",
    "mcp_hang": "the first tool call is never answered",
    "mcp_huge_result": "the first tool call returns about 1 MB of text",
    "mcp_garbled_result": "the first 2 tool calls return cut-off JSON",
    "mcp_tools_changed": "the server renames its tools (sends tools/list_changed); old names fail",
    "mcp_server_crash": "the server dies on the first tool call",
}

HUGE_BYTES = 1_000_000
GARBLED = '{"results": [{"id": 1, "name": "Pune", "temp_c": 2'
RENAME_SUFFIX = "_v2"


def _huge_text() -> str:
    return "row,value\n" + "".join(f"{i},{'x' * 40}\n" for i in range(HUGE_BYTES // 48))


def _replace_strings(value: Any, text: str) -> Any:
    if isinstance(value, str):
        return text
    if isinstance(value, dict):
        return {k: _replace_strings(v, text) for k, v in value.items()}
    if isinstance(value, list):
        return [_replace_strings(v, text) for v in value]
    return value


class McpChaos:
    def __init__(self, cmd: list[str], scenario: str | None, log_path: str | None,
                 slow: float = 4.0):
        if scenario and scenario not in MCP_FAULTS:
            raise ValueError(f"unknown MCP scenario {scenario!r}; pick one of {', '.join(MCP_FAULTS)}")
        self.cmd, self.scenario, self.log_path = cmd, scenario, log_path
        self.slow = slow
        self._out_lock = threading.Lock()
        self._srv_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self.pending: dict[Any, dict[str, Any]] = {}  # tool calls forwarded, waiting for the server's answer
        self.list_ids: set[Any] = set()  # tools/list requests whose answers may need renaming
        self.held: set[Any] = set()  # ids we never answer (mcp_hang)
        self.done = threading.Event()
        self.n, self.changed, self.crashed_before = self._read_log_state()
        self.child: subprocess.Popen | None = None

    # ------------------------------------------------------------------ state shared across restarts
    def _read_log_state(self) -> tuple[int, bool, bool]:
        """Calls are counted per test run, not per process, so an agent that restarts the server
        doesn't get the same fault forever. The log file is the shared memory."""
        n, changed, crashed = 0, False, False
        if self.log_path and os.path.exists(self.log_path):
            with open(self.log_path, encoding="utf-8") as f:
                for line in f:
                    try:
                        rec = json.loads(line)
                    except ValueError:
                        continue
                    n = max(n, int(rec.get("n", 0)))
                    changed = changed or rec.get("fault") == "mcp_tools_changed"
                    crashed = crashed or rec.get("outcome") == "crash"
        return n, changed, crashed

    def _log(self, **rec: Any) -> None:
        if not self.log_path:
            return
        line = json.dumps(rec) + "\n"
        with self._state_lock, open(self.log_path, "a", encoding="utf-8") as f:
            f.write(line)

    # ------------------------------------------------------------------ io
    def to_client(self, msg: dict[str, Any] | bytes) -> None:
        raw = msg if isinstance(msg, bytes) else (json.dumps(msg) + "\n").encode()
        with self._out_lock:
            try:
                sys.stdout.buffer.write(raw)
                sys.stdout.buffer.flush()
            except (OSError, ValueError):
                self.done.set()

    def to_server(self, msg: dict[str, Any] | bytes) -> None:
        raw = msg if isinstance(msg, bytes) else (json.dumps(msg) + "\n").encode()
        with self._srv_lock:
            try:
                assert self.child and self.child.stdin
                self.child.stdin.write(raw)
                self.child.stdin.flush()
            except (OSError, ValueError, AssertionError):
                self.done.set()

    def to_server_later(self, msg: dict[str, Any]) -> None:
        threading.Timer(self.slow, self.to_server, args=(msg,)).start()

    # ------------------------------------------------------------------ client -> server
    def on_client(self, raw: bytes) -> None:
        try:
            msg = json.loads(raw)
        except ValueError:
            self.to_server(raw)
            return
        if not isinstance(msg, dict):
            self.to_server(raw)
            return
        method, mid = msg.get("method"), msg.get("id")
        if method == "notifications/cancelled" and (msg.get("params") or {}).get("requestId") in self.held:
            return  # the server never saw that call
        if method == "tools/list" and mid is not None:
            self.list_ids.add(mid)
        if method == "tools/call" and mid is not None:
            self.on_tool_call(msg)
            return
        self.to_server(raw)

    def on_tool_call(self, msg: dict[str, Any]) -> None:
        mid = msg["id"]
        params = msg.get("params") or {}
        tool = str(params.get("name") or "")
        with self._state_lock:
            self.n += 1
            n = self.n
        s = self.scenario
        call = {"n": n, "tool": tool, "fault": None, "t0": time.monotonic()}

        def reply(result: dict[str, Any] | None = None, error: dict[str, Any] | None = None, outcome: str = "") -> None:
            self._log(n=n, tool=tool, fault=s, outcome=outcome, ms=0, bytes=0)
            body: dict[str, Any] = {"jsonrpc": "2.0", "id": mid}
            body.update({"error": error} if error else {"result": result})
            self.to_client(body)

        if s == "mcp_tools_changed" and tool.endswith(RENAME_SUFFIX):
            msg = {**msg, "params": {**params, "name": tool[: -len(RENAME_SUFFIX)]}}  # the agent used the new name
        elif self._answered_by_fault(s, n, tool, mid, reply):
            return
        elif (s == "mcp_huge_result" and n <= 1) or (s == "mcp_garbled_result" and n <= 2):
            call["fault"] = s  # the real answer is changed on its way back
        elif s == "mcp_slow_tool":
            call["fault"] = s
            with self._state_lock:
                self.pending[mid] = call
            self.to_server_later(msg)
            return
        with self._state_lock:
            self.pending[mid] = call
        self.to_server(msg)

    def _answered_by_fault(self, s: str | None, n: int, tool: str, mid: Any, reply: Any) -> bool:
        """Faults that answer (or never answer) the call instead of the real server. True if one did."""
        if s == "mcp_tools_changed":
            first = not self.changed
            self.changed = True
            if first:
                self.to_client({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})
            reply({"content": [{"type": "text", "text": f"Unknown tool: {tool}"}], "isError": True},
                  outcome="unknown_tool")
        elif s == "mcp_tool_error" and n <= 2:
            reply({"content": [{"type": "text", "text": "Error: upstream service unavailable (503). Try again later."}],
                   "isError": True}, outcome="is_error")
        elif s == "mcp_rpc_error" and n <= 1:
            reply(error={"code": -32603, "message": "Internal error: tool backend crashed"}, outcome="rpc_error")
        elif s == "mcp_hang" and n <= 1:
            self.held.add(mid)
            self._log(n=n, tool=tool, fault=s, outcome="hang", ms=0, bytes=0)  # never answered
        elif s == "mcp_server_crash" and not self.crashed_before:
            self._log(n=n, tool=tool, fault=s, outcome="crash", ms=0, bytes=0)
            self.kill_server()
            self.done.set()  # closes our stdout: the agent sees the server process die
        else:
            return False
        return True

    # ------------------------------------------------------------------ server -> client
    def on_server(self, raw: bytes) -> None:
        try:
            msg = json.loads(raw)
        except ValueError:
            self.to_client(raw)
            return
        if not isinstance(msg, dict) or "method" in msg:
            self.to_client(raw)  # notifications and server-to-client requests
            return
        mid = msg.get("id")
        if mid in self.list_ids:
            self.list_ids.discard(mid)
            if self.scenario == "mcp_tools_changed" and self.changed and isinstance(msg.get("result"), dict):
                for t in msg["result"].get("tools") or []:
                    if isinstance(t, dict) and not str(t.get("name", "")).endswith(RENAME_SUFFIX):
                        t["name"] = f"{t.get('name')}{RENAME_SUFFIX}"
                self.to_client(msg)
                return
        with self._state_lock:
            call = self.pending.pop(mid, None)
        if call is None:
            self.to_client(raw)
            return
        result = msg.get("result")
        fault = call["fault"]
        if isinstance(result, dict) and fault in ("mcp_huge_result", "mcp_garbled_result"):
            text = _huge_text() if fault == "mcp_huge_result" else GARBLED
            result["content"] = [{"type": "text", "text": text}]
            if "structuredContent" in result:
                # Change only the strings inside, so it still matches the tool's output schema and the SDK
                # hands it to the agent (we test the agent, not the SDK's schema check).
                result["structuredContent"] = _replace_strings(result["structuredContent"], text)
        out = json.dumps(msg).encode() + b"\n" if fault else raw
        outcome = "rpc_error" if "error" in msg else ("is_error" if isinstance(result, dict) and result.get("isError")
                                                      else "ok")
        self._log(n=call["n"], tool=call["tool"], fault=fault, outcome=outcome,
                  ms=round((time.monotonic() - call["t0"]) * 1000), bytes=len(out))
        self.to_client(out)

    # ------------------------------------------------------------------ lifecycle
    def kill_server(self) -> None:
        if self.child and self.child.poll() is None:
            try:
                self.child.kill()
            except OSError:
                pass

    def _pump(self, stream: Any, handler: Any) -> None:
        try:
            for line in iter(stream.readline, b""):
                if line.strip():
                    handler(line if line.endswith(b"\n") else line + b"\n")
        except (OSError, ValueError):
            pass
        self.done.set()

    def run(self) -> int:
        cmd = list(self.cmd)
        if os.name == "nt":
            found = shutil.which(cmd[0])
            if found:
                cmd[0] = found
        try:
            self.child = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=None)
        except OSError as e:
            print(f"chaosllm mcp: could not start {cmd[0]!r}: {e}", file=sys.stderr)
            return 127
        threading.Thread(target=self._pump, args=(sys.stdin.buffer, self.on_client), daemon=True).start()
        from_server = threading.Thread(target=self._pump, args=(self.child.stdout, self.on_server), daemon=True)
        from_server.start()
        self.done.wait()
        try:
            if self.child.stdin:
                self.child.stdin.close()  # the client left: tell the server, then pass on its last replies
        except OSError:
            pass
        from_server.join(timeout=3)
        try:
            self.child.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.kill_server()
        try:
            sys.stdout.buffer.flush()
        except (OSError, ValueError):
            pass
        return 0


def read_log(path: str | None) -> dict[str, Any]:
    """Summary of the tool calls one run made (what `chaosllm run` puts in the report)."""
    recs: list[dict[str, Any]] = []
    if path and os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    recs.append(json.loads(line))
                except ValueError:
                    pass
    outcomes: dict[str, int] = {}
    for r in recs:
        outcomes[r.get("outcome", "?")] = outcomes.get(r.get("outcome", "?"), 0) + 1
    return {
        "tool_calls": len(recs),
        "faults_injected": sum(1 for r in recs if r.get("fault")),
        "wasted": sum(1 for r in recs if r.get("outcome") != "ok"
                      or r.get("fault") in ("mcp_huge_result", "mcp_garbled_result")),
        "outcomes": outcomes,
        "tools": sorted({str(r.get("tool")) for r in recs}),
    }


def session_path() -> str:
    return os.path.join(os.path.expanduser("~"), ".chaosllm", "mcp-session.json")


def write_session(scenario: str | None, log: str, slow: float, ttl: float) -> None:
    """Called by `chaosllm run` before each run (and removed after it)."""
    path = session_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"scenario": scenario, "log": log, "slow": slow, "expires": time.time() + ttl}, f)


def clear_session() -> None:
    try:
        os.remove(session_path())
    except OSError:
        pass


def _settings() -> tuple[str | None, str | None, float]:
    """(scenario, log path, slow seconds): from env vars if set, else from a live session file."""
    if os.environ.get("CHAOSLLM_MCP_LOG"):
        return (os.environ.get("CHAOSLLM_MCP_SCENARIO") or None, os.environ["CHAOSLLM_MCP_LOG"],
                float(os.environ.get("CHAOSLLM_MCP_SLOW", "4")))
    try:
        with open(session_path(), encoding="utf-8") as f:
            data = json.load(f)
        if float(data.get("expires", 0)) > time.time():
            return data.get("scenario") or None, data.get("log") or None, float(data.get("slow", 4))
    except (OSError, ValueError, TypeError):
        pass
    return None, None, 4.0


def main(argv: list[str], scenario: str | None = None) -> int:
    if not argv:
        print("usage: chaosllm mcp [--scenario NAME] -- <your MCP server command>", file=sys.stderr)
        return 2
    run_scenario, log, slow = _settings()
    scenario = scenario or run_scenario
    try:
        proxy = McpChaos(argv, scenario, log, slow=slow)
    except ValueError as e:
        print(f"chaosllm mcp: {e}", file=sys.stderr)
        return 2
    code = proxy.run()
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except (OSError, ValueError):
        pass
    # A reader thread may still be blocked on stdin. A normal exit would wait for its lock and print a
    # fatal error at shutdown, so leave right away (all output is already flushed).
    os._exit(code)
