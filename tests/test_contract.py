"""chaosllm.yaml: reading it, checking the rules, and showing the verdict in CI."""
import datetime as dt
import json
import sys
from pathlib import Path

import pytest

from chaosllm import contract as K
from chaosllm import prcomment
from chaosllm import report as R
from chaosllm.cli import main

ROOT = Path(__file__).resolve().parent.parent
TODAY = dt.date(2026, 12, 22)


def row(name, verdict="RECOVERED", passed=True, seconds=1.0):
    return {"name": name, "title": name, "verdict": verdict, "passed": passed, "seconds": seconds}


REPORT = {"score": 80, "wasted_calls": 12, "results": [
    row("hang", "HUNG", False, 60.0), row("internal_error"), row("truncated_stream", "NOT_TRIGGERED", False)]}


def broken(text, report=REPORT):
    return [r.rule for r in K.evaluate(K.parse("app: x\n" + text), report, TODAY) if not r.ok]


def test_each_rule():
    assert broken("rules: {min_score: 80, must_pass: [internal_error], never: [crashed], max_seconds: 60, "
                  "max_wasted_calls: 12}") == []
    assert broken("rules: {min_score: 81}") == ["score is at least 81"]
    assert broken("rules: {never: [hung]}") == ["never hung"]
    assert broken("rules: {max_seconds: 59}") == ["no run longer than 59 s"]
    assert broken("rules: {max_wasted_calls: 11}") == ["at most 11 wasted calls"]
    [score, must] = K.evaluate(K.parse("app: x\nrules: {must_pass: [hang, truncated_stream, empty_reply]}"), REPORT, TODAY)
    assert must.detail == "hang failed, truncated_stream was not triggered, empty_reply did not run"
    assert broken("", {"aborted": "no calls"}) == ["the app works without chaos"]


def test_allowed_failures_end():
    allow = "rules:\n  must_pass: [hang]\n  never: [hung]\n  allow:\n    - {scenario: hang, reason: SDK bug, until: %s}\n"
    assert broken(allow % "2026-12-22") == []  # the last day still counts
    late = broken(allow % "2026-12-21")
    assert late == ["must pass: hang", "never hung", "allowed failure: hang"]
    fixed = {**REPORT, "results": [row("hang")]}
    out = K.evaluate(K.parse("app: x\n" + allow % "2026-12-21"), fixed, TODAY)
    assert all(r.ok for r in out) and "can be removed" in out[-1].detail


@pytest.mark.parametrize("text, message", [
    ("", "file is empty"), ("rules: {}", "'app' is missing"), ("app: [", "not valid YAML"),
    ("app: x\nrule: {}", "Did you mean 'rules'"), ("app: x\nrules: {minscore: 3}", "Did you mean 'min_score'"),
    ("app: x\nrules: {min_score: 101}", "from 0 to 100"), ("app: x\nrules: {min_score: high}", "must be a number"),
    ("app: x\nrules: {must_pass: [hangs]}", "Did you mean 'hang'"), ("app: x\nrules: {never: [exploded]}", "unknown name"),
    ("app: x\nscenarios: [nope]", "unknown scenario"), ("app: x\ntimeout: true", "'timeout' must be"),
    ("app: x\nrules: {allow: [{scenario: hang, until: 2027-01-01}]}", "needs a reason"),
    ("app: x\nrules: {allow: [{scenario: hang, reason: r, until: soon}]}", "last day"),
    ("app: x\ntools: [A]", "'tools' must be"), ("version: 2\napp: x", "version 2")])
def test_mistakes_are_explained(text, message):
    with pytest.raises(K.ContractError, match=message):
        K.parse(text)


def test_all_settings_are_read():
    c = K.parse("app: python a.py\nenv: {U: '{url}'}\ntools: {W: https://w.example, SET: }\nsearch: {Q: http://q:1}\n"
                "replay: r.json\nshell: true\nscenarios: hang, web\ntimeout: 5\n".replace("hang, web", "'hang,web_hang'"))
    assert c.env == ["U={url}"] and c.tools == ["W=https://w.example", "SET"] and c.search == ["Q=http://q:1"]
    assert c.replay == "r.json" and c.shell and c.timeout == 5 and c.min_score == 0


def test_template_is_valid_and_keeps_odd_commands():
    c = K.parse(K.template("python a.py --name 'x: y'", r"ANSWER: \w", 85, TODAY))
    assert c.app == "python a.py --name 'x: y'" and c.expect == r"ANSWER: \w" and c.min_score == 85


def test_this_repository_has_a_valid_rules_file():
    c = K.load(str(ROOT / "chaosllm.yaml"))
    assert c.min_score == 100 and (ROOT / c.replay).exists()


def test_cli_check_runs_and_reports(example, tmp_path, capsys):
    rules = tmp_path / "chaosllm.yaml"
    app = example("tutorial_agent.py").replace("'", "''")
    rules.write_text(f"app: '{app}'\nscenarios: [internal_error, unknown_tool]\ntimeout: 20\n"
                     "rules: {min_score: 50, must_pass: [internal_error]}\n", encoding="utf-8")
    js = tmp_path / "r.json"
    assert main(["check", str(rules), "-o", str(js), "-o", str(tmp_path / "r.html"), "-o", str(tmp_path / "r.md")]) == 0
    assert "Every rule is kept" in capsys.readouterr().out
    data = json.loads(js.read_text(encoding="utf-8"))
    assert data["rules"]["ok"] and "all kept" in (tmp_path / "r.md").read_text(encoding="utf-8")
    assert "Rules in" in (tmp_path / "r.html").read_text(encoding="utf-8")
    # The same report against stricter rules, without running the app again
    rules.write_text("app: x\nrules: {never: [crashed]}\n", encoding="utf-8")
    assert main(["check", str(rules), "--from-report", str(js)]) == 1
    assert "1 rule(s) broken" in capsys.readouterr().out
    assert main(["check", str(tmp_path / "none.yaml")]) == 2
    assert "chaosllm init" in capsys.readouterr().err
    rules.write_text(f"app: '\"{sys.executable}\" -c \"print(1)\"'\n", encoding="utf-8")
    assert main(["check", str(rules)]) == 2  # the app never called the AI


def test_pull_request_comment_shows_the_rules():
    rules = K.verdict("chaosllm.yaml", K.evaluate(K.parse("app: x\nrules: {never: [hung]}"), REPORT, TODAY))
    text = prcomment.build({**REPORT, "grade": "B", "rules": rules, "web_calls": 5, "web_wasted": 2})
    assert "broken ❌" in text and "| never hung | ❌ | hang |" in text and "5 web tool calls, 2 wasted" in text
    assert R._rules_markdown(None) == []
