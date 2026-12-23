"""v0.2 extras: wasted calls, score badge, chaosllm init, live dashboard, GitHub Action file."""
import json
import re
import sys
from pathlib import Path

import httpx
import pytest

from chaosllm import ChaosProxy, contract, run_command
from chaosllm import badge as B
from chaosllm.cli import main
from chaosllm.initcmd import init
from chaosllm.scenarios import Options, resolve

ROOT = Path(__file__).resolve().parent.parent
CALL = {"model": "gpt-x", "messages": [{"role": "user", "content": "hi"}]}


def _faults(names):
    out = []
    for s in resolve(names):
        out += s.faults(Options())
    return out


# ------------------------------------------------------------------ wasted calls
def test_wasted_calls_counts_failed_calls():
    with ChaosProxy(_faults("rate_limit_burst")) as p:
        for _ in range(5):
            httpx.post(p.url + "/chat/completions", json=CALL)
        st = p.stats()
    assert st.requests == 5 and st.wasted_calls == 3 and st.healthy_answers == 2


def test_report_shows_wasted_and_extra_calls(tmp_path):
    cmd = f'"{sys.executable}" "{ROOT / "examples" / "robust_agent.py"}"'
    rep = run_command(cmd, ["rate_limit_burst", "server_flaky"], timeout=40, expect_output=r"ANSWER: \w")
    assert rep.total_calls > 0 and rep.wasted_calls > 0 and rep.extra_calls > 0
    d = rep.to_dict()
    assert d["wasted_calls"] == rep.wasted_calls and d["total_calls"] == rep.total_calls
    from chaosllm import report as R
    assert "wasted" in R.to_text(rep, False) and "wasted" in R.to_markdown(rep) and "wasted" in R.to_html(rep)


# ------------------------------------------------------------------ badge
@pytest.fixture(scope="module")
def good_report():
    cmd = f'"{sys.executable}" "{ROOT / "examples" / "robust_agent.py"}"'
    return run_command(cmd, ["rate_limit_burst"], timeout=40, expect_output=r"ANSWER: \w")


def test_badge_svg_and_json(good_report, tmp_path):
    svg = B.to_svg(good_report)
    assert svg.startswith("<svg") and "chaos score" in svg and "100/100 (A)" in svg and svg.count("<svg") == 1
    data = json.loads(B.to_shields_json(good_report))
    assert data == {"schemaVersion": 1, "label": "chaos score", "message": "100/100 (A)", "color": "brightgreen"}
    B.write(good_report, str(tmp_path / "b.svg"))
    assert (tmp_path / "b.svg").read_text(encoding="utf-8").startswith("<svg")
    with pytest.raises(ValueError):
        B.write(good_report, str(tmp_path / "b.png"))


def test_cli_run_writes_badge(tmp_path, capsys):
    out = tmp_path / "badge.svg"
    code = main(["run", f'"{sys.executable}" "{ROOT / "examples" / "robust_agent.py"}"', "-s", "rate_limit_burst",
                 "-t", "40", "--badge", str(out)])
    assert code == 0 and "A)" in out.read_text(encoding="utf-8")
    assert "badge written" in capsys.readouterr().out


# ------------------------------------------------------------------ init
def test_init_writes_valid_workflow(tmp_path):
    yaml = pytest.importorskip("yaml")
    rules, path = init("python agent.py", 80, r"ANSWER: \w", str(tmp_path))
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    step = data["jobs"]["chaos"]["steps"][-1]
    assert step["uses"].startswith("elijaharasavilli/chaosllm@v0")
    assert step["with"] == {"config": "chaosllm.yaml"} and Path(rules).name == "chaosllm.yaml"
    c = contract.load(rules)
    assert (c.app, c.min_score, c.expect) == ("python agent.py", 80, r"ANSWER: \w")


def test_init_refuses_to_overwrite_and_handles_quotes(tmp_path):
    rules, _ = init("python a.py --name 'x'", 70, "", str(tmp_path))
    assert contract.load(rules).app == "python a.py --name 'x'"
    with pytest.raises(FileExistsError):
        init("python a.py", 70, "", str(tmp_path))
    init("python b.py", 70, "", str(tmp_path), force=True)
    with pytest.raises(ValueError):
        init("a\nb", 70, "", str(tmp_path), force=True)


def test_cli_init(tmp_path, capsys):
    assert main(["init", "--dir", str(tmp_path)]) == 0
    assert (tmp_path / ".github" / "workflows" / "chaosllm.yml").exists()
    assert main(["init", "--dir", str(tmp_path)]) == 2  # already exists


# ------------------------------------------------------------------ dashboard
def test_dashboard_page_and_state():
    with ChaosProxy(_faults("rate_limit_burst")) as p:
        for _ in range(4):
            httpx.post(p.url + "/chat/completions", json=CALL)
        page = httpx.get(p.dashboard_url)
        state = httpx.get(p.dashboard_url + "/state").json()
    assert page.status_code == 200 and "text/html" in page.headers["content-type"]
    assert 'fetch("/_chaos/state"' in page.text  # absolute path, so it works without a trailing slash
    assert state["stats"]["requests"] == 4 and state["stats"]["wasted_calls"] == 3
    assert len(state["records"]) == 4 and state["faults"] and state["mode"] == "mock"
    assert state["records"][0]["api"] == "openai"


def test_dashboard_does_not_count_as_a_request_and_never_inserts_html():
    with ChaosProxy() as p:
        httpx.get(p.dashboard_url)
        httpx.get(p.dashboard_url + "/state")
        assert p.stats().requests == 0
        page = httpx.get(p.dashboard_url).text
    assert "innerHTML" not in page  # model names come from the app, so they must stay plain text


# ------------------------------------------------------------------ action + npm files
def test_action_yml_is_well_formed():
    yaml = pytest.importorskip("yaml")
    a = yaml.safe_load((ROOT / "action.yml").read_text(encoding="utf-8"))
    assert a["runs"]["using"] == "composite"
    assert {"command", "fail-under", "scenarios", "expect", "timeout"} <= set(a["inputs"])
    assert a["inputs"]["command"]["required"] is False and a["inputs"]["config"]["default"] == "chaosllm.yaml"
    script = next(s["run"] for s in a["runs"]["steps"] if s.get("id") == "run")
    assert "${{ inputs" not in script  # inputs reach the script through env vars only (no injection)


def test_npm_package_matches_python_version():
    pkg = json.loads((ROOT / "npm" / "package.json").read_text(encoding="utf-8"))
    from chaosllm import __version__
    assert pkg["name"] == "chaosllm" and pkg["bin"] == {"chaosllm": "bin/chaosllm.js"}
    assert re.fullmatch(r"\d+\.\d+\.\d+", pkg["version"])
    assert pkg["version"] == __version__  # bump both together


def test_broken_answers_count_as_wasted():
    with ChaosProxy(_faults("empty_reply")) as p:
        r = httpx.post(p.url + "/chat/completions", json=CALL)
        st = p.stats()
    assert r.status_code == 200 and st.wasted_calls == st.requests >= 1


def test_slow_answers_are_not_wasted():
    with ChaosProxy(_faults("slow_model")) as p:
        p.faults[0].action.seconds = 0.05
        httpx.post(p.url + "/chat/completions", json=CALL)
        st = p.stats()
    assert st.requests == 1 and st.wasted_calls == 0


def test_action_keeps_the_jobs_python_by_default():
    yaml = pytest.importorskip("yaml")
    a = yaml.safe_load((ROOT / "action.yml").read_text(encoding="utf-8"))
    assert a["inputs"]["python-version"]["default"] == ""  # don't swap out the Python that has the app's packages
    setup = next(s for s in a["runs"]["steps"] if str(s.get("uses", "")).startswith("actions/setup-python"))
    assert "python-version" in setup["if"]
    upload = next(s for s in a["runs"]["steps"] if str(s.get("uses", "")).startswith("actions/upload-artifact"))
    assert upload["with"]["name"] == "${{ inputs.artifact-name }}"


# ------------------------------------------------------------------ crashes in other languages
def test_crash_detection_for_python_node_and_go():
    from chaosllm.runner import looks_crashed
    assert looks_crashed("Traceback (most recent call last):\n  File ...")
    assert looks_crashed("TypeError: x is undefined\n    at run (file:///app/agent.mjs:12:9)\n    at main (node:internal/x:1:2)")
    assert looks_crashed("panic: runtime error\n\ngoroutine 1 [running]:\nmain.main()")
    assert not looks_crashed("Sorry: the AI service is unavailable right now.")


NODE_DIR = ROOT / "examples" / "node"


@pytest.mark.skipif(not (NODE_DIR / "node_modules" / "openai").exists(), reason="run npm ci in examples/node")
def test_node_agents():
    import shutil
    node = shutil.which("node")
    good = run_command(f'"{node}" agent.mjs', "quick", timeout=40, expect_output=r"ANSWER: \w", cwd=str(NODE_DIR))
    assert good.score == 100, [(r.name, r.verdict, r.stderr_tail[-200:]) for r in good.results]
    bad = run_command(f'"{node}" tutorial-agent.mjs', ["malformed_tool_args"], timeout=30,
                      expect_output=r"ANSWER: \w", cwd=str(NODE_DIR))
    assert bad.results[0].verdict == "CRASHED"  # a Node stack trace counts as a crash


def test_ci_workflow_is_valid_yaml():
    yaml = pytest.importorskip("yaml")
    steps = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))["jobs"]["test"]["steps"]
    assert any("mcp_agent.py" in (s.get("run") or "") for s in steps)
    assert any("agent.mjs" in (s.get("run") or "") for s in steps)
