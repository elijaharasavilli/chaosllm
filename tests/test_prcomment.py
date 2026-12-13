"""The pull request comment: created once, then updated on each push with the score change."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from chaosllm import prcomment as P


class FakeGitHub:
    def __init__(self, status=200):
        self.comments: list[dict] = []
        self.status = status
        gh = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, obj):
                raw = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _body(self):
                return json.loads(self.rfile.read(int(self.headers["Content-Length"])))

            def do_GET(self):
                assert self.headers["Authorization"] == "Bearer tok"
                if gh.status != 200:
                    return self._send(gh.status, {"message": "Resource not accessible by integration"})
                self._send(200, gh.comments if "page=1" in self.path or "page" not in self.path else [])

            def do_POST(self):
                assert self.path == "/repos/me/app/issues/7/comments"
                gh.comments.append({"id": len(gh.comments) + 1, "body": self._body()["body"]})
                self._send(201, gh.comments[-1])

            def do_PATCH(self):
                cid = int(self.path.rsplit("/", 1)[1])
                gh.comments[cid - 1]["body"] = self._body()["body"]
                self._send(200, gh.comments[cid - 1])

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self):
        self.server.shutdown()


def report(score, grade, failed=0):
    results = [{"title": f"S{i}", "verdict": "CRASHED" if i < failed else "RECOVERED", "passed": i >= failed,
                "fix": "Retry | backoff"} for i in range(4)]
    return {"score": score, "grade": grade, "results": results, "total_calls": 20, "wasted_calls": 5,
            "tool_calls": 3, "tool_wasted": 1, "aborted": ""}


@pytest.fixture
def gh_env(tmp_path, monkeypatch):
    gh = FakeGitHub()
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"pull_request": {"number": 7}}), encoding="utf-8")
    for k, v in {"GITHUB_TOKEN": "tok", "GITHUB_REPOSITORY": "me/app", "GITHUB_EVENT_PATH": str(event),
                 "GITHUB_API_URL": gh.url, "GITHUB_RUN_ID": "99"}.items():
        monkeypatch.setenv(k, v)
    yield gh, tmp_path
    gh.close()


def _write(tmp_path, rep):
    p = tmp_path / "chaos-report.json"
    p.write_text(json.dumps(rep), encoding="utf-8")
    return str(p)


def test_created_then_updated_with_the_change(gh_env, capsys):
    gh, tmp = gh_env
    assert P.main(_write(tmp, report(50, "D", failed=2))) == 0
    assert len(gh.comments) == 1
    first = gh.comments[0]["body"]
    assert "**50/100 (D)** ❌" in first and "2/4 scenarios passed" in first and "Retry \\| backoff" in first
    assert "20 AI calls, 5 wasted" in first and "3 MCP tool calls, 1 wasted" in first
    assert "actions/runs/99" in first and "from" not in first.split("\n")[1]
    assert P.main(_write(tmp, report(100, "A"))) == 0
    assert len(gh.comments) == 1  # same comment, updated
    body = gh.comments[0]["body"]
    assert "**100/100 (A)** ✅" in body and "up 50 from 50 ⬆️" in body and "Every scenario passed" in body
    assert P.main(_write(tmp, report(75, "B", failed=1))) == 0
    assert "down 25 from 100 ⬇️" in gh.comments[0]["body"]
    assert "comment updated" in capsys.readouterr().out


def test_no_permission_is_only_a_warning(gh_env, capsys):
    gh, tmp = gh_env
    gh.status = 403
    assert P.main(_write(tmp, report(90, "A"))) == 0
    out = capsys.readouterr().out
    assert "::warning::" in out and "pull-requests: write" in out


def test_not_a_pull_request(tmp_path, monkeypatch, capsys):
    event = tmp_path / "e.json"
    event.write_text(json.dumps({"push": {}}), encoding="utf-8")
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.setenv("GITHUB_REPOSITORY", "me/app")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    assert P.main(_write(tmp_path, report(90, "A"))) == 0
    assert "not for a pull request" in capsys.readouterr().out


def test_aborted_report_and_marker_parsing():
    body = P.build({"aborted": "The app never called the proxy."})
    assert "failed before any chaos" in body and P.previous_score(body) is None
    assert P.previous_score(P.build(report(93.3, "A"))) == 93.3
    assert P.previous_score("unrelated comment") is None
