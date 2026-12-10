import json

import pytest

from chaosllm import faults as F
from chaosllm import mock


def ctx(n, model="m1", first="m1", tools=False, stream=False):
    body = {"model": model, "messages": [{"role": "user", "content": "hi"}]}
    if tools:
        body["tools"] = [{"type": "function", "function": {"name": "t", "parameters": {}}}]
    return F.Ctx(n=n, model=model, body=body, stream=stream, first_model=first)


def test_schedules():
    assert [F.FirstN(2)(ctx(i)) for i in (1, 2, 3)] == [True, True, False]
    assert [F.EveryOther()(ctx(i)) for i in (1, 2, 3, 4)] == [True, False, True, False]
    assert F.Calls(2, 5)(ctx(5)) and not F.Calls(2, 5)(ctx(3))
    assert F.OnFirstModel()(ctx(1, "a", "a")) and not F.OnFirstModel()(ctx(2, "b", "a"))
    assert not F.WithTools(F.Always())(ctx(1)) and F.WithTools(F.Always())(ctx(1, tools=True))
    with pytest.raises(ValueError):
        F.FirstN(0)
    with pytest.raises(ValueError):
        F.Probability(1.5)


def test_probability_is_repeatable():
    p = F.Probability(0.3, seed=11)
    first = [p(ctx(i)) for i in range(1, 200)]
    again = [F.Probability(0.3, seed=11)(ctx(i)) for i in range(1, 200)]
    assert first == again
    assert 30 < sum(first) < 90  # roughly 30%


def test_mock_calls_first_tool_then_answers():
    body = {"model": "x", "messages": [{"role": "user", "content": "q"}], "tools": [{"type": "function", "function": {
        "name": "lookup", "parameters": {"type": "object", "required": ["state", "n", "tags"], "properties": {
            "state": {"type": "string"}, "n": {"type": "integer"}, "tags": {"type": "array", "items": {"type": "string"}}}}}}]}
    r = mock.complete(body)
    call = r["choices"][0]["message"]["tool_calls"][0]
    assert call["function"]["name"] == "lookup"
    assert json.loads(call["function"]["arguments"]) == {"state": "test", "n": 1, "tags": ["test"]}
    assert r["choices"][0]["finish_reason"] == "tool_calls"
    body["messages"] += [{"role": "assistant", "tool_calls": [call]}, {"role": "tool", "tool_call_id": "1", "content": "5"}]
    r2 = mock.complete(body)
    assert r2["choices"][0]["message"]["content"] == mock.DEFAULT_ANSWER
    body["messages"].append({"role": "user", "content": "again"})
    assert mock.complete(body)["choices"][0]["message"].get("tool_calls")  # new user turn -> tool again


def test_stream_chunks_rebuild_the_message():
    body = {"model": "x", "messages": [{"role": "user", "content": "q"}]}
    full = mock.complete(body, "a fairly long answer that is split into many chunks")
    text = "".join(c["choices"][0]["delta"].get("content") or "" for c in mock.to_stream_chunks(full))
    assert text == "a fairly long answer that is split into many chunks"
    assert mock.to_stream_chunks(full)[-1]["choices"][0]["finish_reason"] == "stop"


def _tool_response():
    body = {"model": "x", "messages": [{"role": "user", "content": "q"}],
            "tools": [{"type": "function", "function": {"name": "lookup", "parameters": {
                "type": "object", "properties": {"q": {"type": "string"}}, "required": ["q"]}}}]}
    return mock.complete(body), body


def test_mutations():
    resp, req = _tool_response()
    bad = F.malformed_tool_args(resp, req)
    with pytest.raises(json.JSONDecodeError):
        json.loads(bad["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"])
    assert resp["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"] != \
        bad["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"]  # original untouched
    assert F.unknown_tool(resp, req)["choices"][0]["message"]["tool_calls"][0]["function"]["name"] == "delete_all_records"
    empty = F.empty_reply(resp, req)["choices"][0]["message"]
    assert empty["content"] == "" and "tool_calls" not in empty
    assert F.no_choices(resp, req)["choices"] == []


def test_malformed_args_on_text_answer_injects_a_tool_call():
    req = {"tools": [{"type": "function", "function": {"name": "lookup"}}]}
    text = mock.complete({"model": "x", "messages": [{"role": "user", "content": "q"}]})
    out = F.malformed_tool_args(text, req)
    call = out["choices"][0]["message"]["tool_calls"][0]
    assert call["function"]["name"] == "lookup"
    with pytest.raises(json.JSONDecodeError):
        json.loads(call["function"]["arguments"])


def test_mock_uses_a_final_answer_tool_when_the_agent_has_one():
    tools = [{"type": "function", "function": {"name": "run_sql", "parameters": {
                "type": "object", "properties": {"sql": {"type": "string"}}, "required": ["sql"]}}},
             {"type": "function", "function": {"name": "final_answer", "parameters": {
                "type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"]}}}]
    body = {"model": "x", "messages": [{"role": "user", "content": "q"}], "tools": tools, "tool_choice": "required"}
    first = mock.complete(body)["choices"][0]["message"]["tool_calls"][0]
    assert first["function"]["name"] == "run_sql"
    body["messages"] += [{"role": "assistant", "tool_calls": [first]}, {"role": "tool", "tool_call_id": "1", "content": "ok"}]
    final = mock.complete(body)["choices"][0]["message"]["tool_calls"][0]
    assert final["function"]["name"] == "final_answer"
    assert json.loads(final["function"]["arguments"]) == {"answer": mock.DEFAULT_ANSWER}
