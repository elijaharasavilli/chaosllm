"""API formats: how ChaosLLM speaks OpenAI chat, OpenAI Responses, Azure OpenAI, Claude and Gemini.

Inside, ChaosLLM always works with one shape: an OpenAI chat-completions request and response. Each format here
translates a native request into that shape (so schedules, the mock LLM and the response mutations work the same
for every API) and translates the answer back, including streaming events and error bodies, so the app's own
SDK sees exactly what the real API would send.
"""

from __future__ import annotations

import json
import time
import uuid
from typing import Any
from urllib.parse import parse_qsl, urlencode

from . import mock
from .faults import ErrorReply


def _sse(data: Any, event: str | None = None) -> bytes:
    text = data if isinstance(data, str) else json.dumps(data)
    return ((f"event: {event}\n" if event else "") + f"data: {text}\n\n").encode()


def error_kind(e: ErrorReply) -> str:
    """What an ErrorReply means, independent of any API's wording."""
    code = (e.code or "") + " " + (e.type or "")
    if e.status == 429:
        return "quota" if "insufficient_quota" in code else "rate_limit"
    if e.status == 404:
        return "not_found"
    if e.status == 400:
        return "context" if "context" in code else "bad_request"
    if e.status == 503:
        return "unavailable"
    if e.status >= 500:
        return "server"
    return "other"


def _choice_message(chat: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """(assistant message, finish_reason), or (None, '') for an empty choices list."""
    choices = chat.get("choices") or []
    if not choices:
        return None, ""
    return choices[0].get("message") or {}, choices[0].get("finish_reason") or "stop"


def _parse_args(raw: str | None) -> tuple[dict[str, Any], bool]:
    """(arguments, ok). Cut-off JSON gives ({}, False)."""
    try:
        val = json.loads(raw or "{}")
        return (val if isinstance(val, dict) else {}), isinstance(val, dict)
    except json.JSONDecodeError:
        return {}, False


def _tokens(chat: dict[str, Any]) -> tuple[int, int]:
    u = chat.get("usage") or {}
    return int(u.get("prompt_tokens") or 1), int(u.get("completion_tokens") or 1)


def _chunks(text: str, size: int = 12) -> list[str]:
    return [text[i:i + size] for i in range(0, len(text), size)] or []


class Format:
    """One API format. Subclasses override what differs."""

    name = "openai"
    label = "OpenAI chat completions"

    def match(self, path: str) -> bool:
        return path.endswith("/chat/completions")

    # request ------------------------------------------------------------------------------------------
    def is_stream(self, body: dict[str, Any], path: str, query: str) -> bool:
        return bool(body.get("stream"))

    def to_chat(self, body: dict[str, Any], path: str, query: str) -> dict[str, Any]:
        return body

    # response -----------------------------------------------------------------------------------------
    def from_chat(self, chat: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
        return chat

    def chat_from_native(self, native: dict[str, Any]) -> dict[str, Any]:
        return native

    def stream_events(self, chat: dict[str, Any], body: dict[str, Any]) -> list[bytes]:
        events = [_sse(c) for c in mock.to_stream_chunks(chat)]
        if (body.get("stream_options") or {}).get("include_usage") and chat.get("usage"):
            events.append(_sse({"id": chat.get("id"), "object": "chat.completion.chunk", "created": chat.get("created"),
                                "model": chat.get("model"), "choices": [], "usage": chat["usage"]}))
        events.append(_sse("[DONE]"))
        return events

    def error(self, e: ErrorReply, model: str) -> tuple[int, dict[str, Any], dict[str, str]]:
        return e.status, e.body(), e.headers()

    # passthrough --------------------------------------------------------------------------------------
    def upstream_url(self, upstream: str, path: str, query: str, stream: bool) -> str:
        return f"{upstream}/chat/completions"

    def non_stream_body(self, body: dict[str, Any]) -> dict[str, Any]:
        out = dict(body)
        out["stream"] = False
        out.pop("stream_options", None)
        return out


class AzureOpenAI(Format):
    """Azure OpenAI: OpenAI bodies, but the model (deployment) is in the URL and the query has api-version."""

    name = "azure"
    label = "Azure OpenAI"

    def match(self, path: str) -> bool:
        return "/openai/deployments/" in path and path.endswith("/chat/completions")

    def to_chat(self, body: dict[str, Any], path: str, query: str) -> dict[str, Any]:
        out = dict(body)
        out.setdefault("model", path.split("/openai/deployments/", 1)[1].split("/", 1)[0])
        return out

    def upstream_url(self, upstream: str, path: str, query: str, stream: bool) -> str:
        return f"{upstream}{path}" + (f"?{query}" if query else "")


# ------------------------------------------------------------------------------------------- OpenAI Responses


class OpenAIResponses(Format):
    name = "responses"
    label = "OpenAI Responses"

    def match(self, path: str) -> bool:
        return path.endswith("/responses")

    def to_chat(self, body: dict[str, Any], path: str, query: str) -> dict[str, Any]:
        messages: list[dict[str, Any]] = []
        if body.get("instructions"):
            messages.append({"role": "system", "content": str(body["instructions"])})
        items = body.get("input")
        if isinstance(items, str):
            items = [{"role": "user", "content": items}]
        for it in items or []:
            kind = it.get("type") or "message"
            if kind == "function_call":
                messages.append({"role": "assistant", "content": None, "tool_calls": [{
                    "id": it.get("call_id"), "type": "function",
                    "function": {"name": it.get("name"), "arguments": it.get("arguments") or "{}"}}]})
            elif kind == "function_call_output":
                messages.append({"role": "tool", "tool_call_id": it.get("call_id"), "content": str(it.get("output"))})
            elif kind == "message":
                content = it.get("content")
                if isinstance(content, list):
                    content = " ".join(str(p.get("text") or "") for p in content if isinstance(p, dict))
                messages.append({"role": it.get("role") or "user", "content": content})
        tools = [{"type": "function", "function": {"name": t.get("name"), "description": t.get("description", ""),
                                                   "parameters": t.get("parameters") or {}}}
                 for t in body.get("tools") or [] if t.get("type") == "function"]
        choice = body.get("tool_choice")
        if isinstance(choice, dict):
            choice = "required"
        return {"model": body.get("model") or "", "messages": messages, "tools": tools, "tool_choice": choice,
                "stream": bool(body.get("stream"))}

    def from_chat(self, chat: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
        msg, _ = _choice_message(chat)
        output: list[dict[str, Any]] = []
        if msg is not None:
            if msg.get("content"):
                output.append(self._message_item(msg["content"]))
            for call in msg.get("tool_calls") or []:
                fn = call.get("function") or {}
                output.append({"type": "function_call", "id": f"fc_{uuid.uuid4().hex[:16]}",
                               "call_id": call.get("id") or f"call_{uuid.uuid4().hex[:12]}",
                               "name": fn.get("name"), "arguments": fn.get("arguments") or "", "status": "completed"})
            if not output:  # empty reply: a message with no text
                output.append(self._message_item(""))
        p, c = _tokens(chat)
        return {"id": f"resp_{uuid.uuid4().hex[:24]}", "object": "response", "created_at": int(time.time()),
                "status": "completed", "model": chat.get("model") or body.get("model"), "output": output,
                "parallel_tool_calls": True, "tool_choice": body.get("tool_choice") or "auto", "tools": [],
                "usage": {"input_tokens": p, "output_tokens": c, "total_tokens": p + c,
                          "input_tokens_details": {"cached_tokens": 0},
                          "output_tokens_details": {"reasoning_tokens": 0}}}

    @staticmethod
    def _message_item(text: str) -> dict[str, Any]:
        return {"type": "message", "id": f"msg_{uuid.uuid4().hex[:16]}", "role": "assistant", "status": "completed",
                "content": [{"type": "output_text", "text": text, "annotations": []}]}

    def chat_from_native(self, native: dict[str, Any]) -> dict[str, Any]:
        text, calls = "", []
        for it in native.get("output") or []:
            if it.get("type") == "message":
                text += "".join(p.get("text") or "" for p in it.get("content") or [] if isinstance(p, dict))
            elif it.get("type") == "function_call":
                calls.append({"id": it.get("call_id"), "type": "function",
                              "function": {"name": it.get("name"), "arguments": it.get("arguments") or ""}})
        u = native.get("usage") or {}
        msg: dict[str, Any] = {"role": "assistant", "content": text or None}
        if calls:
            msg["tool_calls"] = calls
        return {"id": native.get("id"), "object": "chat.completion", "created": int(time.time()),
                "model": native.get("model"), "choices": [{"index": 0, "message": msg,
                                                           "finish_reason": "tool_calls" if calls else "stop"}],
                "usage": {"prompt_tokens": u.get("input_tokens", 1), "completion_tokens": u.get("output_tokens", 1)}}

    def stream_events(self, chat: dict[str, Any], body: dict[str, Any]) -> list[bytes]:
        final = self.from_chat(chat, body)
        seq = iter(range(10_000))
        events: list[bytes] = []

        def ev(kind: str, **data: Any) -> None:
            events.append(_sse({"type": kind, "sequence_number": next(seq), **data}, kind))

        start = {**final, "status": "in_progress", "output": [], "usage": None}
        ev("response.created", response=start)
        ev("response.in_progress", response=start)
        for idx, item in enumerate(final["output"]):
            if item["type"] == "message":
                text = item["content"][0]["text"]
                ev("response.output_item.added", output_index=idx,
                   item={**item, "status": "in_progress", "content": []})
                part = {"type": "output_text", "text": "", "annotations": []}
                ev("response.content_part.added", item_id=item["id"], output_index=idx, content_index=0, part=part)
                for piece in _chunks(text):
                    ev("response.output_text.delta", item_id=item["id"], output_index=idx, content_index=0,
                       delta=piece, logprobs=[])
                ev("response.output_text.done", item_id=item["id"], output_index=idx, content_index=0, text=text,
                   logprobs=[])
                ev("response.content_part.done", item_id=item["id"], output_index=idx, content_index=0,
                   part={**part, "text": text})
            else:
                ev("response.output_item.added", output_index=idx,
                   item={**item, "arguments": "", "status": "in_progress"})
                for piece in _chunks(item["arguments"]):
                    ev("response.function_call_arguments.delta", item_id=item["id"], output_index=idx, delta=piece)
                ev("response.function_call_arguments.done", item_id=item["id"], output_index=idx,
                   arguments=item["arguments"], name=item["name"])
            ev("response.output_item.done", output_index=idx, item=item)
        ev("response.completed", response=final)
        return events

    def upstream_url(self, upstream: str, path: str, query: str, stream: bool) -> str:
        return f"{upstream}/responses"


# ------------------------------------------------------------------------------------------------- Claude


class AnthropicMessages(Format):
    """Claude's native Messages API (POST /v1/messages)."""

    name = "anthropic"
    label = "Claude (Anthropic Messages)"

    def match(self, path: str) -> bool:
        return path.endswith("/v1/messages") or path == "/messages"

    def to_chat(self, body: dict[str, Any], path: str, query: str) -> dict[str, Any]:
        messages: list[dict[str, Any]] = []
        system = body.get("system")
        if isinstance(system, list):
            system = " ".join(str(b.get("text") or "") for b in system if isinstance(b, dict))
        if system:
            messages.append({"role": "system", "content": system})
        for m in body.get("messages") or []:
            content = m.get("content")
            if isinstance(content, str):
                messages.append({"role": m.get("role"), "content": content})
                continue
            texts, calls, results = [], [], []
            for b in content or []:
                kind = b.get("type")
                if kind == "text":
                    texts.append(str(b.get("text") or ""))
                elif kind == "tool_use":
                    calls.append({"id": b.get("id"), "type": "function", "function": {
                        "name": b.get("name"), "arguments": json.dumps(b.get("input") or {})}})
                elif kind == "tool_result":
                    out = b.get("content")
                    if isinstance(out, list):
                        out = " ".join(str(x.get("text") or "") for x in out if isinstance(x, dict))
                    results.append({"role": "tool", "tool_call_id": b.get("tool_use_id"), "content": str(out)})
            if m.get("role") == "assistant":
                msg: dict[str, Any] = {"role": "assistant", "content": " ".join(texts) or None}
                if calls:
                    msg["tool_calls"] = calls
                messages.append(msg)
            else:
                messages.extend(results)
                if texts:
                    messages.append({"role": "user", "content": " ".join(texts)})
        tools = [{"type": "function", "function": {"name": t.get("name"), "description": t.get("description", ""),
                                                   "parameters": t.get("input_schema") or {}}}
                 for t in body.get("tools") or [] if t.get("name")]
        choice = (body.get("tool_choice") or {}).get("type")
        choice = {"any": "required", "tool": "required", "none": "none"}.get(choice or "", None)
        return {"model": body.get("model") or "", "messages": messages, "tools": tools, "tool_choice": choice,
                "stream": bool(body.get("stream"))}

    def _blocks(self, chat: dict[str, Any], stream: bool) -> tuple[list[dict[str, Any]], str]:
        msg, finish = _choice_message(chat)
        if msg is None:  # no choices -> Claude declines to answer
            return [], "refusal"
        blocks: list[dict[str, Any]] = []
        if msg.get("content"):
            blocks.append({"type": "text", "text": msg["content"]})
        for call in msg.get("tool_calls") or []:
            fn = call.get("function") or {}
            args, ok = _parse_args(fn.get("arguments"))
            block = {"type": "tool_use", "id": "toolu_" + uuid.uuid4().hex[:20], "name": fn.get("name"),
                     "input": args}
            if stream and not ok:
                block["_raw"] = fn.get("arguments") or ""  # streamed as-is: the client gets cut-off JSON
            blocks.append(block)
        return blocks, "tool_use" if msg.get("tool_calls") else "end_turn"

    def _message(self, chat: dict[str, Any], body: dict[str, Any], content: list[dict[str, Any]],
                 stop: str | None) -> dict[str, Any]:
        p, c = _tokens(chat)
        return {"id": "msg_" + uuid.uuid4().hex[:24], "type": "message", "role": "assistant",
                "model": chat.get("model") or body.get("model"), "content": content, "stop_reason": stop,
                "stop_sequence": None, "usage": {"input_tokens": p, "output_tokens": c}}

    def from_chat(self, chat: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
        blocks, stop = self._blocks(chat, stream=False)
        return self._message(chat, body, blocks, stop)

    def chat_from_native(self, native: dict[str, Any]) -> dict[str, Any]:
        text, calls = "", []
        for b in native.get("content") or []:
            if b.get("type") == "text":
                text += b.get("text") or ""
            elif b.get("type") == "tool_use":
                calls.append({"id": b.get("id"), "type": "function",
                              "function": {"name": b.get("name"), "arguments": json.dumps(b.get("input") or {})}})
        msg: dict[str, Any] = {"role": "assistant", "content": text or None}
        if calls:
            msg["tool_calls"] = calls
        u = native.get("usage") or {}
        return {"id": native.get("id"), "object": "chat.completion", "created": int(time.time()),
                "model": native.get("model"), "choices": [{"index": 0, "message": msg,
                                                           "finish_reason": "tool_calls" if calls else "stop"}],
                "usage": {"prompt_tokens": u.get("input_tokens", 1), "completion_tokens": u.get("output_tokens", 1)}}

    def stream_events(self, chat: dict[str, Any], body: dict[str, Any]) -> list[bytes]:
        blocks, stop = self._blocks(chat, stream=True)
        start = self._message(chat, body, [], None)
        start["usage"]["output_tokens"] = 1
        events = [_sse({"type": "message_start", "message": start}, "message_start")]
        for i, b in enumerate(blocks):
            if b["type"] == "text":
                events.append(_sse({"type": "content_block_start", "index": i,
                                    "content_block": {"type": "text", "text": ""}}, "content_block_start"))
                for piece in _chunks(b["text"]):
                    events.append(_sse({"type": "content_block_delta", "index": i,
                                        "delta": {"type": "text_delta", "text": piece}}, "content_block_delta"))
            else:
                raw = b.pop("_raw", None)
                events.append(_sse({"type": "content_block_start", "index": i, "content_block": {
                    "type": "tool_use", "id": b["id"], "name": b["name"], "input": {}}}, "content_block_start"))
                for piece in _chunks(raw if raw is not None else json.dumps(b["input"])):
                    events.append(_sse({"type": "content_block_delta", "index": i, "delta": {
                        "type": "input_json_delta", "partial_json": piece}}, "content_block_delta"))
            events.append(_sse({"type": "content_block_stop", "index": i}, "content_block_stop"))
        _, out_tokens = _tokens(chat)
        events.append(_sse({"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None},
                            "usage": {"output_tokens": out_tokens}}, "message_delta"))
        events.append(_sse({"type": "message_stop"}, "message_stop"))
        return events

    def error(self, e: ErrorReply, model: str) -> tuple[int, dict[str, Any], dict[str, str]]:
        kind = error_kind(e)
        status, etype, message = {
            "rate_limit": (429, "rate_limit_error", "Number of request tokens has exceeded your per-minute rate "
                                                    "limit. Please try again later."),
            "unavailable": (529, "overloaded_error", "Overloaded"),
            "server": (500, "api_error", "Internal server error"),
            "not_found": (404, "not_found_error", f"model: {model}"),
            "context": (400, "invalid_request_error", "prompt is too long: 210000 tokens > 200000 maximum"),
            "quota": (400, "invalid_request_error", "Your credit balance is too low to access the Anthropic API. "
                                                    "Please go to Plans & Billing to upgrade or purchase credits."),
        }.get(kind, (e.status, "api_error", e.message))
        headers = {"request-id": "req_" + uuid.uuid4().hex[:24]}
        if e.retry_after is not None:
            headers["retry-after"] = f"{e.retry_after:g}"
        return status, {"type": "error", "error": {"type": etype, "message": message}}, headers

    def upstream_url(self, upstream: str, path: str, query: str, stream: bool) -> str:
        return f"{upstream}{path}" + (f"?{query}" if query else "")


# ------------------------------------------------------------------------------------------------- Gemini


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


class GeminiNative(Format):
    """Gemini's native API (POST /v1beta/models/{model}:generateContent and :streamGenerateContent)."""

    name = "gemini"
    label = "Gemini (native generateContent)"

    def match(self, path: str) -> bool:
        return path.endswith(":generateContent") or path.endswith(":streamGenerateContent")

    def is_stream(self, body: dict[str, Any], path: str, query: str) -> bool:
        return path.endswith(":streamGenerateContent")

    @staticmethod
    def model_of(path: str) -> str:
        return path.rsplit("/models/", 1)[-1].split(":", 1)[0]

    def to_chat(self, body: dict[str, Any], path: str, query: str) -> dict[str, Any]:
        messages: list[dict[str, Any]] = []
        system = body.get("systemInstruction") or body.get("system_instruction")
        if system:
            parts = system.get("parts") if isinstance(system, dict) else None
            text = " ".join(str(p.get("text") or "") for p in parts or []) if parts else str(system)
            messages.append({"role": "system", "content": text})
        for c in body.get("contents") or []:
            texts, calls, results = [], [], []
            for p in c.get("parts") or []:
                if "text" in p:
                    texts.append(str(p.get("text") or ""))
                elif "functionCall" in p or "function_call" in p:
                    fc = p.get("functionCall") or p.get("function_call") or {}
                    calls.append({"id": fc.get("id") or f"call_{uuid.uuid4().hex[:12]}", "type": "function",
                                  "function": {"name": fc.get("name"), "arguments": json.dumps(fc.get("args") or {})}})
                elif "functionResponse" in p or "function_response" in p:
                    fr = p.get("functionResponse") or p.get("function_response") or {}
                    results.append({"role": "tool", "tool_call_id": fr.get("id") or fr.get("name"),
                                    "content": json.dumps(fr.get("response"))})
            if c.get("role") == "model":
                msg: dict[str, Any] = {"role": "assistant", "content": " ".join(texts) or None}
                if calls:
                    msg["tool_calls"] = calls
                messages.append(msg)
            else:
                messages.extend(results)
                if texts:
                    messages.append({"role": "user", "content": " ".join(texts)})
        tools = []
        for t in body.get("tools") or []:
            for d in t.get("functionDeclarations") or t.get("function_declarations") or []:
                params = (d.get("parametersJsonSchema") or d.get("parameters_json_schema") or d.get("parameters")
                          or {})
                tools.append({"type": "function", "function": {"name": d.get("name"),
                                                               "description": d.get("description", ""),
                                                               "parameters": _lower_types(params)}})
        mode = (((body.get("toolConfig") or body.get("tool_config") or {}).get("functionCallingConfig") or {})
                .get("mode") or "").upper()
        choice = {"ANY": "required", "NONE": "none"}.get(mode)
        return {"model": self.model_of(path), "messages": messages, "tools": tools, "tool_choice": choice,
                "stream": self.is_stream(body, path, query)}

    def _response(self, chat: dict[str, Any], parts: list[dict[str, Any]], finish: str | None,
                  usage: bool = True) -> dict[str, Any]:
        cand: dict[str, Any] = {"content": {"role": "model", "parts": parts}, "index": 0}
        if finish:
            cand["finishReason"] = finish
        out: dict[str, Any] = {"candidates": [cand], "modelVersion": chat.get("model") or "",
                               "responseId": uuid.uuid4().hex[:20]}
        if usage:
            p, c = _tokens(chat)
            out["usageMetadata"] = {"promptTokenCount": p, "candidatesTokenCount": c, "totalTokenCount": p + c}
        return out

    def _parts(self, msg: dict[str, Any]) -> list[dict[str, Any]]:
        parts: list[dict[str, Any]] = []
        if msg.get("content"):
            parts.append({"text": msg["content"]})
        for call in msg.get("tool_calls") or []:
            fn = call.get("function") or {}
            args, _ = _parse_args(fn.get("arguments"))  # cut-off JSON can't exist here: args lose their fields
            parts.append({"functionCall": {"name": fn.get("name"), "args": args}})
        return parts

    def from_chat(self, chat: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
        msg, _ = _choice_message(chat)
        if msg is None:  # no choices -> the prompt was blocked
            p, _ = _tokens(chat)
            return {"promptFeedback": {"blockReason": "SAFETY"}, "modelVersion": chat.get("model") or "",
                    "usageMetadata": {"promptTokenCount": p, "totalTokenCount": p}}
        return self._response(chat, self._parts(msg), "STOP")

    def chat_from_native(self, native: dict[str, Any]) -> dict[str, Any]:
        cands = native.get("candidates") or []
        if not cands:
            return {"id": "gemini", "object": "chat.completion", "created": int(time.time()),
                    "model": native.get("modelVersion"), "choices": []}
        text, calls = "", []
        for p in (cands[0].get("content") or {}).get("parts") or []:
            if "text" in p and not p.get("thought"):
                text += p.get("text") or ""
            elif "functionCall" in p:
                fc = p["functionCall"]
                calls.append({"id": fc.get("id") or f"call_{uuid.uuid4().hex[:12]}", "type": "function",
                              "function": {"name": fc.get("name"), "arguments": json.dumps(fc.get("args") or {})}})
        msg: dict[str, Any] = {"role": "assistant", "content": text or None}
        if calls:
            msg["tool_calls"] = calls
        u = native.get("usageMetadata") or {}
        return {"id": native.get("responseId") or "gemini", "object": "chat.completion", "created": int(time.time()),
                "model": native.get("modelVersion"), "choices": [{"index": 0, "message": msg,
                                                                  "finish_reason": "tool_calls" if calls else "stop"}],
                "usage": {"prompt_tokens": u.get("promptTokenCount", 1),
                          "completion_tokens": u.get("candidatesTokenCount", 1)}}

    def stream_events(self, chat: dict[str, Any], body: dict[str, Any]) -> list[bytes]:
        msg, _ = _choice_message(chat)
        if msg is None:
            return [_sse(self.from_chat(chat, body))]
        events = [_sse(self._response(chat, [{"text": piece}], None, usage=False))
                  for piece in _chunks(msg.get("content") or "", 24)]
        calls = [p for p in self._parts(msg) if "functionCall" in p]
        last = self._response(chat, calls, "STOP")
        if not calls and not events:
            last = self._response(chat, [], "STOP")
        events.append(_sse(last))
        return events

    def error(self, e: ErrorReply, model: str) -> tuple[int, dict[str, Any], dict[str, str]]:
        kind = error_kind(e)
        details: list[dict[str, Any]] = []
        if kind == "rate_limit":
            status, gstatus, message = 429, "RESOURCE_EXHAUSTED", "Resource has been exhausted (e.g. check quota)."
            details.append({"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [{
                "quotaMetric": "generativelanguage.googleapis.com/generate_content_free_tier_requests",
                "quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"}]})
            if e.retry_after is not None:
                details.append({"@type": "type.googleapis.com/google.rpc.RetryInfo",
                                "retryDelay": f"{max(1, round(e.retry_after))}s"})
        elif kind == "quota":
            status, gstatus = 429, "RESOURCE_EXHAUSTED"
            message = ("You exceeded your current quota, please check your plan and billing details. "
                       "Quota exceeded for metric: generativelanguage.googleapis.com/generate_content_free_tier"
                       "_requests, limit: 0")
            details.append({"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [{
                "quotaMetric": "generativelanguage.googleapis.com/generate_content_free_tier_requests",
                "quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]})
        else:
            status, gstatus, message = {
                "unavailable": (503, "UNAVAILABLE", "The model is overloaded. Please try again later."),
                "server": (500, "INTERNAL", "An internal error has occurred. Please retry or report it."),
                "not_found": (404, "NOT_FOUND", f"models/{model} is not found for API version v1beta, or is not "
                                                "supported for generateContent."),
                "context": (400, "INVALID_ARGUMENT", "The input token count (1048577) exceeds the maximum number "
                                                     "of tokens allowed (1048576)."),
            }.get(kind, (e.status, "UNKNOWN", e.message))
        err: dict[str, Any] = {"code": status, "message": message, "status": gstatus}
        if details:
            err["details"] = details
        return status, {"error": err}, {}

    def upstream_url(self, upstream: str, path: str, query: str, stream: bool) -> str:
        q = dict(parse_qsl(query))
        if not stream:
            path = path.replace(":streamGenerateContent", ":generateContent")
            q.pop("alt", None)
        return f"{upstream}{path}" + (f"?{urlencode(q)}" if q else "")

    def non_stream_body(self, body: dict[str, Any]) -> dict[str, Any]:
        return body


# Order matters: Azure before plain OpenAI chat.
FORMATS: list[Format] = [AzureOpenAI(), Format(), OpenAIResponses(), AnthropicMessages(), GeminiNative()]
BY_NAME = {f.name: f for f in FORMATS}


def detect(path: str) -> Format | None:
    for f in FORMATS:
        if f.match(path):
            return f
    return None

