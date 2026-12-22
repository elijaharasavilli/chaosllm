"""Reading native Claude and Gemini requests into the chat format: the pieces both formats share."""

from __future__ import annotations

import json
import uuid
from typing import Any


def _lower_types(schema: Any) -> Any:
    """Gemini schemas may say "STRING"/"OBJECT"; JSON Schema (and the mock) use lowercase."""
    if isinstance(schema, dict):
        out = {k: _lower_types(v) for k, v in schema.items()}
        if isinstance(out.get("type"), str):
            out["type"] = out["type"].lower()
        return out
    if isinstance(schema, list):
        return [_lower_types(x) for x in schema]
    return schema


class _Turn:
    """One message of a native API (Claude or Gemini) on its way to the chat format: its text, tool calls
    and tool results. Both APIs mix these in one message; the chat format splits them up."""

    def __init__(self) -> None:
        self.texts: list[str] = []
        self.calls: list[dict[str, Any]] = []
        self.results: list[dict[str, Any]] = []

    def call(self, call_id: str | None, name: Any, args: Any) -> None:
        self.calls.append({"id": call_id, "type": "function",
                           "function": {"name": name, "arguments": json.dumps(args or {})}})

    def add_to(self, messages: list[dict[str, Any]], from_assistant: bool) -> None:
        if from_assistant:
            msg: dict[str, Any] = {"role": "assistant", "content": " ".join(self.texts) or None}
            if self.calls:
                msg["tool_calls"] = self.calls
            messages.append(msg)
            return
        messages.extend(self.results)
        if self.texts:
            messages.append({"role": "user", "content": " ".join(self.texts)})


def _anthropic_block(b: dict[str, Any], turn: _Turn) -> None:
    kind = b.get("type")
    if kind == "text":
        turn.texts.append(str(b.get("text") or ""))
    elif kind == "tool_use":
        turn.call(b.get("id"), b.get("name"), b.get("input"))
    elif kind == "tool_result":
        out = b.get("content")
        if isinstance(out, list):
            out = " ".join(str(x.get("text") or "") for x in out if isinstance(x, dict))
        turn.results.append({"role": "tool", "tool_call_id": b.get("tool_use_id"), "content": str(out)})


def _gemini_part(p: dict[str, Any], turn: _Turn) -> None:
    if "text" in p:
        turn.texts.append(str(p.get("text") or ""))
    elif "functionCall" in p or "function_call" in p:
        fc = p.get("functionCall") or p.get("function_call") or {}
        turn.call(fc.get("id") or f"call_{uuid.uuid4().hex[:12]}", fc.get("name"), fc.get("args"))
    elif "functionResponse" in p or "function_response" in p:
        fr = p.get("functionResponse") or p.get("function_response") or {}
        turn.results.append({"role": "tool", "tool_call_id": fr.get("id") or fr.get("name"),
                             "content": json.dumps(fr.get("response"))})


def _gemini_tools(body: dict[str, Any]) -> list[dict[str, Any]]:
    tools = []
    for t in body.get("tools") or []:
        for d in t.get("functionDeclarations") or t.get("function_declarations") or []:
            params = d.get("parametersJsonSchema") or d.get("parameters_json_schema") or d.get("parameters") or {}
            tools.append({"type": "function", "function": {"name": d.get("name"), "description": d.get("description", ""),
                                                           "parameters": _lower_types(params)}})
    return tools
