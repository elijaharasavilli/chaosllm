"""chaosllm scan / fix / cost: static finders, fix prompts and cost estimates."""

import json
import textwrap

import pytest

from chaosllm.cli import main
from chaosllm.fix import RECIPES, scan_path, scan_source
from chaosllm.fix.cost import Assumptions, estimate, to_markdown
from chaosllm.fix.prompts import Failure, all_prompts_markdown, finding_prompt, link, rank
from chaosllm.scenarios import SCENARIOS


def rules(src: str) -> list[str]:
    return [f.rule for f in scan_source(textwrap.dedent(src), "app.py")]


# ------------------------------------------------------------------ recipes


def test_every_recipe_names_real_scenarios():
    for r in RECIPES.values():
        assert r.scenarios and all(s in SCENARIOS for s in r.scenarios), r.key
        assert r.steps and r.example and r.test_idea


# ------------------------------------------------------------------ timeout


@pytest.mark.parametrize("src", [
    "from openai import OpenAI\nclient = OpenAI()",
    "import openai\nclient = openai.AsyncOpenAI(api_key='x')",
    "import anthropic\nc = anthropic.Anthropic(max_retries=2)",
    "import litellm\nlitellm.completion(model='gpt-4o', messages=[])",
    "from google import genai\nc = genai.Client(api_key='k')",
])
def test_client_without_timeout(src):
    assert "timeout" in rules(src)


@pytest.mark.parametrize("src", [
    "from openai import OpenAI\nclient = OpenAI(timeout=60)",
    "import anthropic\nc = anthropic.Anthropic(timeout=30, max_retries=2)",
    "import litellm\nlitellm.completion(model='m', messages=[], timeout=30)",
    "from google import genai\nc = genai.Client(http_options=opts)",
])
def test_client_with_timeout_is_fine(src):
    assert "timeout" not in rules(src)


def test_kwargs_client_flagged_only_when_scope_never_sets_timeout():
    bad = """
    import openai
    def get_client(key):
        kwargs = {"api_key": key}
        return openai.OpenAI(**kwargs)
    """
    good = """
    import openai
    def get_client(key, timeout=60):
        kwargs = {"api_key": key, "timeout": timeout}
        return openai.OpenAI(**kwargs)
    """
    found = scan_source(textwrap.dedent(bad), "app.py")
    assert [f.rule for f in found] == ["timeout"] and found[0].confidence == "medium"
    assert found[0].function == "get_client"
    assert rules(good) == []


def test_max_retries_zero_without_own_retry():
    assert "own_retry" in rules("from openai import OpenAI\nc = OpenAI(timeout=30, max_retries=0)")
    own = """
    from openai import OpenAI
    c = OpenAI(timeout=30, max_retries=0)
    def ask():
        for attempt in range(3):
            pass
    """
    assert "own_retry" not in rules(own)


def test_requests_without_timeout_only_in_ai_code():
    ai = "import openai, requests\nrequests.post('https://x/v1/chat/completions', json={})"
    plain = "import requests\nrequests.get('https://example.com')"
    assert "requests_timeout" in rules(ai)
    assert "requests_timeout" not in rules(plain)
    assert "requests_timeout" not in rules("import openai, requests\nrequests.get(u, timeout=10)")


# ------------------------------------------------------------------ choices


def test_unchecked_choices():
    src = """
    import openai
    def ask(client):
        r = client.chat.completions.create(model='m', messages=[])
        a = r.choices[0].message
        b = r.choices[0].finish_reason
        return a
    """
    found = scan_source(textwrap.dedent(src), "app.py")
    assert [f.rule for f in found] == ["empty_choices"]  # reported once per function
    assert found[0].line == 5


@pytest.mark.parametrize("guard", [
    "if not r.choices:\n        raise RuntimeError('empty')",
    "if len(r.choices) == 0:\n        return None",
    "_validate_response(r)",
])
def test_guarded_choices(guard):
    src = f"""
    import openai
    def ask(client):
        r = client.chat.completions.create(model='m', messages=[])
        {guard}
        return r.choices[0].message
    """
    assert "empty_choices" not in rules(src)


def test_choices_inside_try_index_error():
    src = """
    import openai
    def ask(r):
        try:
            return r.choices[0].message
        except IndexError:
            return None
    """
    assert rules(src) == []


def test_try_outside_function_does_not_protect_body():
    src = """
    import openai
    try:
        def ask(r):
            return r.choices[0]
    except IndexError:
        pass
    """
    assert "empty_choices" in rules(src)


# ------------------------------------------------------------------ tool calls


def test_tool_json_unguarded_and_guarded():
    bad = """
    import json, openai
    def run(call):
        return json.loads(call.function.arguments)
    """
    good = """
    import json, openai
    def run(call):
        try:
            return json.loads(call.function.arguments)
        except json.JSONDecodeError:
            return {}
    """
    db = "import json, openai\ndef f(row):\n    return json.loads(row['arguments'])"
    assert rules(bad) == ["tool_json"]
    assert rules(good) == []
    assert rules(db) == []


def test_unknown_tool_lookup():
    bad = """
    import openai
    TOOLS = {}
    def run(msg):
        for call in msg.tool_calls:
            fn = TOOLS[call.function.name]
    """
    guarded = """
    import openai
    TOOLS = {}
    def run(msg):
        for call in msg.tool_calls:
            if call.function.name not in TOOLS:
                continue
            fn = TOOLS[call.function.name]
    """
    field = """
    import openai
    def show(tool_row, tool_calls):
        return tool_row['name']
    """
    assert rules(bad) == ["unknown_tool"]
    assert rules(guarded) == []
    assert rules(field) == []


# ------------------------------------------------------------------ retries


def test_tenacity_without_stop():
    bad = "from tenacity import retry\n@retry\ndef call():\n    pass"
    bad2 = "import tenacity\n@tenacity.retry(wait=tenacity.wait_fixed(1))\ndef call():\n    pass"
    good = "from tenacity import retry, stop_after_attempt\n@retry(stop=stop_after_attempt(3))\ndef call():\n    pass"
    assert rules(bad) == ["bounded_retry"]
    assert rules(bad2) == ["bounded_retry"]
    assert rules(good) == []


def test_backoff_without_limit():
    bad = "import backoff\n@backoff.on_exception(backoff.expo, IOError)\ndef call():\n    pass"
    good = "import backoff\n@backoff.on_exception(backoff.expo, IOError, max_tries=4)\ndef call():\n    pass"
    assert rules(bad) == ["bounded_retry"]
    assert rules(good) == []


def test_retry_every_exception_and_quota():
    every = ("from tenacity import retry, retry_if_exception_type, stop_after_attempt\n"
             "@retry(stop=stop_after_attempt(3), retry=retry_if_exception_type(Exception))\ndef c():\n    pass")
    rate = ("from openai import RateLimitError\nfrom tenacity import retry, retry_if_exception_type, "
            "stop_after_attempt\n@retry(stop=stop_after_attempt(3), retry=retry_if_exception_type(RateLimitError))"
            "\ndef c():\n    pass")
    assert "selective_retry" in rules(every)
    assert "quota_no_retry" in rules(rate)
    assert "quota_no_retry" not in rules(rate + "\n# skip insufficient_quota errors")


# ------------------------------------------------------------------ ignore / files


def test_ignore_comment():
    assert rules("from openai import OpenAI\nc = OpenAI()  # chaosllm: ignore") == []
    assert rules("from openai import OpenAI\nc = OpenAI()  # chaosllm: ignore[timeout]") == []
    assert rules("from openai import OpenAI\nc = OpenAI()  # chaosllm: ignore[tool_json]") == ["timeout"]


def test_syntax_error_is_skipped():
    assert scan_source("def (:", "bad.py") == []


def test_scan_path_skips_tests_examples_and_venvs(tmp_path):
    bad = "from openai import OpenAI\nc = OpenAI()\n"
    for rel in ["app/agent.py", "tests/test_x.py", "examples/demo.py", ".venv/lib/x.py", "app/test_agent.py"]:
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(bad)
    assert [f.file for f in scan_path(tmp_path)] == ["app/agent.py"]
    both = {f.file for f in scan_path(tmp_path, include_tests=True, include_examples=True)}
    assert both == {"app/agent.py", "tests/test_x.py", "examples/demo.py", "app/test_agent.py"}


def test_scan_single_file(tmp_path):
    p = tmp_path / "agent.py"
    p.write_text("from openai import OpenAI\nc = OpenAI()\n")
    found = scan_path(p)
    assert len(found) == 1 and found[0].file == "agent.py" and found[0].code == "c = OpenAI()"


# ------------------------------------------------------------------ linking and prompts


def _two_findings():
    a = scan_source("from openai import OpenAI\nc = OpenAI()\n", "agent.py")[0]
    b = scan_source("from openai import OpenAI\nc = OpenAI()\n", "other.py")[0]
    return a, b


def test_link_uses_traceback_then_app_file():
    a, b = _two_findings()
    unexplained = link([a, b], [Failure("hang", "Hung request", "HUNG", 60.0, "")], "python agent.py")
    assert a.confirmed_by == ["hang"] and b.confirmed_by == [] and unexplained == []

    a, b = _two_findings()
    link([a, b], [Failure("hang", "Hung request", "HUNG", 60.0, 'File "x/other.py", line 2')],
         "python agent.py")
    assert b.confirmed_by == ["hang"] and a.confirmed_by == []

    a, b = _two_findings()
    left = link([a, b], [Failure("no_choices", "Empty choices list", "CRASHED", 1.0, "IndexError")], None)
    assert [u.scenario for u in left] == ["no_choices"]


def test_rank_puts_confirmed_first():
    a, b = _two_findings()
    b.confirmed_by = ["hang"]
    assert rank([a, b])[0] is b


def test_finding_prompt_has_everything():
    f = scan_source("from openai import OpenAI\nclient = OpenAI()\n", "src/agent.py")[0]
    f.confirmed_by = ["hang"]
    text = finding_prompt(f, "demo", app_command="python agent.py", test_command="pytest -q")
    for part in ["src/agent.py` line 2", "client = OpenAI()", "ChaosLLM reproduced this", "Hung request",
                 "regression test", "`pytest -q` passes", 'chaosllm run "python agent.py" -s hang,slow_model',
                 "Don't add new dependencies"]:
        assert part in text, part


def test_markdown_summary_and_empty_case():
    f = scan_source("from openai import OpenAI\nc = OpenAI()\n", "agent.py")[0]
    fail = Failure("rate_limit_burst", "Rate-limit burst (429)", "CRASHED", 2.0, "Traceback ... RateLimitError")
    md = all_prompts_markdown([f], [fail])
    assert "1 code finding(s), 0 confirmed" in md and "1 failing scenario(s)" in md
    assert "Rate-limit burst (429) (CRASHED)" in md and "RateLimitError" in md
    assert "Nothing to fix" in all_prompts_markdown([], [])


# ------------------------------------------------------------------ cost


REPORT = {
    "baseline": {"seconds": 1.0, "stats": {"requests": 2}},
    "results": [
        {"name": "rate_limit_burst", "title": "Rate-limit burst (429)", "verdict": "CRASHED", "passed": False,
         "expect": "recover", "seconds": 3.0, "stats": {"requests": 5}, "error": "RateLimitError"},
        {"name": "hang", "title": "Hung request", "verdict": "HUNG", "passed": False, "expect": "recover",
         "seconds": 60.0, "stats": {"requests": 1}},
        {"name": "server_flaky", "title": "Flaky server (503)", "verdict": "RECOVERED", "passed": True,
         "expect": "recover", "seconds": 2.0, "stats": {"requests": 4}},
        {"name": "quota_exhausted", "title": "Quota exhausted", "verdict": "NOT_TRIGGERED", "passed": False,
         "expect": "graceful", "seconds": 1.0, "stats": {"requests": 0}},
    ],
}


def test_cost_estimate():
    a = Assumptions(tasks_per_day=1000, incident_rate=0.01, cost_per_call=0.01, hang_seconds=600)
    lines = estimate(REPORT, a)
    by = {c.scenario: c for c in lines}
    assert set(by) == {"rate_limit_burst", "hang"}  # passed and not-triggered are skipped
    rl = by["rate_limit_burst"]
    assert rl.extra_calls_per_incident == 3 and rl.extra_calls_month == 3 * 300
    assert rl.usd_month == pytest.approx(9.0) and rl.tasks_lost_month == 300
    assert by["hang"].seconds_per_incident == 600  # real SDK default, not the test timeout
    assert by["hang"].hours_waited_month == pytest.approx(600 * 300 / 3600)
    md = to_markdown(lines, a)
    assert "| Rate-limit burst (429) | CRASHED | 3 |" in md and "Total" in md
    assert "No failing scenarios" in to_markdown([], a)


# ------------------------------------------------------------------ CLI


def _project(tmp_path):
    (tmp_path / "agent.py").write_text(textwrap.dedent("""
        import json
        from openai import OpenAI
        client = OpenAI()
        def run(msg):
            for call in msg.tool_calls:
                args = json.loads(call.function.arguments)
            return msg.choices[0]
    """))
    return tmp_path


def test_cli_scan(tmp_path, capsys):
    proj = _project(tmp_path)
    assert main(["scan", str(proj)]) == 0
    out = capsys.readouterr().out
    assert "agent.py:4" in out and "3 finding(s)" in out
    assert main(["scan", str(proj), "--fail-on-findings"]) == 1
    capsys.readouterr()
    assert main(["scan", str(proj), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert {d["rule"] for d in data} == {"timeout", "tool_json", "empty_choices"}
    assert data[0]["id"].startswith("timeout:agent.py:4")


def test_cli_fix_and_cost(tmp_path, capsys):
    proj = _project(tmp_path)
    rep = tmp_path / "report.json"
    rep.write_text(json.dumps(REPORT))
    out_md = tmp_path / "FIX.md"
    code = main(["fix", str(proj), "-r", str(rep), "--app", "python agent.py", "--test", "pytest -q",
                 "-o", str(out_md)])
    assert code == 0
    text = out_md.read_text(encoding="utf-8")
    assert text.count("## Fix:") == 4  # 3 findings + the unexplained rate-limit crash
    assert "ChaosLLM reproduced this" in text  # the hang confirms the missing timeout
    assert "confirmed" in capsys.readouterr().out
    assert main(["cost", str(rep), "--tasks-per-day", "500"]) == 0
    assert "500 tasks a day" in capsys.readouterr().out
    assert main(["fix", str(proj), "-r", str(tmp_path / "missing.json")]) == 2


# ------------------------------------------------------------------ verify


def _rep(score, **verdicts):
    return {"score": score, "results": [
        {"name": n, "title": n.replace("_", " "), "verdict": v, "passed": v in ("RECOVERED", "FAILED_GRACEFULLY")}
        for n, v in verdicts.items()]}


def test_compare_fixed_regressed_and_tests():
    from chaosllm.fix.verify import TestRun, compare, evidence_markdown

    before = _rep(33.3, hang="HUNG", rate_limit_burst="CRASHED", server_flaky="RECOVERED",
                  quota_exhausted="NOT_TRIGGERED")
    good = compare(before, _rep(66.7, hang="RECOVERED", rate_limit_burst="CRASHED", server_flaky="RECOVERED"))
    assert good.ok and [c.scenario for c in good.fixed] == ["hang"] and "verified" in good.reason

    bad = compare(before, _rep(33.3, hang="RECOVERED", rate_limit_burst="CRASHED", server_flaky="CRASHED"))
    assert not bad.ok and "passed before fails now" in bad.reason

    none = compare(before, before)
    assert not none.ok and "no failing scenario" in none.reason

    failing_tests = compare(before, _rep(66.7, hang="RECOVERED", rate_limit_burst="CRASHED",
                                         server_flaky="RECOVERED"), TestRun("pytest", False, 1, 2.0, "boom"))
    assert not failing_tests.ok and "tests fail" in failing_tests.reason

    md = evidence_markdown(good, "python agent.py")
    assert "**33.3 → 66.7**" in md and "| hang | HUNG | RECOVERED ✅ |" in md
    assert 'chaosllm run "python agent.py" -s hang,rate_limit_burst,server_flaky' in md
    assert md.index("| hang |") < md.index("| server flaky |")  # fixed rows first


def test_run_tests(tmp_path):
    import sys

    from chaosllm.fix.verify import run_tests

    ok = run_tests(f'"{sys.executable}" -c "print(1)"')
    assert ok.passed and ok.exit_code == 0
    bad = run_tests(f'"{sys.executable}" -c "raise SystemExit(3)"')
    assert not bad.passed and bad.exit_code == 3
    missing = run_tests("definitely-not-a-command-xyz")
    assert not missing.passed and missing.exit_code is None


def test_cli_verify_needs_scenarios(tmp_path, capsys):
    rep = tmp_path / "empty.json"
    rep.write_text(json.dumps({"results": []}))
    assert main(["verify", "--before", str(rep), "--app", "python agent.py"]) == 2
    assert main(["verify", "--before", str(tmp_path / "nope.json"), "--app", "x"]) == 2


# ------------------------------------------------------------------ automatic fixes (patcher + model client)

import subprocess  # noqa: E402
import sys  # noqa: E402

import httpx  # noqa: E402

AGENT = "def first_message(response):\n    return response.choices[0].message\n"
GOOD_EDIT = {"file": "agent.py", "search": "    return response.choices[0].message",
             "replace": "    if not response.choices:\n        raise ValueError('no choices')\n"
                        "    return response.choices[0].message"}
GOOD_TEST = ("import pytest\nfrom agent import first_message\n\nclass R:\n    choices = []\n\n"
             "def test_empty_choices():\n    with pytest.raises(ValueError):\n        first_message(R())\n")
PASSING_TEST = "def test_nothing():\n    assert True\n"


def _toy(tmp_path, git=True):
    root = tmp_path / "proj"
    (root / "tests").mkdir(parents=True)
    (root / "agent.py").write_text(AGENT)
    (root / "tests" / "test_ok.py").write_text("def test_ok():\n    assert 1 + 1 == 2\n")
    (root / "conftest.py").write_text("")
    if git:
        for cmd in (["git", "init", "-q"], ["git", "add", "-A"],
                    ["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init"]):
            subprocess.run(cmd, cwd=root, check=True, capture_output=True)
    return root


def _answer(edits=None, test=GOOD_TEST, test_file="tests/test_chaosllm_choices.py"):
    return json.dumps({"edits": edits if edits is not None else [GOOD_EDIT], "test_file": test_file,
                       "test_code": test, "summary": "Raise a clear error when choices is empty."})


def _scripted(*replies):
    calls = []

    def complete(messages):
        calls.append(list(messages))
        r = replies[len(calls) - 1]
        if isinstance(r, Exception):
            raise r
        return r
    return complete, calls


PYTEST = f'"{sys.executable}" -m pytest -q -p no:cacheprovider'


@pytest.mark.parametrize("git", [True, False])
def test_fix_finding_verified_first_try(tmp_path, git):
    from chaosllm.fix.patcher import fix_finding, write_outputs

    root = _toy(tmp_path, git)
    f = scan_path(root)[0]
    complete, calls = _scripted("Sure! ```json\n" + _answer() + "\n```")
    res = fix_finding(root, f, complete, test_command=PYTEST)
    assert res.ok, res.attempts
    assert [a.stage for a in res.attempts] == ["done"]
    assert "raise ValueError('no choices')" in res.patch and "test_empty_choices" in res.patch
    assert (root / "agent.py").read_text() == AGENT  # your files are never touched
    assert not (root / "tests" / "test_chaosllm_choices.py").exists()
    assert "agent.py" in calls[0][1]["content"] and "Known fix" in calls[0][1]["content"]
    patch = write_outputs(res, tmp_path / "out")
    assert patch.read_text() == res.patch and (tmp_path / "out" / f"{patch.stem}.PR.md").exists()
    assert "drafted with AI help" in res.pr_text
    if git:
        listed = subprocess.run(["git", "worktree", "list"], cwd=root, capture_output=True, text=True).stdout
        assert "chaosllm-fix-" not in listed  # the throwaway worktree is gone
        assert subprocess.run(["git", "apply", "--check", str(patch)], cwd=root).returncode == 0


def test_fix_finding_retries_with_feedback(tmp_path):
    from chaosllm.fix.patcher import fix_finding

    root = _toy(tmp_path)
    f = scan_path(root)[0]
    bad_search = dict(GOOD_EDIT, search="    return response.choices[1].message")
    complete, calls = _scripted("no json here", _answer([bad_search]), _answer())
    res = fix_finding(root, f, complete, test_command=PYTEST)
    assert res.ok
    assert [a.stage for a in res.attempts] == ["parse", "apply", "done"]
    assert "appears 0 times" in res.attempts[1].message
    assert "failed at 'apply'" in calls[2][-1]["content"]  # the model saw why


def test_fix_finding_rejects_a_test_that_does_not_test_the_bug(tmp_path):
    from chaosllm.fix.patcher import fix_finding

    root = _toy(tmp_path)
    f = scan_path(root)[0]
    complete, _ = _scripted(_answer(test=PASSING_TEST), _answer(test=PASSING_TEST))
    res = fix_finding(root, f, complete, test_command=PYTEST, max_attempts=2)
    assert not res.ok and {a.stage for a in res.attempts} == {"test-fails-before"}
    assert res.patch == ""


def test_fix_finding_rejects_breaking_the_suite_and_model_errors(tmp_path):
    from chaosllm.fix.patcher import fix_finding

    root = _toy(tmp_path)
    (root / "tests" / "test_ok.py").write_text(
        "from agent import first_message\n\nclass R:\n    class M:\n        message = 'hi'\n    choices = [M]\n\n"
        "def test_ok():\n    assert first_message(R()) == 'hi'\n")
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "t"], cwd=root,
                   check=True, capture_output=True)
    f = scan_path(root)[0]
    breaking = dict(GOOD_EDIT, replace="    raise ValueError('no choices')")
    complete, _ = _scripted(_answer([breaking]), RuntimeError("model down"))
    res = fix_finding(root, f, complete, test_command=PYTEST)
    assert not res.ok
    assert [a.stage for a in res.attempts] == ["tests", "model"]


def test_parse_answer_rejects_unsafe_or_empty():
    from chaosllm.fix.patcher import parse_answer

    with pytest.raises(ValueError):
        parse_answer(_answer(test_file="../evil.py"))
    with pytest.raises(ValueError):
        parse_answer(_answer(edits=[]))
    with pytest.raises(ValueError):
        parse_answer(_answer(edits=[dict(GOOD_EDIT, replace=GOOD_EDIT["search"])]))
    assert parse_answer("```json\n" + _answer() + "\n```")["test_file"].endswith(".py")


def _transport(responses):
    seen = []

    def handler(request):
        seen.append(json.loads(request.content)["model"])
        status, body, headers = responses.pop(0)
        return httpx.Response(status, json=body, headers=headers)
    return httpx.MockTransport(handler), seen


def _ok(text="hi"):
    return (200, {"choices": [{"message": {"content": text}}], "usage": {"prompt_tokens": 5,
                                                                          "completion_tokens": 2}}, {})


def test_fixer_client_retries_falls_back_and_stops():
    from chaosllm.fix.llm import FixModelError, ModelConfig, chat

    waits = []
    cfg = ModelConfig("http://x/v1", "k", ["m1", "m2"])
    t, seen = _transport([(429, {"error": "slow down"}, {"retry-after": "3"}),
                          (200, {"choices": []}, {}),
                          (404, {"error": "no such model"}, {}),
                          _ok("fixed")])
    assert chat(cfg, [], sleep=waits.append, transport=t) == "fixed"
    assert seen == ["m1", "m1", "m1", "m2"] and waits[0] == 3.0
    assert cfg.usage == {"calls": 1, "prompt_tokens": 5, "completion_tokens": 2}

    t, _ = _transport([(401, {"error": "bad key"}, {})])
    with pytest.raises(FixModelError, match="key was refused"):
        chat(ModelConfig("http://x/v1", "k", ["m"]), [], sleep=waits.append, transport=t)
    t, seen = _transport([(429, {"error": {"code": "insufficient_quota"}}, {})])
    with pytest.raises(FixModelError, match="no credits"):
        chat(ModelConfig("http://x/v1", "k", ["m"]), [], sleep=waits.append, transport=t)
    assert len(seen) == 1  # never retried
    t, _ = _transport([(503, {}, {})] * 2)
    with pytest.raises(FixModelError, match="didn't answer"):
        chat(ModelConfig("http://x/v1", "k", ["m"], max_attempts=2), [], sleep=waits.append, transport=t)


def test_fixer_config(monkeypatch):
    from chaosllm.fix.llm import FixModelError, config_from

    for k in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GROQ_API_KEY", "OPENAI_API_KEY", "CHAOSLLM_FIX_BASE_URL",
              "CHAOSLLM_FIX_MODEL", "CHAOSLLM_FIX_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    with pytest.raises(FixModelError, match="GEMINI_API_KEY"):
        config_from()
    monkeypatch.setenv("GROQ_API_KEY", "g")
    cfg = config_from()
    assert cfg.name == "groq" and cfg.api_key == "g" and cfg.models
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    assert config_from().name == "gemini"
    assert config_from(model="my-model").models == ["my-model"]
    custom = config_from(base_url="http://localhost:9/v1", model="m")
    assert custom.name == "custom" and custom.models == ["m"]
    assert config_from("ollama").api_key == ""


def test_cli_apply_without_key(tmp_path, monkeypatch, capsys):
    for k in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GROQ_API_KEY", "OPENAI_API_KEY", "CHAOSLLM_FIX_BASE_URL"):
        monkeypatch.delenv(k, raising=False)
    root = _toy(tmp_path, git=False)
    assert main(["fix", str(root), "--apply", "-o", str(tmp_path / "F.md")]) == 2
    assert "GEMINI_API_KEY" in capsys.readouterr().err


# ------------------------------------------------------------------ MCP server for coding agents


def test_agent_server_handle(tmp_path):
    from chaosllm.fix.agent_server import handle

    init = handle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                   "params": {"protocolVersion": "2025-06-18", "capabilities": {}}})
    assert init["result"]["serverInfo"]["name"] == "chaosllm" and "verify" in init["result"]["instructions"]
    assert handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    names = {t["name"] for t in handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]}
    assert names == {"scan", "chaos_run", "fix_prompts", "verify", "list_scenarios"}
    proj = _project(tmp_path)
    res = handle({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                  "params": {"name": "scan", "arguments": {"path": str(proj)}}})["result"]
    assert not res["isError"] and '"rule": "timeout"' in res["content"][0]["text"]
    res = handle({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                  "params": {"name": "fix_prompts", "arguments": {"path": str(proj), "test_command": "pytest"}}})
    assert "## Fix:" in res["result"]["content"][0]["text"]
    bad = handle({"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                  "params": {"name": "verify", "arguments": {"app_command": "x", "before": str(tmp_path / "no.json")}}})
    assert bad["result"]["isError"] and "verify failed" in bad["result"]["content"][0]["text"]
    assert handle({"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "nope"}})["error"]
    assert handle({"jsonrpc": "2.0", "id": 7, "method": "nope"})["error"]["code"] == -32601


def test_agent_server_full_loop_over_stdio(tmp_path):
    """A coding agent's loop over real MCP stdio: run chaos on the fragile agent, then verify the robust one."""
    from pathlib import Path

    examples = Path(__file__).resolve().parents[1] / "examples"
    proc = subprocess.Popen([sys.executable, "-m", "chaosllm", "agent"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, cwd=tmp_path)
    n = [0]

    def call(method, params=None):
        n[0] += 1
        proc.stdin.write((json.dumps({"jsonrpc": "2.0", "id": n[0], "method": method, "params": params or {}})
                          + "\n").encode())
        proc.stdin.flush()
        return json.loads(proc.stdout.readline())

    try:
        assert call("initialize", {"protocolVersion": "2025-06-18"})["result"]["capabilities"] == {"tools": {}}
        out = call("tools/call", {"name": "chaos_run", "arguments": {
            "command": f'"{sys.executable}" {examples / "tutorial_agent.py"}',
            "scenarios": "malformed_tool_args", "timeout": 20, "cwd": str(tmp_path)}})["result"]
        text = out["content"][0]["text"]
        assert "Report saved" in text and (tmp_path / ".chaosllm" / "last-report.json").exists()
        out = call("tools/call", {"name": "verify", "arguments": {
            "app_command": f'"{sys.executable}" {examples / "robust_agent.py"}', "timeout": 20,
            "cwd": str(tmp_path)}})["result"]
        assert out["content"][0]["text"].startswith("VERIFIED"), out
    finally:
        proc.stdin.close()
        proc.wait(timeout=10)


# ------------------------------------------------------------------ ResilienceBench


def test_bench_cases_are_valid():
    from chaosllm.fix.bench import CASES

    assert len(CASES) >= 15 and len({c.name for c in CASES}) == len(CASES)
    assert {c.rule for c in CASES} == set(RECIPES)  # every recipe has at least one case


def _oracle(answers):
    """A fake fixer that answers from a dict keyed by a word that appears in the prompt."""
    def complete(messages):
        text = messages[1]["content"]
        for key, ans in answers.items():
            if key in text:
                return ans
        return "{}"
    return complete


def test_bench_scores_correct_wrong_and_unfixed(tmp_path):
    from chaosllm.fix.bench import run_bench, to_json, to_markdown

    good_timeout = json.dumps({
        "edits": [{"file": "agent.py", "search": "client = OpenAI(api_key='k')",
                   "replace": "client = OpenAI(api_key='k', timeout=60.0)"}],
        "test_file": "tests/test_chaosllm_timeout.py",
        "test_code": "import fakesdk\nimport agent  # noqa: F401\n\n\ndef test_t():\n"
                     "    assert fakesdk.OpenAI.last_kwargs.get('timeout')\n"})
    wrong_choices = json.dumps({  # passes its own test, but swaps the crash for a different crash
        "edits": [{"file": "agent.py", "search": "    return response.choices[0].message",
                   "replace": "    if not response.choices:\n        raise IndexError('no choices')\n"
                              "    return response.choices[0].message"}],
        "test_file": "tests/test_chaosllm_choices.py",
        "test_code": "import pytest\nimport agent\n\n\nclass R:\n    choices = []\n\n\ndef test_t():\n"
                     "    with pytest.raises(IndexError, match='no choices'):\n        agent.first_message(R())\n"})
    rep = run_bench(_oracle({"client = OpenAI(api_key='k')": good_timeout,
                             "def first_message": wrong_choices}),
                    "oracle", ["timeout_openai", "empty_choices_simple", "tool_json_basic"], max_attempts=1)
    by = {r.name: r for r in rep.results}
    assert by["timeout_openai"].correct and by["timeout_openai"].verified
    assert by["empty_choices_simple"].verified and not by["empty_choices_simple"].correct
    assert "hidden check failed" in by["empty_choices_simple"].note
    assert not by["tool_json_basic"].verified
    s = rep.summary()
    assert (s["correct"], s["verified"], s["wrong_but_verified"], s["detected"]) == (1, 2, 1, 3)
    assert "**1/3 correct**" in to_markdown(rep) and json.loads(to_json(rep))["summary"]["cases"] == 3


def test_cli_bench_list(capsys):
    assert main(["bench", "--list"]) == 0
    assert "timeout_openai" in capsys.readouterr().out


def test_fixes_html_page(tmp_path):
    proj = _project(tmp_path)
    rep = tmp_path / "report.json"
    rep.write_text(json.dumps(REPORT))
    page = tmp_path / "FIXES.html"
    assert main(["fix", str(proj), "-r", str(rep), "--app", "python agent.py", "-o", str(tmp_path / "F.md"),
                 "--html", str(page)]) == 0
    text = page.read_text(encoding="utf-8")
    assert text.count("Copy prompt</button>") == 4 and "Confirmed by a chaos run" in text
    assert "navigator.clipboard" in text and "<\\/" not in text.split("const P=")[0]
    import re as _re
    data = json.loads(_re.search(r"const P=(\[.*?\]);document", text, _re.S).group(1).replace("<\\/", "</"))
    assert len(data) == 4 and data[0].startswith("## Fix:")


# ------------------------------------------------------------------ false alarms seen in real projects (0.4)
def test_scan_ignores_names_that_only_look_like_the_problem():
    own_object = "import openai\ndef compact(requests):\n    requests.request('compaction')\n"
    assert scan_source(own_object) == []
    fixed_names = ("def wire(tools, call):\n    # tool_calls\n    for name in ('a', 'b'):\n"
                   "        tools.functions[name].hook = 1\n")
    assert scan_source(fixed_names) == []
    plain_job = "import json\ndef restore(arguments):\n    return json.loads(arguments)\n"
    assert scan_source(plain_job) == []


def test_scan_still_finds_the_real_ones():
    code = ("import json, openai\nimport requests\ndef run_tool(tools, tool_call):\n"
            "    name = tool_call.function.name\n    page = requests.get('https://x')\n"
            "    return tools[name](**json.loads(tool_call.function.arguments))\n")
    assert {f.rule for f in scan_source(code)} == {"requests_timeout", "unknown_tool", "tool_json"}
