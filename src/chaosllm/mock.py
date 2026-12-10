"""A tiny, deterministic fake LLM that speaks the OpenAI chat-completions format.

Behaviour (good enough to drive most agent loops):
  * If tools are offered and no tool result has come back since the last user message,
    it calls the first tool, filling required arguments from the JSON schema.
  * Otherwise it answers with plain text.
No API key and no network are needed, so chaos runs are free and repeatable.
"""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

DEFAULT_ANSWER = "Mock answer: the task is complete."


def _example_value(schema: dict[str, Any], name: str = "") -> Any:
    if "enum" in schema and schema["enum"]:
        return schema["enum"][0]
    if "default" in schema:
        return schema["default"]
    t = schema.get("type")
    if isinstance(t, list):
        t = next((x for x in t if x != "null"), "string")
    if t == "integer":
        return 1
    if t == "number":
        return 1.0
    if t == "boolean":
        return True
    if t == "array":
        return [_example_value(schema.get("items") or {"type": "string"})]
    if t == "object":
        return _example_args(schema)
    if any(w in name.lower() for w in ("answer", "text", "message", "content", "summary", "response")):
        return DEFAULT_ANSWER
    return "test"


def _example_args(schema: dict[str, Any]) -> dict[str, Any]:
    props = schema.get("properties") or {}
    required = schema.get("required") or list(props)[:1]
    return {k: _example_value(props.get(k) or {}, k) for k in required}


def _tool_results_since_last_user(messages: list[dict[str, Any]]) -> int:
    count = 0
    for m in reversed(messages):
        if m.get("role") == "user":
            break
        if m.get("role") == "tool":
            count += 1
    return count


_FINISH_WORDS = ("final", "answer", "respond", "finish", "submit", "reply", "done")


def _finisher(tools: list[dict[str, Any]]) -> dict[str, Any] | None:
    """A tool that ends the agent loop, like 'final_answer' or 'respond_to_user'."""
    for t in tools:
        name = ((t.get("function") or {}).get("name") or "").lower()
        if any(w in name for w in _FINISH_WORDS):
            return t
    return None


def complete(body: dict[str, Any], answer: str = DEFAULT_ANSWER) -> dict[str, Any]:
    """Return a full (non-streaming) chat.completion object."""
    messages = body.get("messages") or []
    tools = body.get("tools") or []
    model = body.get("model") or "mock-model"
    message: dict[str, Any] = {"role": "assistant", "content": None}
    finish = "stop"
    tool_choice = body.get("tool_choice")
    done = _tool_results_since_last_user(messages)
    finisher = _finisher(tools)
    pick = None
    if tools and tool_choice != "none":
        if done == 0:
            pick = tools[0]  # first turn: use the first tool
        elif finisher is not None and finisher is not tools[0]:
            pick = finisher  # agents that end with a 'final_answer'-style tool
        elif tool_choice == "required":
            pick = finisher or tools[0]
    if pick is not None:
        fn = pick.get("function") or {}
        args = _example_args(fn.get("parameters") or {})
        message["tool_calls"] = [
            {
                "id": f"call_{uuid.uuid4().hex[:12]}",
                "type": "function",
                "function": {"name": fn.get("name", "tool"), "arguments": json.dumps(args)},
            }
        ]
        finish = "tool_calls"
    else:
        message["content"] = answer
    prompt_tokens = sum(len(str(m.get("content") or "")) // 4 + 1 for m in messages)
    completion_tokens = len(str(message.get("content") or "")) // 4 + 1
    return {
        "id": f"chatcmpl-{uuid.uuid4().hex[:16]}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [{"index": 0, "message": message, "finish_reason": finish, "logprobs": None}],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }


def to_stream_chunks(response: dict[str, Any]) -> list[dict[str, Any]]:
    """Split a full completion into chat.completion.chunk objects (as an API would stream it)."""
    base = {"id": response["id"], "object": "chat.completion.chunk", "created": response["created"],
            "model": response["model"]}
    choice = (response.get("choices") or [{}])[0] if response.get("choices") else None
    if choice is None:
        return [{**base, "choices": []}]
    msg = choice.get("message") or {}
    chunks = [{**base, "choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}, "finish_reason": None}]}]
    content = msg.get("content") or ""
    step = 12
    for i in range(0, len(content), step):
        chunks.append({**base, "choices": [{"index": 0, "delta": {"content": content[i:i + step]}, "finish_reason": None}]})
    for idx, call in enumerate(msg.get("tool_calls") or []):
        fn = call.get("function") or {}
        chunks.append({**base, "choices": [{"index": 0, "delta": {"tool_calls": [{
            "index": idx, "id": call.get("id"), "type": "function",
            "function": {"name": fn.get("name"), "arguments": ""}}]}, "finish_reason": None}]})
        args = fn.get("arguments") or ""
        for i in range(0, len(args), step):
            chunks.append({**base, "choices": [{"index": 0, "delta": {"tool_calls": [{
                "index": idx, "function": {"arguments": args[i:i + step]}}]}, "finish_reason": None}]})
    chunks.append({**base, "choices": [{"index": 0, "delta": {}, "finish_reason": choice.get("finish_reason", "stop")}]})
    return chunks


def models_list(names: list[str] | None = None) -> dict[str, Any]:
    names = names or ["mock-model"]
    return {"object": "list", "data": [{"id": n, "object": "model", "created": 0, "owned_by": "chaosllm"} for n in names]}
