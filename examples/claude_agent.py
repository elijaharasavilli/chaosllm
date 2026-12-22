"""A hardened Claude agent (Anthropic SDK, native Messages API). Every fix maps to a ChaosLLM scenario.

Run it under chaos:   chaosllm run "python examples/claude_agent.py" --expect "ANSWER: \\w"
The Anthropic SDK reads ANTHROPIC_BASE_URL, which ChaosLLM sets to its proxy.
"""
import os
import random
import sys
import time

import anthropic

POPULATION = {"kerala": 33_406_061, "bihar": 104_099_452, "goa": 1_458_545}
TOOLS = [{
    "name": "lookup_population",
    "description": "Population of an Indian state (Census 2011).",
    "input_schema": {"type": "object", "properties": {"state": {"type": "string"}}, "required": ["state"]},
}]
HANDLERS = {"lookup_population": lambda state: str(POPULATION.get(str(state).lower(), "unknown state"))}

MODELS = os.environ.get("AGENT_MODELS", "claude-sonnet-4-5,claude-haiku-4-5").split(",")  # [model_retired]
TIMEOUT = float(os.environ.get("AGENT_TIMEOUT", "20"))  # never wait 10 minutes          [hang, slow_model]
MAX_ATTEMPTS = 5  # cap retries                                                          [full_outage]
MAX_STEPS = 8


class AgentError(Exception):
    """A clean, expected failure: a friendly message and exit 1 (no traceback)."""


client = anthropic.Anthropic(timeout=TIMEOUT, max_retries=0)  # we do our own retries below


def backoff(attempt: int, retry_after: float | None) -> None:
    wait = min(8.0, 0.5 * 2 ** attempt) * random.uniform(0.8, 1.2)  # noqa: S311 - backoff jitter, not security
    if retry_after:
        wait = max(wait, retry_after)  # honour retry-after                [rate_limit_burst]
    time.sleep(wait)


def retry_after_of(err: anthropic.APIStatusError) -> float | None:
    try:
        return float(err.response.headers.get("retry-after"))
    except (TypeError, ValueError):
        return None


def call_model(messages: list, model_idx: list):
    for attempt in range(MAX_ATTEMPTS):
        try:
            with client.messages.stream(model=MODELS[model_idx[0]], max_tokens=1024, messages=messages,
                                        tools=TOOLS) as stream:
                msg = stream.get_final_message()
            if msg.stop_reason is None:  # the stream ended before message_stop   [truncated_stream]
                raise ConnectionError("stream ended early")
            if not any(b.type == "tool_use" or (b.type == "text" and b.text.strip()) for b in msg.content):
                raise ValueError("empty reply")  # also a refusal with no content [empty_reply, no_choices]
            return msg
        except anthropic.RateLimitError as e:
            backoff(attempt, retry_after_of(e))
        except anthropic.NotFoundError:  # model retired -> next model           [model_retired]
            if model_idx[0] + 1 >= len(MODELS):
                raise AgentError("No available model.") from None
            model_idx[0] += 1
        except anthropic.BadRequestError as e:  # too long, or no credits: don't retry [context_overflow, quota]
            raise AgentError(f"The request was rejected: {e.message}") from None
        except (anthropic.InternalServerError, anthropic.APIConnectionError, ConnectionError, ValueError):
            backoff(attempt, None)  # 500, 529 overloaded, timeouts, drops  [server_flaky, hang, connection_drop]
        except anthropic.APIStatusError as e:
            raise AgentError(f"AI service error {e.status_code}.") from None
    raise AgentError("The AI service is unavailable right now. Please try again in a minute.")  # [full_outage]


def run(question: str) -> str:
    messages = [{"role": "user", "content": question}]
    model_idx = [0]
    for _ in range(MAX_STEPS):
        msg = call_model(messages, model_idx)
        calls = [b for b in msg.content if b.type == "tool_use"]
        if not calls:
            return "".join(b.text for b in msg.content if b.type == "text")
        messages.append({"role": "assistant", "content": msg.content})
        results = []
        for c in calls:
            if c.name not in HANDLERS:  # allow-list only                         [unknown_tool]
                text, bad = f"Error: unknown tool '{c.name}'. Available: {', '.join(HANDLERS)}.", True
            else:
                try:
                    text, bad = HANDLERS[c.name](**(c.input or {})), False
                except TypeError as e:  # missing or cut-off arguments          [malformed_tool_args]
                    text, bad = f"Error: invalid arguments ({e}). Please call the tool again.", True
            results.append({"type": "tool_result", "tool_use_id": c.id, "content": text, "is_error": bad})
        messages.append({"role": "user", "content": results})
    raise AgentError("The agent ran out of steps.")


if __name__ == "__main__":
    try:
        print("ANSWER:", run("What is the population of Kerala?"))
    except AgentError as e:
        print(f"Sorry: {e}", file=sys.stderr)
        sys.exit(1)
