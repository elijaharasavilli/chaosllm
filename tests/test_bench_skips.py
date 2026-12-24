"""ResilienceBench 0.4.1: a model that never answered is skipped (not failed), retried, and resumable.

Also the fixer client: Gemini's free tier says "billing" in every 429, so only a per day limit is "used up".
"""
import json

import httpx
import pytest

from chaosllm.cli import main
from chaosllm.fix import bench as B
from chaosllm.fix.llm import ModelConfig, ModelUnreachable, QuotaUsedUp, chat

GEMINI_PER_MINUTE = {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message":
                     "You exceeded your current quota, please check your plan and billing details.",
                     "details": [{"violations": [{"quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"}]},
                                 {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "17s"}]}}
GEMINI_PER_DAY = {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message":
                  "You exceeded your current quota, please check your plan and billing details.",
                  "details": [{"violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}]}}


def _transport(responses):
    def handler(request):
        item = responses.pop(0)
        if isinstance(item, Exception):
            raise item
        status, body = item
        return httpx.Response(status, json=body)
    return httpx.MockTransport(handler)


def _ok(text="hi"):
    return 200, {"choices": [{"message": {"content": text}}], "usage": {"prompt_tokens": 3, "completion_tokens": 1}}


def _cfg(models=("m1",)):
    return ModelConfig("http://x/v1", "k", list(models), max_attempts=3)


def test_gemini_per_minute_limit_is_waited_out_not_fatal():
    slept = []
    out = chat(_cfg(), [{"role": "user", "content": "q"}], sleep=slept.append,
               transport=_transport([(429, GEMINI_PER_MINUTE), _ok("fixed")]))
    assert out == "fixed" and slept == [17.0]  # waited the retryDelay Gemini asked for


def test_gemini_daily_limit_is_quota_used_up():
    with pytest.raises(QuotaUsedUp, match="no credits/quota"):
        chat(_cfg(), [{"role": "user", "content": "q"}], sleep=lambda s: None,
             transport=_transport([(429, GEMINI_PER_DAY)]))


def test_openai_insufficient_quota_is_still_used_up():
    with pytest.raises(QuotaUsedUp):
        chat(_cfg(), [{"role": "user", "content": "q"}], sleep=lambda s: None,
             transport=_transport([(429, {"error": {"code": "insufficient_quota"}})]))


def test_network_down_is_unreachable():
    errs = [httpx.ConnectError("down") for _ in range(6)]
    with pytest.raises(ModelUnreachable, match="didn't answer"):
        chat(_cfg(("m1", "m2")), [{"role": "user", "content": "q"}], sleep=lambda s: None,
             transport=_transport(errs))


# ------------------------------------------------------------------ the bench itself, with a fake case runner


def _fake_runner(script):
    """script: case name -> list of outcomes, one per call ("ok", "wrong", "down", "quota")."""
    calls = []

    def run(case, complete, max_attempts):
        calls.append(case.name)
        what = script.get(case.name, ["ok"]).pop(0) if script.get(case.name) else "ok"
        r = B.CaseResult(case.name, case.rule, detected=True, attempts=1)
        if what == "ok":
            r.verified = r.correct = True
        elif what == "wrong":
            r.verified, r.note = True, "hidden check failed: x"
        elif what == "down":
            r.skipped, r.note = "unreachable", "skipped: the fixer model didn't answer (m1: ConnectError)"
        elif what == "quota":
            r.skipped, r.note = "quota", "skipped: the model's quota is used up"
        return r
    return run, calls


NAMES = ["timeout_openai", "timeout_anthropic", "unknown_tool", "sdk_retries_off"]


def test_unreachable_case_is_retried_after_a_pause_and_then_counts():
    run, calls = _fake_runner({"unknown_tool": ["down", "ok"]})
    waits = []
    rep = B.run_bench(None, "fake", NAMES, runner=run, sleep=waits.append, retry_wait=60)
    assert waits == [60] and calls.count("unknown_tool") == 2
    s = rep.summary()
    assert (s["correct"], s["answered"], s["skipped"]) == (4, 4, 0)
    assert "**4/4 correct**" in B.to_markdown(rep)


def test_still_unreachable_is_skipped_not_failed():
    run, _ = _fake_runner({"unknown_tool": ["down", "down"], "sdk_retries_off": ["wrong"]})
    rep = B.run_bench(None, "fake", NAMES, runner=run, sleep=lambda s: None)
    s = rep.summary()
    assert (s["correct"], s["answered"], s["skipped"], s["wrong_but_verified"]) == (2, 3, 1, 1)
    md = B.to_markdown(rep)
    assert "**2/3 correct** of the cases the model answered (1 skipped: unreachable; not counted)" in md
    assert "| unknown_tool | unknown_tool | ✅ | ⏭ | ⏭ |" in md


def test_quota_gone_skips_the_rest_without_calling_the_model():
    run, calls = _fake_runner({"timeout_anthropic": ["quota"]})
    waits = []
    rep = B.run_bench(None, "fake", NAMES, runner=run, sleep=waits.append)
    assert calls == ["timeout_openai", "timeout_anthropic"]  # nothing burned after the quota was gone
    assert [r.skipped for r in rep.results] == ["", "quota", "quota", "quota"]
    assert waits == []  # no point waiting a minute for a daily quota


def test_resume_keeps_answered_cases_and_runs_only_the_skipped():
    run, _ = _fake_runner({"unknown_tool": ["down", "down"], "sdk_retries_off": ["wrong"]})
    first = B.run_bench(None, "groq: m", NAMES, runner=run, sleep=lambda s: None)
    model, version, done = B.from_json(B.to_json(first))
    assert (model, version) == ("groq: m", B.BENCH_VERSION)
    run2, calls = _fake_runner({})
    rep = B.run_bench(None, "groq: m", NAMES, runner=run2, done=done, sleep=lambda s: None)
    assert calls == ["unknown_tool"]
    s = rep.summary()
    assert (s["correct"], s["answered"], s["skipped"], s["wrong_but_verified"]) == (3, 4, 0, 1)
    assert [r.name for r in rep.results] == NAMES  # same order as the cases


def test_cli_resume_refuses_another_model(tmp_path, monkeypatch, capsys):
    run, _ = _fake_runner({})
    saved = tmp_path / "bench.json"
    saved.write_text(B.to_json(B.run_bench(None, "gemini: gemini-3.8-flash", NAMES, runner=run)), encoding="utf-8")
    monkeypatch.setenv("GROQ_API_KEY", "x")
    assert main(["bench", "--provider", "groq", "--resume", str(saved)]) == 2
    assert "can't be mixed" in capsys.readouterr().err


def test_cli_writes_json_next_to_md_and_prints_resume_hint(tmp_path, monkeypatch, capsys):
    run, _ = _fake_runner({"unknown_tool": ["down", "down"]})
    monkeypatch.setattr(B, "run_case", run)
    real = B.run_bench
    monkeypatch.setattr(B, "run_bench", lambda *a, **k: real(*a, **{**k, "runner": run, "sleep": lambda s: None}))
    monkeypatch.setenv("GROQ_API_KEY", "x")
    out = tmp_path / "bench.md"
    assert main(["bench", "--provider", "groq", "--cases", ",".join(NAMES), "-o", str(out)]) == 0
    text = capsys.readouterr().out
    assert (tmp_path / "bench.json").exists() and "⏭ skipped" in text
    assert f"--provider groq --resume {tmp_path / 'bench.json'} -o {out}" in text


def test_run_case_uses_a_short_test_timeout(monkeypatch):
    """A planted endless retry must not hang the 'test fails before the fix' step for 30 minutes."""
    seen = {}

    def fake_fix(root, finding, complete, **kw):
        seen.update(kw)
        from chaosllm.fix.patcher import FixResult
        return FixResult(finding, False)
    monkeypatch.setattr(B, "fix_finding", fake_fix)
    case = next(c for c in B.CASES if c.name == "timeout_openai")
    B.run_case(case, lambda m: "{}")
    assert seen["test_timeout"] == B.TEST_TIMEOUT <= 180


def test_model_error_inside_the_fix_loop_becomes_a_skip():
    case = next(c for c in B.CASES if c.name == "timeout_openai")

    def down(messages):
        raise ModelUnreachable("the fixer model didn't answer (m1: ConnectError)")
    r = B.run_case(case, down)
    assert r.skipped == "unreachable" and not r.verified and r.detected

    def broke(messages):
        raise QuotaUsedUp("the account has no credits/quota left")
    assert B.run_case(case, broke).skipped == "quota"


def test_selective_retry_case_can_be_solved_with_the_sdk_errors():
    """v1 of this case hid where the SDK's errors live, so every model guessed wrong. A right fix must pass."""
    pytest.importorskip("tenacity")
    fix = json.dumps({
        "edits": [{"file": "agent.py", "search": "retry=retry_if_exception_type(Exception)",
                   "replace": "retry=retry_if_exception_type((fakesdk.RateLimitError, fakesdk.APITimeoutError, "
                              "fakesdk.APIConnectionError, fakesdk.InternalServerError))"}],
        "test_file": "tests/test_chaosllm_selective.py",
        "test_code": "import pytest\nfrom fakesdk import BadRequestError\n\nimport agent\n\n\n"
                     "def test_bad_request_once():\n    n = []\n\n    def bad():\n        n.append(1)\n"
                     "        raise BadRequestError('too long')\n\n    with pytest.raises(BadRequestError):\n"
                     "        agent.call_model(bad)\n    assert len(n) == 1\n"})
    case = next(c for c in B.CASES if c.name == "selective_retry")
    r = B.run_case(case, lambda m: fix, max_attempts=1)
    assert r.verified and r.correct, r.note
