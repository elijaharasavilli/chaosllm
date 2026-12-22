"""The same agent, hardened. Every fix maps to a ChaosLLM scenario.

Run it under chaos:   chaosllm run "python examples/robust_agent.py" --expect "ANSWER:"
"""
import json
import os
import random
import sys
import time

import openai
from openai import OpenAI

POPULATION = {"kerala": 33_406_061, "bihar": 104_099_452, "goa": 1_458_545}
TOOLS = [{
    "type": "function",
    "function": {
        "name": "lookup_population",
        "description": "Population of an Indian state (Census 2011).",
        "parameters": {"type": "object", "properties": {"state": {"type": "string"}}, "required": ["state"]},
    },
}]
HANDLERS = {"lookup_population": lambda state: str(POPULATION.get(str(state).lower(), "unknown state"))}

MODELS = os.environ.get("AGENT_MODELS", "gpt-4o-mini,gpt-4.1-mini").split(",")  # fallback list   [model_retired]
TIMEOUT = float(os.environ.get("AGENT_TIMEOUT", "20"))  # never wait forever               [hang, slow_model]
MAX_ATTEMPTS = 5  # cap retries                                                           [full_outage]
MAX_STEPS = 8  # cap the agent loop


class AgentError(Exception):
    """A clean, expected failure: we print a friendly message and exit 1 (no traceback)."""


client = OpenAI(base_url=os.environ.get("OPENAI_BASE_URL"), api_key=os.environ.get("OPENAI_API_KEY", "x"),
                timeout=TIMEOUT, max_retries=0)  # we do our own retries below


def backoff(attempt: int, retry_after: float | None) -> None:
    wait = min(8.0, 0.5 * 2 ** attempt) * random.uniform(0.8, 1.2)  # noqa: S311 - backoff jitter, not security
    if retry_after:
        wait = max(wait, retry_after)  # always honour Retry-After        [rate_limit_burst]
    time.sleep(wait)


def retry_after_of(err: openai.APIStatusError) -> float | None:
    try:
        return float(err.response.headers.get("retry-after"))
    except (TypeError, ValueError):
        return None


def read_stream(stream) -> dict:
    """Rebuild one assistant message from streamed chunks."""
    content, calls, finish = "", {}, None
    for chunk in stream:
        if not chunk.choices:  # [no_choices]
            continue
        ch = chunk.choices[0]
        content += ch.delta.content or ""
        for tc in ch.delta.tool_calls or []:
            slot = calls.setdefault(tc.index, {"id": "", "name": "", "arguments": ""})
            slot["id"] = tc.id or slot["id"]
            if tc.function:
                slot["name"] += tc.function.name or ""
                slot["arguments"] += tc.function.arguments or ""
        finish = ch.finish_reason or finish
    if finish is None:  # stream ended without a finish_reason    [truncated_stream]
        raise ConnectionError("stream ended early")
    if not content.strip() and not calls:  # [empty_reply, no_choices]
        raise ValueError("empty reply")
    return {"content": content, "tool_calls": [calls[i] for i in sorted(calls)]}


def recover(err: Exception, attempt: int, model_idx: list) -> None:
    """Decide what one failed call means: wait and retry, switch model, or stop with a clean error."""
    if isinstance(err, openai.RateLimitError):
        if getattr(err, "code", None) == "insufficient_quota":  # not temporary  [quota_exhausted]
            raise AgentError("The AI quota is used up. Please try again later.") from None
        backoff(attempt, retry_after_of(err))
    elif isinstance(err, openai.NotFoundError):  # model retired -> next model       [model_retired]
        if model_idx[0] + 1 >= len(MODELS):
            raise AgentError("No available model.") from None
        model_idx[0] += 1
    elif isinstance(err, openai.BadRequestError):  # don't retry a bad request   [context_overflow]
        raise AgentError(f"The request was rejected: {err.message}") from None
    elif isinstance(err, (openai.InternalServerError, openai.APIConnectionError, ConnectionError, ValueError)):
        backoff(attempt, None)  # 5xx, timeouts, drops            [server_flaky, hang, connection_drop]
    elif isinstance(err, openai.APIStatusError) and err.status_code >= 500:
        backoff(attempt, None)
    elif isinstance(err, openai.APIStatusError):
        raise AgentError(f"AI service error {err.status_code}.") from None
    else:
        raise err


def call_model(messages: list, model_idx: list) -> dict:
    """One model turn with retries. Streams, and rebuilds the message from the chunks."""
    for attempt in range(MAX_ATTEMPTS):
        model = MODELS[model_idx[0]]
        try:
            stream = client.chat.completions.create(model=model, messages=messages, tools=TOOLS, stream=True)
            return read_stream(stream)
        except (openai.APIError, ConnectionError, ValueError) as e:
            recover(e, attempt, model_idx)
    raise AgentError("The AI service is unavailable right now. Please try again in a minute.")  # [full_outage]


def run(question: str) -> str:
    messages = [{"role": "user", "content": question}]
    model_idx = [0]
    for _ in range(MAX_STEPS):
        msg = call_model(messages, model_idx)
        if not msg["tool_calls"]:
            return msg["content"]
        messages.append({"role": "assistant", "content": msg["content"] or None, "tool_calls": [
            {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["arguments"]}}
            for c in msg["tool_calls"]]})
        for c in msg["tool_calls"]:
            if c["name"] not in HANDLERS:  # allow-list only               [unknown_tool]
                result = f"Error: unknown tool '{c['name']}'. Available: {', '.join(HANDLERS)}."
            else:
                try:
                    args = json.loads(c["arguments"] or "{}")  # [malformed_tool_args]
                    result = HANDLERS[c["name"]](**args)
                except (json.JSONDecodeError, TypeError) as e:
                    result = f"Error: invalid arguments ({e}). Please call the tool again with valid JSON."
            messages.append({"role": "tool", "tool_call_id": c["id"], "content": result})
    raise AgentError("The agent ran out of steps.")


if __name__ == "__main__":
    try:
        print("ANSWER:", run("What is the population of Kerala?"))
    except AgentError as e:
        print(f"Sorry: {e}", file=sys.stderr)
        sys.exit(1)
