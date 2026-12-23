"""Rebuild one full answer from a real API's streaming events, so a streamed run can be recorded too."""

from __future__ import annotations

import json
from typing import Any


def events(lines: list[str]) -> list[dict[str, Any]]:
    """The JSON payloads of the `data:` lines."""
    out = []
    for line in lines:
        if not line.startswith("data:"):
            continue
        try:
            data = json.loads(line[5:].strip())
        except ValueError:  # [DONE] and keep-alives
            continue
        if isinstance(data, dict):
            out.append(data)
    return out


def _openai(evs: list[dict[str, Any]]) -> dict[str, Any] | None:
    text, calls, finish = "", {}, None
    head: dict[str, Any] = {}
    usage = None
    for e in evs:
        head = head or e
        usage = e.get("usage") or usage
        for ch in e.get("choices") or []:
            if ch.get("index", 0) != 0:
                continue
            delta = ch.get("delta") or {}
            text += delta.get("content") or ""
            for tc in delta.get("tool_calls") or []:
                slot = calls.setdefault(tc.get("index", 0), {"id": "", "type": "function",
                                                             "function": {"name": "", "arguments": ""}})
                slot["id"] = tc.get("id") or slot["id"]
                fn = tc.get("function") or {}
                slot["function"]["name"] += fn.get("name") or ""
                slot["function"]["arguments"] += fn.get("arguments") or ""
            finish = ch.get("finish_reason") or finish
    if finish is None:  # the stream was cut: not a healthy answer
        return None
    msg: dict[str, Any] = {"role": "assistant", "content": text or None}
    if calls:
        msg["tool_calls"] = [calls[i] for i in sorted(calls)]
    return {"id": head.get("id"), "object": "chat.completion", "created": head.get("created"),
            "model": head.get("model"), "choices": [{"index": 0, "message": msg, "finish_reason": finish}],
            **({"usage": usage} if usage else {})}


def _responses(evs: list[dict[str, Any]]) -> dict[str, Any] | None:
    return next((e.get("response") for e in evs if e.get("type") == "response.completed"), None)


def _anthropic(evs: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not any(e.get("type") == "message_stop" for e in evs):
        return None
    message: dict[str, Any] = {}
    blocks: dict[int, dict[str, Any]] = {}
    for e in evs:
        kind = e.get("type")
        if kind == "message_start":
            message = dict(e.get("message") or {})
        elif kind == "content_block_start":
            blocks[e["index"]] = {**(e.get("content_block") or {}), "_json": ""}
        elif kind == "content_block_delta":
            _anthropic_delta(blocks[e["index"]], e.get("delta") or {})
        elif kind == "message_delta":
            message.update({k: v for k, v in (e.get("delta") or {}).items() if v is not None})
            message["usage"] = {**(message.get("usage") or {}), **(e.get("usage") or {})}
    try:
        message["content"] = [_anthropic_done(blocks[i]) for i in sorted(blocks)]
    except ValueError:  # a tool call cut off by the token limit
        return None
    return message


def _anthropic_delta(block: dict[str, Any], delta: dict[str, Any]) -> None:
    if delta.get("type") == "text_delta":
        block["text"] = (block.get("text") or "") + (delta.get("text") or "")
    elif delta.get("type") == "input_json_delta":
        block["_json"] += delta.get("partial_json") or ""


def _anthropic_done(block: dict[str, Any]) -> dict[str, Any]:
    raw = block.pop("_json")
    return {**block, "input": json.loads(raw)} if raw else block


def _gemini(evs: list[dict[str, Any]]) -> dict[str, Any] | None:
    parts: list[Any] = []
    last: dict[str, Any] = {}
    finished = False
    for e in evs:
        last = {**last, **e}
        for cand in (e.get("candidates") or [])[:1]:
            parts += (cand.get("content") or {}).get("parts") or []
            finished = finished or bool(cand.get("finishReason"))
    if not finished:
        return None
    return {**last, "candidates": [{"content": {"role": "model", "parts": parts}, "finishReason": "STOP"}]}


_BY_API = {"openai": _openai, "azure": _openai, "responses": _responses, "anthropic": _anthropic, "gemini": _gemini}


def rebuild(api: str, lines: list[str]) -> dict[str, Any] | None:
    """The full answer in the API's own (non-streaming) format, or None if the stream did not finish."""
    return _BY_API[api](events(lines))
