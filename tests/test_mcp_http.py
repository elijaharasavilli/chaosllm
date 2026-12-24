"""MCP servers behind a web address: every fault, for servers that answer with JSON and with an event stream."""
import json
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest

from chaosllm import net
from chaosllm.mcp_http import McpHttpServer
from chaosllm.mcp_proxy import read_log
from chaosllm.runner import run_command
from chaosllm.tool_proxy import Tool

EXAMPLES = Path(__file__).parent.parent / "examples"


class Weather(BaseHTTPRequestHandler):
    """A small MCP server. `stream` = answer tool calls as server-sent events, with a progress message first."""

    protocol_version = "HTTP/1.1"
    stream = False
    seen: list = []

    def log_message(self, *a):
        pass

    def do_POST(self):  # noqa: N802
        msg = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.seen.append((msg.get("method"), self.headers.get("Mcp-Session-Id"), self.headers.get("Cookie"),
                          self.headers.get("Authorization")))
        if "id" not in msg:
            return self.reply(b"", 202)
        result = {"initialize": {"serverInfo": {"name": "w"}}, "tools/list": {"tools": [{"name": "get_weather"}]},
                  "tools/call": {"content": [{"type": "text", "text": "21 C"}], "structuredContent": {"t": "21 C"}},
                  }.get(msg["method"], {})
        raw = json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result}).encode()
        if self.stream and msg["method"] == "tools/call":
            note = json.dumps({"jsonrpc": "2.0", "method": "notifications/progress", "params": {}}).encode()
            raw = b"event: message\nid: 1\ndata: " + note + b"\n\nevent: message\nid: 2\ndata: " + raw + b"\n\n"
            return self.reply(raw, 200, "text/event-stream")
        self.reply(raw, 200)

    def do_DELETE(self):  # noqa: N802
        self.seen.append(("DELETE", self.headers.get("Mcp-Session-Id"), None, None))
        self.reply(b"", 200)

    def reply(self, raw, status, ctype="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Mcp-Session-Id", "s1")
        self.send_header("Set-Cookie", "who=me")
        self.end_headers()
        self.wfile.write(raw)


@pytest.fixture(params=[False, True], ids=["json", "events"])
def weather(request):
    handler = type("W", (Weather,), {"stream": request.param, "seen": []})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    server.handler, server.address = handler, f"http://127.0.0.1:{server.server_address[1]}/mcp"
    yield server
    server.shutdown()
    server.server_close()


class Agent:
    def __init__(self, server, scenario=None, log=None, slow=0.3):
        self.proxy = McpHttpServer([Tool.parse(f"M={server.address}", "mcp")], scenario, str(log) if log else None, slow)

    def __enter__(self):
        self.proxy.__enter__()
        self.url = self.proxy.env()["M"]
        return self

    def __exit__(self, *exc):
        self.proxy.__exit__(*exc)

    def ask(self, method, params=None, i=1, timeout=10, session="s1"):
        r = httpx.post(self.url, json={"jsonrpc": "2.0", "id": i, "method": method, "params": params or {}}, timeout=timeout,
                       headers={"Mcp-Session-Id": session, "Authorization": "Bearer t",
                                "Accept": "application/json, text/event-stream"})
        self.last = r
        if "event-stream" in r.headers.get("content-type", ""):
            return [json.loads(line[5:]) for line in r.text.splitlines() if line.startswith("data:")]
        return [r.json()]

    def call(self, i=1, name="get_weather", **k):
        return self.ask("tools/call", {"name": name}, i, **k)[-1]


def test_without_a_scenario_everything_passes_through(weather, tmp_path):
    log = tmp_path / "log"
    with Agent(weather, log=log) as a:
        assert a.ask("initialize")[0]["result"]["serverInfo"]["name"] == "w"
        assert a.last.headers["mcp-session-id"] == "s1"
        got = a.ask("tools/call", {"name": "get_weather"})
        assert got[-1]["result"]["content"][0]["text"] == "21 C"
        assert len(got) == (2 if weather.handler.stream else 1)  # the progress message arrives too
        r = httpx.post(a.url, json={"jsonrpc": "2.0", "method": "notifications/initialized"})
        assert r.status_code == 202
        assert httpx.delete(a.url, headers={"Mcp-Session-Id": "s1"}).status_code == 200
    assert ("DELETE", "s1", None, None) in weather.handler.seen
    assert all(s[3] == "Bearer t" for s in weather.handler.seen if s[0] == "tools/call")
    assert read_log(str(log)) == {"tool_calls": 1, "faults_injected": 0, "wasted": 0, "outcomes": {"ok": 1},
                                  "tools": ["get_weather"]}


def test_a_cookie_of_one_answer_never_travels_to_the_next_request(weather):
    with Agent(weather) as a:
        for i in range(3):
            a.call(i)
    assert {s[2] for s in weather.handler.seen} == {None}


def test_errors_come_and_go(weather, tmp_path):
    with Agent(weather, "mcp_tool_error", tmp_path / "log") as a:
        assert [a.call(i)["result"].get("isError") for i in range(3)] == [True, True, None]
    with Agent(weather, "mcp_rpc_error", tmp_path / "log2") as a:
        assert a.call(1)["error"]["code"] == -32603
        assert "result" in a.call(2)


def test_slow_and_hung(weather, tmp_path):
    with Agent(weather, "mcp_slow_tool") as a:
        t = time.monotonic()
        assert "result" in a.call()
        assert time.monotonic() - t >= 0.3
    log = tmp_path / "log"
    with Agent(weather, "mcp_hang", log) as a:
        with pytest.raises(httpx.TimeoutException):
            a.call(1, timeout=0.6)
        assert "result" in a.call(2)  # only the first one hangs
    assert read_log(str(log))["outcomes"] == {"hang": 1, "ok": 1}


def test_huge_and_garbled(weather):
    with Agent(weather, "mcp_huge_result") as a:
        first = a.call(1)["result"]
        assert len(first["content"][0]["text"]) > 900_000 and set(first["structuredContent"]) == {"t"}
        assert a.call(2)["result"]["content"][0]["text"] == "21 C"
    with Agent(weather, "mcp_garbled_result") as a:
        with pytest.raises(ValueError):
            json.loads(a.call(1)["result"]["content"][0]["text"])


def test_renamed_tools(weather, tmp_path):
    with Agent(weather, "mcp_tools_changed", tmp_path / "log") as a:
        assert a.ask("tools/list")[0]["result"]["tools"][0]["name"] == "get_weather"
        got = a.ask("tools/call", {"name": "get_weather"})
        assert [m.get("method") for m in got] == ["notifications/tools/list_changed", None] and got[1]["result"]["isError"]
        new = a.ask("tools/list")[0]["result"]["tools"][0]["name"]
        assert new == "get_weather_v2" and a.call(2, new)["result"]["content"][0]["text"] == "21 C"


def test_a_crash_ends_the_old_session(weather, tmp_path):
    with Agent(weather, "mcp_server_crash", tmp_path / "log") as a:
        a.ask("initialize")
        with pytest.raises(httpx.HTTPError):
            a.call(1)
        a.ask("tools/list")
        assert a.last.status_code == 404  # like a server that was started again
        assert "result" in a.ask("initialize", session="")[0]


def test_a_server_that_is_not_there(capfd):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    dead = type("S", (), {"address": f"http://127.0.0.1:{port}/mcp"})
    with Agent(dead) as a:
        r = httpx.post(a.url, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert r.status_code == 502 and "could not reach M" in r.json()["error"]


def test_a_whole_run_adds_the_mcp_scenarios(weather, tmp_path):
    app = tmp_path / "app.py"
    app.write_text("""
import json, os, httpx
ask = {"model": "m", "messages": [{"role": "user", "content": "hi"}]}
httpx.post(os.environ["OPENAI_BASE_URL"] + "/chat/completions", json=ask).raise_for_status()
call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "get_weather"}}
print("ANSWER:", len(httpx.post(os.environ["WEATHER_MCP"], json=call, timeout=2).text) > 0)
""", encoding="utf-8")
    rep = run_command(f'"{sys.executable}" "{app}"', "quick", timeout=20, mcp=[f"WEATHER_MCP={weather.address}"])
    names = {r.name for r in rep.results}
    assert {"mcp_tool_error", "mcp_hang", "mcp_server_crash"} <= names
    assert rep.to_dict()["setup"]["mcp"] == [f"WEATHER_MCP={weather.address}"]


def test_the_same_name_twice_is_an_error():
    with pytest.raises(ValueError, match="given twice"):
        run_command("python x.py", tools=["A=http://x"], mcp=["A=http://y/mcp"])
    with pytest.raises(ValueError, match="--mcp needs"):
        run_command("python x.py", mcp=["http://y/mcp"])


def test_the_official_sdk_survives_every_fault_over_http():
    pytest.importorskip("mcp")
    import subprocess
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = subprocess.Popen([sys.executable, str(EXAMPLES / "mcp_weather_server.py"), str(port)],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(300):
            try:
                socket.create_connection(("127.0.0.1", port), 1).close()
                break
            except OSError:
                time.sleep(0.1)
        rep = run_command(f'"{sys.executable}" "{EXAMPLES / "mcp_agent.py"}"', "mcp", timeout=90, expect_output=r"ANSWER: \w",
                          mcp=[f"WEATHER_MCP_URL=http://127.0.0.1:{port}/mcp"])
    finally:
        server.kill()
    assert rep.score == 100, [(r.name, r.verdict, r.stderr_tail[-400:]) for r in rep.results if not r.passed]


def test_one_connection_is_used_for_many_calls():
    """The reason for net.py: a new connection for each call cost 0.75 s on a real laptop."""
    opened = []

    class Count(Weather):
        def setup(self):
            opened.append(1)
            super().setup()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Count)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        for i in range(5):
            r = net.client().post(f"http://127.0.0.1:{server.server_address[1]}/",
                                  json={"jsonrpc": "2.0", "id": i, "method": "tools/list"})
            assert r.status_code == 200
        assert len(opened) == 1
    finally:
        server.shutdown()
        server.server_close()
