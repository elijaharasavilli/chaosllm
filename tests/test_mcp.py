"""MCP chaos: the stdio proxy (`chaosllm mcp`), its 8 scenarios, and scoring through `chaosllm run`."""
import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from chaosllm import run_command
from chaosllm.mcp_proxy import MCP_FAULTS, read_log
from chaosllm.scenarios import MCP_SCENARIOS, resolve

ROOT = Path(__file__).resolve().parent.parent
RAW = str(Path(__file__).parent / "raw_mcp_server.py")


class Client:
    """Talks raw JSON-RPC lines to `chaosllm mcp -- python raw_mcp_server.py`."""

    def __init__(self, tmp_path, scenario=None, env_extra=None, use_env=True):
        self.log = str(tmp_path / "log.jsonl")
        env = {k: v for k, v in os.environ.items() if not k.startswith("CHAOSLLM_MCP")}
        env["HOME"] = env["USERPROFILE"] = str(tmp_path)  # isolate the ~/.chaosllm session file
        if use_env:
            env["CHAOSLLM_MCP_LOG"] = self.log
            if scenario:
                env["CHAOSLLM_MCP_SCENARIO"] = scenario
        env.update(env_extra or {})
        self.p = subprocess.Popen([sys.executable, "-m", "chaosllm", "mcp", "--", sys.executable, RAW],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env)
        self.q: queue.Queue = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        self.next_id = 0
        self.send("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t"}})
        assert self.get()["result"]["serverInfo"]["name"] == "raw"

    def _read(self):
        for line in self.p.stdout:
            self.q.put(json.loads(line))
        self.q.put(None)  # EOF

    def send(self, method, params=None, notify=False):
        msg = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not notify:
            self.next_id += 1
            msg["id"] = self.next_id
        self.p.stdin.write((json.dumps(msg) + "\n").encode())
        self.p.stdin.flush()
        return msg.get("id")

    def get(self, timeout=10.0):
        return self.q.get(timeout=timeout)

    def call(self, name="get_weather", timeout=10.0):
        self.send("tools/call", {"name": name, "arguments": {"city": "Pune"}})
        return self.get(timeout)

    def close(self):
        try:
            self.p.stdin.close()
        except OSError:
            pass
        try:
            self.p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.p.kill()


def test_every_mcp_scenario_has_a_fault():
    assert set(MCP_SCENARIOS) == set(MCP_FAULTS) and len(MCP_SCENARIOS) == 8
    assert [s.name for s in resolve("mcp")] == list(MCP_SCENARIOS)
    assert all(s.layer == "mcp" for s in resolve("mcp")) and all(s.layer == "llm" for s in resolve("all"))
    assert set(s.name for s in resolve("everything")) >= {s.name for s in resolve("all") + resolve("mcp")}


def test_passthrough_without_a_scenario(tmp_path):
    c = Client(tmp_path)
    r = c.call()
    assert r["result"]["content"][0]["text"] == '{"city": "Pune", "temp_c": 21}'
    c.close()
    assert read_log(c.log) == {"tool_calls": 1, "faults_injected": 0, "wasted": 0, "outcomes": {"ok": 1},
                               "tools": ["get_weather"]}


def test_tool_error_then_recovers(tmp_path):
    c = Client(tmp_path, "mcp_tool_error")
    assert [c.call()["result"].get("isError") for _ in range(3)] == [True, True, None]
    c.close()
    assert read_log(c.log)["faults_injected"] == 2


def test_rpc_error(tmp_path):
    c = Client(tmp_path, "mcp_rpc_error")
    assert c.call()["error"]["code"] == -32603
    assert "result" in c.call()
    c.close()


def test_hang_never_answers_and_drops_the_cancel(tmp_path):
    c = Client(tmp_path, "mcp_hang")
    first = c.send("tools/call", {"name": "get_weather", "arguments": {"city": "Pune"}})
    with pytest.raises(queue.Empty):
        c.get(timeout=1.0)
    c.send("notifications/cancelled", {"requestId": first}, notify=True)
    r = c.call()
    assert r["id"] == first + 1 and "result" in r
    c.close()
    assert read_log(c.log)["outcomes"] == {"hang": 1, "ok": 1}


def test_slow_tool(tmp_path):
    c = Client(tmp_path, "mcp_slow_tool", {"CHAOSLLM_MCP_SLOW": "0.6"})
    t = time.monotonic()
    assert "result" in c.call()
    assert time.monotonic() - t >= 0.5
    c.close()


def test_huge_result_keeps_the_schema_shape(tmp_path):
    c = Client(tmp_path, "mcp_huge_result")
    r = c.call()["result"]
    assert len(r["content"][0]["text"]) > 900_000
    assert len(r["structuredContent"]["result"]) > 900_000 and r["structuredContent"]["temp_c"] == 21
    assert len(c.call()["result"]["content"][0]["text"]) < 100  # only the first call
    c.close()
    assert read_log(c.log)["wasted"] == 1


def test_garbled_result(tmp_path):
    c = Client(tmp_path, "mcp_garbled_result")
    text = c.call()["result"]["content"][0]["text"]
    with pytest.raises(json.JSONDecodeError):
        json.loads(text)
    c.close()


def test_tools_changed(tmp_path):
    c = Client(tmp_path, "mcp_tools_changed")
    c.send("tools/call", {"name": "get_weather", "arguments": {"city": "Pune"}})
    note, err = c.get(), c.get()
    assert note["method"] == "notifications/tools/list_changed"
    assert err["result"]["isError"] and "Unknown tool" in err["result"]["content"][0]["text"]
    c.send("tools/list")
    assert [t["name"] for t in c.get()["result"]["tools"]] == ["get_weather_v2"]
    assert c.call("get_weather_v2")["result"]["content"][0]["text"].startswith('{"city"')  # renamed back
    c.close()


def test_server_crash_closes_the_pipe_once_per_run(tmp_path):
    c = Client(tmp_path, "mcp_server_crash")
    c.send("tools/call", {"name": "get_weather", "arguments": {"city": "Pune"}})
    assert c.get() is None  # EOF: the "server" died
    c.p.wait(timeout=10)
    # The agent restarts the server: the second process must not crash again (counted per run, not process)
    c2 = Client(tmp_path, "mcp_server_crash")
    assert "result" in c2.call()
    c2.close()
    assert read_log(c.log)["outcomes"] == {"crash": 1, "ok": 1}


def test_session_file_reaches_servers_started_with_no_env(tmp_path, monkeypatch):
    """The MCP Python SDK starts servers with only HOME, PATH and a few others."""
    from chaosllm import mcp_proxy
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    mcp_proxy.write_session("mcp_rpc_error", str(tmp_path / "s.jsonl"), 4, ttl=60)
    c = Client(tmp_path, use_env=False)
    assert c.call()["error"]["code"] == -32603
    c.close()
    assert read_log(str(tmp_path / "s.jsonl"))["faults_injected"] == 1
    mcp_proxy.write_session("mcp_rpc_error", str(tmp_path / "s.jsonl"), 4, ttl=-1)  # expired: ignored
    c = Client(tmp_path, use_env=False)
    assert "result" in c.call()
    c.close()
    mcp_proxy.clear_session()


# ------------------------------------------------------------------ end to end with the real MCP SDK
mcp_sdk = pytest.importorskip("mcp")
AGENT = f'"{sys.executable}" "{ROOT / "examples" / "mcp_agent.py"}"'
TUTORIAL = f'"{sys.executable}" "{ROOT / "examples" / "mcp_tutorial_agent.py"}"'


def test_hardened_mcp_agent_scores_100():
    rep = run_command(AGENT, "mcp", timeout=40, expect_output=r"ANSWER: \w")
    assert not rep.aborted and rep.score == 100, [(r.name, r.verdict, r.stderr_tail[-300:]) for r in rep.results]
    assert rep.tool_calls > 8 and rep.tool_wasted > 0
    assert rep.to_dict()["tool_calls"] == rep.tool_calls


def test_tutorial_mcp_agent_fails():
    rep = run_command(TUTORIAL, ["mcp_tool_error", "mcp_server_crash", "mcp_garbled_result"], timeout=30,
                      expect_output=r"ANSWER: \w")
    assert rep.score == 0 and all(r.verdict == "CRASHED" for r in rep.results)


def test_mcp_scenarios_are_added_automatically(tmp_path):
    rep = run_command(AGENT, "quick", timeout=40, expect_output=r"ANSWER: \w")
    names = [r.name for r in rep.results]
    assert names[-3:] == ["mcp_tool_error", "mcp_hang", "mcp_server_crash"] and len(names) == 9
    assert rep.score == 100


def test_uncut_huge_result_fails_the_check(tmp_path):
    """An agent that finishes but sends 1 MB of tool output to the model must not pass."""
    script = tmp_path / "lazy.py"
    script.write_text(f'''
import json, os, subprocess, sys, httpx
p = subprocess.Popen([sys.executable, "-m", "chaosllm", "mcp", "--", sys.executable, {RAW!r}],
                     stdin=subprocess.PIPE, stdout=subprocess.PIPE)
def rpc(i, method, params):
    p.stdin.write((json.dumps({{"jsonrpc": "2.0", "id": i, "method": method, "params": params}}) + "\\n").encode())
    p.stdin.flush()
    return json.loads(p.stdout.readline())
rpc(1, "initialize", {{}})
text = rpc(2, "tools/call", {{"name": "get_weather", "arguments": {{"city": "x"}}}})["result"]["content"][0]["text"]
r = httpx.post(os.environ["OPENAI_BASE_URL"] + "/chat/completions", timeout=30,
               json={{"model": "m", "messages": [{{"role": "user", "content": text}}]}})
print("ANSWER:", r.json()["choices"][0]["message"]["content"])
p.stdin.close()
''', encoding="utf-8")
    rep = run_command(f'"{sys.executable}" "{script}"', ["mcp_huge_result"], timeout=30, expect_output=r"ANSWER: \w")
    [res] = rep.results
    assert res.verdict == "RECOVERED" and not res.passed
    assert any(c.name == "cuts huge tool results" and not c.ok for c in res.checks)


def test_cli_quick_adds_mcp_scenarios(tmp_path, capsys):
    from chaosllm.cli import main
    out = tmp_path / "r.json"
    code = main(["run", AGENT, "-s", "quick", "-t", "40", "--expect", r"ANSWER: \w", "-o", str(out)])
    data = json.loads(out.read_text(encoding="utf-8"))
    assert code == 0 and [r["name"] for r in data["results"]][-3:] == ["mcp_tool_error", "mcp_hang", "mcp_server_crash"]
    assert "MCP tool calls" in capsys.readouterr().out
