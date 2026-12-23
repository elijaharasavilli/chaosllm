"""Claude, Gemini, OpenAI Responses and Azure OpenAI, each tested with its real official SDK."""
import json
import os
import sys

import anthropic
import httpx
import openai
import pytest
from google import genai
from google.genai import errors as gerrors
from google.genai import types

from chaosllm import SCENARIOS, ChaosProxy, Options, run_command
from chaosllm.runner import RECOVERED, build_env

OPTS = Options(retry_after=0.3, hang_seconds=3)
SCHEMA = {"type": "object", "properties": {"state": {"type": "string"}}, "required": ["state"]}
CLAUDE_TOOLS = [{"name": "lookup", "description": "d", "input_schema": SCHEMA}]
RESP_TOOLS = [{"type": "function", "name": "lookup", "parameters": SCHEMA}]
GEM_CFG = types.GenerateContentConfig(tools=[types.Tool(function_declarations=[
    types.FunctionDeclaration(name="lookup", description="d", parameters_json_schema=SCHEMA)])])
HI = [{"role": "user", "content": "hi"}]


def chaos(name: str) -> ChaosProxy:
    return ChaosProxy(SCENARIOS[name].faults(OPTS))


def claude(p: ChaosProxy) -> anthropic.Anthropic:
    return anthropic.Anthropic(base_url=p.root_url, api_key="x", max_retries=0, timeout=2)


_CLIENTS: list = []  # keep clients alive: a google-genai client closes its connection pool when collected


def gemini(p: ChaosProxy) -> genai.Client:
    client = genai.Client(api_key="x", http_options=types.HttpOptions(base_url=p.root_url, timeout=2000))
    _CLIENTS.append(client)
    return client


def oai(p: ChaosProxy) -> openai.OpenAI:
    return openai.OpenAI(base_url=p.url, api_key="x", max_retries=0, timeout=2)


# ------------------------------------------------------------------------------------------- healthy loops


def test_claude_tool_loop_plain_and_streaming():
    with ChaosProxy([]) as p:
        c = claude(p)
        m = c.messages.create(model="claude-x", max_tokens=50, messages=HI, tools=CLAUDE_TOOLS)
        assert m.stop_reason == "tool_use" and m.content[0].input == {"state": "test"}
        follow = HI + [{"role": "assistant", "content": m.content}, {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": m.content[0].id, "content": "42"}]}]
        m2 = c.messages.create(model="claude-x", max_tokens=50, messages=follow, tools=CLAUDE_TOOLS)
        assert m2.stop_reason == "end_turn" and "Mock answer" in m2.content[0].text
        with c.messages.stream(model="claude-x", max_tokens=50, messages=HI, tools=CLAUDE_TOOLS) as s:
            assert s.get_final_message().content[0].input == {"state": "test"}
        with c.messages.stream(model="claude-x", max_tokens=50, messages=HI, system="be short") as s:
            assert "Mock answer" in "".join(s.text_stream)
        assert p.stats().apis == {"anthropic": 4}


def test_gemini_tool_loop_plain_streaming_and_automatic_calls():
    with ChaosProxy([]) as p:
        g = gemini(p)
        r = g.models.generate_content(model="gemini-x", contents="hi", config=GEM_CFG)
        call = r.function_calls[0]
        assert call.name == "lookup" and call.args == {"state": "test"}
        contents = [types.Content(role="user", parts=[types.Part(text="hi")]), r.candidates[0].content,
                    types.Content(role="user", parts=[types.Part.from_function_response(name="lookup",
                                                                                         response={"r": 42})])]
        assert "Mock answer" in g.models.generate_content(model="gemini-x", contents=contents, config=GEM_CFG).text
        assert "Mock answer" in "".join(c.text or "" for c in g.models.generate_content_stream(
            model="gemini-x", contents="hi"))

        def lookup(state: str) -> str:
            """Population lookup."""
            return "42"

        auto = g.models.generate_content(model="gemini-x", contents="hi",
                                         config=types.GenerateContentConfig(tools=[lookup]))
        assert "Mock answer" in auto.text  # the SDK ran the function and sent the result back
        assert p.records[0].model == "gemini-x" and set(p.stats().apis) == {"gemini"}


def test_responses_tool_loop_plain_and_streaming():
    with ChaosProxy([]) as p:
        o = oai(p)
        r = o.responses.create(model="gpt-x", input="hi", tools=RESP_TOOLS, instructions="be short")
        fc = r.output[0]
        assert fc.type == "function_call" and json.loads(fc.arguments) == {"state": "test"}
        r2 = o.responses.create(model="gpt-x", tools=RESP_TOOLS, input=[
            {"role": "user", "content": "hi"},
            {"type": "function_call", "call_id": fc.call_id, "name": fc.name, "arguments": fc.arguments},
            {"type": "function_call_output", "call_id": fc.call_id, "output": "42"}])
        assert "Mock answer" in r2.output_text
        with o.responses.stream(model="gpt-x", input="hi", tools=RESP_TOOLS) as s:
            assert s.get_final_response().output[0].type == "function_call"
        with o.responses.stream(model="gpt-x", input="hi") as s:
            assert "Mock answer" in s.get_final_response().output_text
        assert p.stats().apis == {"responses": 4}


def test_azure_deployment_in_url():
    with ChaosProxy([]) as p:
        az = openai.AzureOpenAI(azure_endpoint=p.root_url, api_key="x", api_version="2024-10-21", max_retries=0)
        r = az.chat.completions.create(model="my-deployment", messages=HI)
        assert r.model == "my-deployment" and "Mock answer" in r.choices[0].message.content
        assert p.records[0].api == "azure" and p.records[0].model == "my-deployment"


# --------------------------------------------------------------------------------- errors in native shapes


@pytest.mark.parametrize("scenario,claude_exc,status", [
    ("rate_limit_burst", anthropic.RateLimitError, 429),
    ("server_flaky", anthropic.OverloadedError, 529),  # Claude says 529 where others say 503
    ("internal_error", anthropic.InternalServerError, 500),
    ("model_retired", anthropic.NotFoundError, 404),
    ("context_overflow", anthropic.BadRequestError, 400),
    ("quota_exhausted", anthropic.BadRequestError, 400),  # Claude: "credit balance is too low"
])
def test_claude_errors(scenario, claude_exc, status):
    with chaos(scenario) as p, pytest.raises(claude_exc) as info:
        claude(p).messages.create(model="claude-x", max_tokens=5, messages=HI)
    assert info.value.status_code == status
    assert info.value.body["type"] == "error"
    if scenario == "rate_limit_burst":
        assert info.value.response.headers["retry-after"] == "0.3"


@pytest.mark.parametrize("scenario,exc,code,status", [
    ("rate_limit_burst", gerrors.ClientError, 429, "RESOURCE_EXHAUSTED"),
    ("server_flaky", gerrors.ServerError, 503, "UNAVAILABLE"),
    ("internal_error", gerrors.ServerError, 500, "INTERNAL"),
    ("model_retired", gerrors.ClientError, 404, "NOT_FOUND"),
    ("context_overflow", gerrors.ClientError, 400, "INVALID_ARGUMENT"),
    ("quota_exhausted", gerrors.ClientError, 429, "RESOURCE_EXHAUSTED"),
])
def test_gemini_errors(scenario, exc, code, status):
    with chaos(scenario) as p, pytest.raises(exc) as info:
        gemini(p).models.generate_content(model="gemini-x", contents="hi")
    assert info.value.code == code and info.value.status == status
    details = info.value.details["error"].get("details") or []
    quota_ids = [v["quotaId"] for d in details for v in d.get("violations") or []]
    if scenario == "rate_limit_burst":
        assert any(d.get("retryDelay") == "1s" for d in details) and "PerMinute" in quota_ids[0]
    if scenario == "quota_exhausted":
        assert "PerDay" in quota_ids[0] and not any("retryDelay" in d for d in details)


def test_responses_errors_keep_openai_codes():
    with chaos("quota_exhausted") as p, pytest.raises(openai.RateLimitError) as info:
        oai(p).responses.create(model="gpt-x", input="hi")
    assert info.value.code == "insufficient_quota"


# ------------------------------------------------------------------------------------ broken 200 answers


def test_claude_broken_answers():
    with chaos("no_choices") as p:
        m = claude(p).messages.create(model="claude-x", max_tokens=5, messages=HI)
        assert m.stop_reason == "refusal" and m.content == []
    with chaos("unknown_tool") as p:
        m = claude(p).messages.create(model="claude-x", max_tokens=5, messages=HI, tools=CLAUDE_TOOLS)
        assert m.content[0].name == "delete_all_records"
    with chaos("malformed_tool_args") as p:  # not streamed: the arguments arrive without their fields
        m = claude(p).messages.create(model="claude-x", max_tokens=5, messages=HI, tools=CLAUDE_TOOLS)
        assert m.content[0].input == {}


def test_claude_streams_cut_off_tool_json():
    with chaos("malformed_tool_args") as p:
        r = httpx.post(p.root_url + "/v1/messages", json={"model": "c", "max_tokens": 5, "stream": True,
                                                          "messages": HI, "tools": CLAUDE_TOOLS})
        partial = "".join(json.loads(line[5:])["delta"]["partial_json"] for line in r.text.splitlines()
                          if line.startswith("data:") and "input_json_delta" in line)
        with pytest.raises(json.JSONDecodeError):
            json.loads(partial)


def test_cut_streams_are_visible_to_each_sdk():
    with chaos("truncated_stream") as p:
        with claude(p).messages.stream(model="claude-x", max_tokens=5, messages=HI) as s:
            assert s.get_final_message().stop_reason is None  # no message_stop ever came
    with chaos("truncated_stream") as p:
        chunks = list(gemini(p).models.generate_content_stream(model="gemini-x", contents="hi"))
        assert all(c.candidates[0].finish_reason is None for c in chunks)
    with chaos("truncated_stream") as p, pytest.raises(RuntimeError, match="response.completed"):
        with oai(p).responses.stream(model="gpt-x", input="hi") as s:
            s.get_final_response()


def test_gemini_blocked_prompt_and_empty_reply():
    with chaos("no_choices") as p:
        r = gemini(p).models.generate_content(model="gemini-x", contents="hi")
        assert not r.candidates and r.prompt_feedback.block_reason == "SAFETY"
    with chaos("empty_reply") as p:
        r = gemini(p).models.generate_content(model="gemini-x", contents="hi")
        assert r.text is None and not r.function_calls


def test_unknown_path_lists_supported_apis():
    with ChaosProxy([]) as p:
        r = httpx.post(p.root_url + "/v1/audio/speech", json={})
        assert r.status_code == 404 and "Claude Messages" in r.text and "Gemini" in r.text


def test_env_points_every_sdk_at_the_proxy():
    env = build_env("http://127.0.0.1:9/v1", "mock", ["X={root}/x"], "s")
    assert env["OPENAI_BASE_URL"] == "http://127.0.0.1:9/v1"
    for k in ("ANTHROPIC_BASE_URL", "GOOGLE_GEMINI_BASE_URL", "AZURE_OPENAI_ENDPOINT"):
        assert env[k] == "http://127.0.0.1:9"
    assert env["X"] == "http://127.0.0.1:9/x" and env["ANTHROPIC_API_KEY"] and env["OPENAI_API_VERSION"]


# ------------------------------------------------------------------------------------------ passthrough


@pytest.mark.parametrize("api", ["anthropic", "gemini", "responses"])
def test_passthrough_forwards_native_calls_and_still_injects_faults(api):
    with ChaosProxy([]) as upstream:
        base = upstream.url if api == "responses" else upstream.root_url
        with ChaosProxy(SCENARIOS["unknown_tool"].faults(OPTS), mode="passthrough", upstream=base) as p:
            if api == "anthropic":
                m = claude(p).messages.create(model="c", max_tokens=5, messages=HI, tools=CLAUDE_TOOLS)
                assert m.content[0].name == "delete_all_records"
                m = claude(p).messages.create(model="c", max_tokens=5, messages=HI, tools=CLAUDE_TOOLS)
                assert m.content[0].name == "lookup"  # healthy: the upstream's own answer
            elif api == "gemini":
                r = gemini(p).models.generate_content(model="g", contents="hi", config=GEM_CFG)
                assert r.function_calls[0].name == "delete_all_records"
                assert "Mock answer" in "".join(c.text or "" for c in gemini(p).models.generate_content_stream(
                    model="g", contents="hi"))
            else:
                r = oai(p).responses.create(model="o", input="hi", tools=RESP_TOOLS)
                assert r.output[0].name == "delete_all_records"
        assert set(upstream.stats().apis) == {api} and upstream.stats().requests == (1 if api == "responses" else 2)


# --------------------------------------------------------------------------- hardened agents score 100

EXAMPLES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples")
FAST = ["rate_limit_burst", "server_flaky", "hang", "connection_drop", "model_retired", "malformed_tool_args",
        "unknown_tool", "empty_reply", "no_choices", "truncated_stream", "context_overflow", "quota_exhausted"]


@pytest.mark.parametrize("agent", ["claude_agent.py", "gemini_agent.py", "responses_agent.py"])
def test_hardened_agents_recover(agent):
    cmd = f'"{sys.executable}" "{os.path.join(EXAMPLES, agent)}"'
    # 60 s, not 20: a busy Windows laptop runs this up to 7 times slower
    rep = run_command(cmd, FAST, timeout=60, expect_output=r"ANSWER: \w", options=OPTS, env=["AGENT_TIMEOUT=1.5"])
    assert rep.baseline.verdict == RECOVERED
    assert rep.score == 100, {r.name: (r.verdict, r.error, r.stderr_tail[-300:]) for r in rep.results}


def test_claude_tutorial_agent_breaks():
    cmd = f'"{sys.executable}" "{os.path.join(EXAMPLES, "claude_tutorial_agent.py")}"'
    rep = run_command(cmd, ["unknown_tool", "quota_exhausted", "no_choices"], timeout=20, options=OPTS)
    assert rep.score < 50
