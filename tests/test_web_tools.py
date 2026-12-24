"""Web tools and document search: the proxy in front of them, the 12 scenarios, and the RAG examples."""
import json
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest

import chaosllm
from chaosllm import Tool, ToolChaos, run_command
from chaosllm import report as R
from chaosllm import tool_faults as T
from chaosllm.runner import CRASHED, HUNG, NOT_TRIGGERED, RECOVERED
from chaosllm.scenarios import RAG_SCENARIOS, WEB_SCENARIOS, Options, extras

ROOT = Path(__file__).resolve().parent.parent
RECORDING = str(ROOT / "examples" / "rag_agent.recording.json")


@pytest.fixture
def backend():
    """A tiny web service that repeats what it was sent."""
    class Echo(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            if self.path.startswith("/go"):
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{self.server.server_address[1]}/there")
                self.end_headers()
                return
            raw = json.dumps({"method": self.command, "path": self.path, "body": body.decode(),
                              "key": self.headers.get("X-Api-Key"), "total": 1,
                              "hits": [{"id": 1, "text": "hello"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Set-Cookie", "a=1")
            self.send_header("Set-Cookie", "b=2")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(raw)

        do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_GET

    server = ThreadingHTTPServer(("127.0.0.1", 0), Echo)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def chaos(url, name=None, kind="tool", **opts):
    faults = chaosllm.SCENARIOS[name].faults(Options(**opts)) if name else []
    return ToolChaos([Tool.parse(f"API={url}", kind)], faults)


def test_healthy_calls_pass_through_unchanged(backend):
    with chaos(backend + "/v1/") as t:
        base = t.url("API")
        assert base.endswith("/v1") and t.env() == {"API": base}
        for method in ("GET", "POST", "PUT", "PATCH", "DELETE"):
            r = httpx.request(method, base + "/x?q=a%20b&n=1", content=b"payload", headers={"X-Api-Key": "k"})
            assert r.json() == {"method": method, "path": "/v1/x?q=a%20b&n=1", "body": "payload", "key": "k",
                                "total": 1, "hits": [{"id": 1, "text": "hello"}]}
        assert r.headers.get_list("set-cookie") == ["a=1", "b=2"]
        assert httpx.head(base).content == b""
        assert httpx.post(base, content=iter([b"ab", b"cd"])).json()["body"] == "abcd"  # chunked upload
        moved = httpx.get(base.replace("/v1", "") + "/go")
        assert moved.headers["location"] == base.replace("/v1", "") + "/there"  # stays inside ChaosLLM
        st = t.stats()
    assert st["tool_calls"] == 8 and st["faults_injected"] == st["wasted"] == 0


def test_each_web_fault(backend):
    def first(name, n=1, timeout=5.0, **opts):
        with chaos(backend, name, **opts) as t:
            out = []
            for _ in range(n):
                try:
                    out.append(httpx.get(t.url("API"), timeout=timeout))
                except httpx.HTTPError as e:
                    out.append(type(e).__name__)
            return out, t.stats()

    replies, st = first("web_tool_error", 3)
    assert [r.status_code for r in replies] == [503, 503, 200] and st["wasted"] == 2
    replies, st = first("web_rate_limit", 3, retry_after=60)  # 60 s: no laptop is slow enough to wait it by accident
    assert replies[0].headers["retry-after"] == "60"
    assert (st["retry_after_given"], st["retry_after_respected"]) == (2, 0)  # it did not wait
    with chaos(backend, "web_rate_limit", retry_after=0.2) as t:  # and a client that does wait
        for _ in range(3):
            if httpx.get(t.url("API")).status_code == 429:
                time.sleep(0.25)
        assert t.stats()["retry_after_respected"] == 2
    replies, st = first("web_hang", 2, timeout=1.5)
    assert replies[0] == "ReadTimeout" and replies[1].status_code == 200
    replies, _ = first("web_drop", 2)
    assert isinstance(replies[0], str) and replies[1].status_code == 200
    replies, _ = first("web_html_page")
    assert replies[0].status_code == 200 and "<h1>" in replies[0].text
    replies, _ = first("web_huge_result", 2)
    assert len(replies[0].content) > 900_000 and replies[0].json()["hits"][0]["id"] == 1 and len(replies[1].content) < 999
    replies, _ = first("web_tool_down", 4)
    assert {r.status_code for r in replies} == {503}
    start = time.monotonic()
    first("web_slow_tool", slow_seconds=0.4)
    assert time.monotonic() - start >= 0.4


def test_search_faults_leave_index_calls_alone(backend):
    with chaos(backend, "rag_index_missing", "search") as t:
        url = t.url("API")
        assert httpx.get(url + "/collections/docs").status_code == 200
        assert httpx.put(url + "/collections/docs/points", json={}).status_code == 200
        assert httpx.post(url + "/collections/docs/upsert", json={}).status_code == 200
        assert httpx.post(url + "/collections/docs/points/search", json={}).status_code == 404
        assert httpx.get(url + "/find?q=x").status_code == 404
        assert t.stats()["searches"] == t.stats()["faults_injected"] == 2
    with chaos(backend, "web_hang", "search") as t:  # also for web faults: setting up the index must work
        assert httpx.get(t.url("API") + "/collections", timeout=2).status_code == 200


@pytest.mark.parametrize("name, data, empty, blank", [
    ("qdrant", {"result": [{"id": 1, "score": 0.5, "payload": {"text": "a", "page": 2}}], "status": "ok"},
     {"result": [], "status": "ok"},
     {"result": [{"id": 1, "score": 0.5, "payload": {"text": None, "page": 2}}], "status": "ok"}),
    ("chroma", {"ids": [["1", "2"]], "documents": [["a", "b"]], "distances": [[0.1, 0.2]]},
     {"ids": [[]], "documents": [[]], "distances": [[]]},
     {"ids": [["1", "2"]], "documents": [[None, "b"]], "distances": [[0.1, 0.2]]}),
    ("elasticsearch", {"hits": {"total": {"value": 2, "relation": "eq"}, "hits": [{"_source": {"content": "a"}}]}},
     {"hits": {"total": {"value": 0, "relation": "eq"}, "hits": []}},
     {"hits": {"total": {"value": 2, "relation": "eq"}, "hits": [{"_source": {"content": None}}]}}),
])
def test_search_replies_of_real_databases(name, data, empty, blank):
    reply = T.Reply(200, "application/json", json.dumps(data).encode())
    assert json.loads(T.no_results(reply).body) == empty
    assert json.loads(T.blank_document(reply).body) == blank


def test_changes_survive_odd_replies():
    text = T.Reply(200, "text/plain", b"plain")
    assert T.no_results(text) is text and T.blank_document(text) is text
    assert len(T.huge(text).body) >= T.HUGE_BYTES and len(T.huge(T.Reply(200, "text/plain", b"")).body) >= T.HUGE_BYTES
    assert len(T.huge(T.Reply(200, "application/json", b'{"n": 1}')).body) >= T.HUGE_BYTES


def test_tool_option_mistakes_are_explained(monkeypatch):
    monkeypatch.setenv("SET_URL", "https://api.example.com/v2")
    assert Tool.parse("SET_URL") == Tool("SET_URL", "tool", "https://api.example.com", "/v2")
    monkeypatch.delenv("NOT_SET", raising=False)
    for spec, message in (("NOT_SET", "is not set here"), ("X=ftp://a", "http://"), ("a b=http://x", "NAME=")):
        with pytest.raises(ValueError, match=message):
            Tool.parse(spec)
    with pytest.raises(ValueError, match="given twice"):
        run_command("python x.py", ["hang"], tools=["A=http://x"], search=["A=http://y"])


def test_extras_follow_what_the_app_uses():
    none = {"mcp": False, "web": False, "search": False, "embeddings": False}
    assert extras(False, **none) == []
    assert extras(False, **{**none, "web": True}) == list(WEB_SCENARIOS)
    assert len(extras(False, **dict.fromkeys(none, True))) == 8 + len(WEB_SCENARIOS) + len(RAG_SCENARIOS) == 20
    assert set(extras(True, **dict.fromkeys(none, True))) <= set(chaosllm.SCENARIOS)


# ------------------------------------------------------------------ whole apps
def test_unreachable_and_unused_tools_are_reported(tmp_path):
    app = tmp_path / "app.py"
    app.write_text("import os, httpx\nhttpx.post(os.environ['OPENAI_BASE_URL'] + '/chat/completions', json={'messages': []})\n"
                   "if os.environ.get('CALL'): httpx.get(os.environ['API'])\n")
    cmd = f'"{sys.executable}" "{app}"'
    rep = run_command(cmd, ["internal_error"], tools=["API=http://127.0.0.1:9"], timeout=20)
    assert not rep.aborted and "API was never called" in rep.notes[0] and rep.notes[0] in R.to_text(rep, False)
    rep = run_command(cmd, ["internal_error"], tools=["API=http://127.0.0.1:9"], env=["CALL=1"], timeout=20)
    assert "could not reach the real address of API" in rep.aborted


def test_rag_examples_offline(example, monkeypatch):
    names = [*WEB_SCENARIOS, *RAG_SCENARIOS]
    opts = Options(slow_seconds=0.3, retry_after=0.3)
    bad = run_command(example("rag_tutorial_agent.py"), names, replay=RECORDING, timeout=15, options=opts,
                      expect_output=r"ANSWER: \w")
    got = {r.name: r.verdict for r in bad.results}
    assert got["web_hang"] == HUNG and got["rag_no_results"] == got["rag_blank_document"] == CRASHED
    assert got["web_slow_tool"] == got["rag_embeddings_error"] == RECOVERED and bad.grade == "F"
    monkeypatch.setenv("AGENT_TOOL_TIMEOUT", "2")
    good = run_command(example("rag_agent.py"), names, replay=RECORDING, timeout=40, options=opts,
                       expect_output=r"ANSWER: \w")
    assert good.score == 100 and NOT_TRIGGERED not in {r.verdict for r in good.results}, [
        (r.name, r.verdict, r.checks) for r in good.results if not r.passed]
    assert good.web_calls > 20 and good.replayed["missing"] == 0
    html = R.to_html(good)
    assert "web tool calls" in html and "Replayed a recorded run" in html


def test_verify_tests_the_same_way_again(example, tmp_path, capsys):
    from chaosllm.cli import main
    before = tmp_path / "before.json"
    scen = ["-s", "rag_no_results,web_html_page"]
    assert main(["run", example("rag_tutorial_agent.py"), "--replay", RECORDING, *scen, "-t", "20", "-o", str(before)]) == 0
    assert json.loads(before.read_text(encoding="utf-8"))["setup"] == {"tools": [], "search": [], "mcp": [], "replay": RECORDING}
    assert main(["verify", "--before", str(before), "--app", example("rag_agent.py")]) == 0
    assert "Score 0 → 100" in capsys.readouterr().out


def test_a_password_in_an_address_stays_out_of_the_report():
    from chaosllm.wiring import Wiring
    w = Wiring.build("mock", None, ["A=https://user:pass@x.example/v1", "B=https://y.example/v1"], None, None)
    assert w.to_setup(None)["tools"] == ["A", "B=https://y.example/v1"]


def test_example_tool_server_live(example):
    server = subprocess.Popen([sys.executable, str(ROOT / "examples" / "tool_server.py"), "0"],
                              stdout=subprocess.PIPE, text=True)
    try:
        url = next(w for w in server.stdout.readline().split() if w.startswith("http"))
        rep = run_command(example("rag_agent.py"), ["web_tool_error", "rag_blank_document"], timeout=40,
                          tools=[f"WEATHER_URL={url}"], search=[f"SEARCH_URL={url}"], expect_output=r"ANSWER: \w")
        assert rep.mode == "mock" and rep.score == 100
    finally:
        server.kill()
        server.communicate()
