import json
import os
import sys

import pytest

import chaosllm
from chaosllm import report as R
from chaosllm import run_command, run_function
from chaosllm.cli import main
from chaosllm.runner import CRASHED, GRACEFUL_FAIL, HUNG, NOT_TRIGGERED, RECOVERED, WRONG_OUTPUT

QUICK = ["rate_limit_burst", "hang", "malformed_tool_args", "unknown_tool", "no_choices", "truncated_stream",
         "quota_exhausted", "model_retired"]


def verdicts(rep):
    return {r.name: r.verdict for r in rep.results}


def test_tutorial_agent_breaks(example):
    rep = run_command(example("tutorial_agent.py"), QUICK, timeout=30, expect_output=r"ANSWER: \w",
                      options=chaosllm.Options(retry_after=0.2))
    v = verdicts(rep)
    assert rep.baseline.verdict == RECOVERED
    assert v["hang"] == HUNG
    assert v["malformed_tool_args"] == CRASHED and v["unknown_tool"] == CRASHED and v["no_choices"] == CRASHED
    assert v["truncated_stream"] == NOT_TRIGGERED  # the tutorial agent does not stream
    assert v["model_retired"] == CRASHED and v["quota_exhausted"] == CRASHED
    assert rep.grade in ("D", "F")


def test_robust_agent_passes(example, monkeypatch):
    monkeypatch.setenv("AGENT_TIMEOUT", "1.5")
    rep = run_command(example("robust_agent.py"), QUICK, timeout=25, expect_output=r"ANSWER: \w",
                      options=chaosllm.Options(retry_after=0.2))
    v = verdicts(rep)
    assert all(r.passed for r in rep.results), v
    assert v["quota_exhausted"] == GRACEFUL_FAIL and v["truncated_stream"] == RECOVERED
    rl = next(r for r in rep.results if r.name == "rate_limit_burst")
    assert all(c.ok for c in rl.checks) and any(c.name == "respects Retry-After" for c in rl.checks)
    assert rep.score == 100 and rep.grade == "A"


def test_baseline_abort_when_app_ignores_proxy():
    rep = run_command(f'"{sys.executable}" -c "print(1)"', ["internal_error"], timeout=10)
    assert rep.aborted and "OPENAI_BASE_URL" in rep.aborted and rep.results == []
    assert rep.grade == "-"


def test_wrong_output_and_env_template(tmp_path):
    script = tmp_path / "app.py"
    script.write_text(
        "import os, httpx\n"
        "r = httpx.post(os.environ['MY_URL'] + '/chat/completions', json={'model':'m','messages':[]}, timeout=5)\n"
        "print('status', r.status_code)\n")
    rep = run_command(f'"{sys.executable}" "{script}"', ["internal_error"], timeout=10,
                      env=["MY_URL={url}"], expect_output="status 200")
    assert rep.results[0].verdict == WRONG_OUTPUT  # exit 0, but it printed 'status 500'


def test_run_function_graceful_crash_and_hang():
    import httpx

    class Friendly(Exception):
        pass

    def app(url):
        r = httpx.post(url + "/chat/completions", json={"model": "m", "messages": []}, timeout=1)
        if r.status_code != 200:
            raise Friendly("service busy")
        return r.json()["choices"][0]["message"]["content"]

    rep = run_function(app, ["full_outage", "internal_error", "hang"], graceful=(Friendly,), timeout=5)
    v = verdicts(rep)
    assert v["full_outage"] == GRACEFUL_FAIL and v["internal_error"] == GRACEFUL_FAIL
    assert v["hang"] == CRASHED  # httpx.ReadTimeout is not in `graceful`
    assert rep.results[1].points == 0.5  # graceful when recovery was expected = half marks

    def stuck(url):
        import time
        time.sleep(30)

    rep2 = run_function(stuck, ["hang"], timeout=0.5)
    assert rep2.aborted  # even the baseline hangs


def test_reports_render_and_escape(example, tmp_path):
    rep = run_command(example("tutorial_agent.py") + ' "<script>"', ["internal_error", "unknown_tool"], timeout=10)
    html = R.to_html(rep)
    assert "<script>" not in html and "&lt;script&gt;" in html
    assert "Hallucinated tool" in html and "<b>Fix.</b>" in html
    md = R.to_markdown(rep)
    assert "| Scenario |" in md and "How to fix" in md
    data = json.loads(R.to_json(rep))
    assert data["counted"] == 2 and "grade" in data
    assert "Resilience score" in R.to_text(rep, color=False)
    with pytest.raises(ValueError):
        R.write(rep, str(tmp_path / "x.txt"))


def test_cli(example, tmp_path, capsys):
    assert main(["list"]) == 0
    assert "rate_limit_burst" in capsys.readouterr().out
    assert main(["run", example("tutorial_agent.py"), "-s", "nope"]) == 2
    html, js = tmp_path / "r.html", tmp_path / "r.json"
    code = main(["run", example("tutorial_agent.py"), "-s", "internal_error,unknown_tool", "-t", "10",
                 "-o", str(html), "-o", str(js), "--fail-under", "90"])
    assert code == 1  # unknown_tool crashes the tutorial agent -> below 90
    assert html.exists() and json.loads(js.read_text(encoding="utf-8"))["passed"] == 1
    out = capsys.readouterr().out
    assert "Resilience score: 50/100" in out
    assert main(["run", example("tutorial_agent.py"), "-s", "internal_error", "-t", "10"]) == 0
    assert main(["run", f'"{sys.executable}" -c "print(1)"', "-s", "internal_error"]) == 2
    assert main(["run", "x", "--mode", "passthrough"]) == 2


def test_pytest_fixture(chaosllm):
    import httpx
    with chaosllm("internal_error") as p:
        assert httpx.post(p.url + "/chat/completions", json={"model": "m", "messages": []}).status_code == 500


def test_scenario_resolution():
    assert len(chaosllm.resolve("all")) == 16  # the AI API scenarios; MCP ones are added when the app uses MCP
    assert len(chaosllm.resolve("everything")) == len(chaosllm.SCENARIOS) == 36
    assert [s.name for s in chaosllm.resolve("hang, empty_reply")] == ["hang", "empty_reply"]
    assert len(chaosllm.resolve("quick")) == 6
    assert len(chaosllm.resolve("web,rag,web_hang")) == 12  # groups mix, and nothing runs twice
    with pytest.raises(KeyError):
        chaosllm.resolve(["hang", "nope"])
    assert os.path.basename(chaosllm.__file__) == "__init__.py"
