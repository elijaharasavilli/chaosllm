"""A hardened agent on OpenAI's Responses API. Every fix maps to a ChaosLLM scenario.

Run it under chaos:   chaosllm run "python examples/responses_agent.py" --expect "ANSWER: \\w"
"""
import json
import os
import random
import sys
import time

import openai
from openai import OpenAI

POPULATION = {"kerala": 33_406_061, "bihar": 104_099_452, "goa": 1_458_545}
TOOLS = [{"type": "function", "name": "lookup_population", "description": "Population of an Indian state.",
          "parameters": {"type": "object", "properties": {"state": {"type": "string"}}, "required": ["state"]}}]
HANDLERS = {"lookup_population": lambda state: str(POPULATION.get(str(state).lower(), "unknown state"))}

MODELS = os.environ.get("AGENT_MODELS", "gpt-5-mini,gpt-4.1-mini").split(",")  # fallback list   [model_retired]
TIMEOUT = float(os.environ.get("AGENT_TIMEOUT", "20"))  # never wait 10 minutes       [hang, slow_model]
MAX_ATTEMPTS = 5  # cap retries                                                       [full_outage]
MAX_STEPS = 8


class AgentError(Exception):
    """A clean, expected failure: a friendly message and exit 1 (no traceback)."""


client = OpenAI(timeout=TIMEOUT, max_retries=0)  # we do our own retries below


def backoff(attempt: int, retry_after: float | None) -> None:
    wait = min(8.0, 0.5 * 2 ** attempt) * random.uniform(0.8, 1.2)  # noqa: S311 - backoff jitter, not security
    if retry_after:
        wait = max(wait, retry_after)  # honour Retry-After               [rate_limit_burst]
    time.sleep(wait)


def retry_after_of(err: openai.APIStatusError) -> float | None:
    try:
        return float(err.response.headers.get("retry-after"))
    except (TypeError, ValueError):
        return None


def call_model(items: list, model_idx: list):
    for attempt in range(MAX_ATTEMPTS):
        try:
            with client.responses.stream(model=MODELS[model_idx[0]], input=items, tools=TOOLS) as stream:
                resp = stream.get_final_response()  # raises if response.completed never came [truncated_stream]
            if not any(i.type == "function_call" for i in resp.output) and not resp.output_text.strip():
                raise ValueError("empty reply")  # [empty_reply, no_choices]
            return resp
        except openai.RateLimitError as e:
            if getattr(e, "code", None) == "insufficient_quota":  # not temporary   [quota_exhausted]
                raise AgentError("The AI quota is used up. Please try again later.") from None
            backoff(attempt, retry_after_of(e))
        except openai.NotFoundError:  # model retired -> next model       [model_retired]
            if model_idx[0] + 1 >= len(MODELS):
                raise AgentError("No available model.") from None
            model_idx[0] += 1
        except openai.BadRequestError as e:  # don't retry a bad request   [context_overflow]
            raise AgentError(f"The request was rejected: {e.message}") from None
        except (openai.InternalServerError, openai.APIConnectionError, RuntimeError, ValueError):
            backoff(attempt, None)  # 5xx, timeouts, drops, cut streams  [server_flaky, hang, connection_drop]
        except openai.APIStatusError as e:
            raise AgentError(f"AI service error {e.status_code}.") from None
    raise AgentError("The AI service is unavailable right now. Please try again in a minute.")  # [full_outage]


def run(question: str) -> str:
    items: list = [{"role": "user", "content": question}]
    model_idx = [0]
    for _ in range(MAX_STEPS):
        resp = call_model(items, model_idx)
        calls = [i for i in resp.output if i.type == "function_call"]
        if not calls:
            return resp.output_text
        for c in calls:
            items.append({"type": "function_call", "call_id": c.call_id, "name": c.name, "arguments": c.arguments})
            if c.name not in HANDLERS:  # allow-list only                     [unknown_tool]
                out = f"Error: unknown tool '{c.name}'. Available: {', '.join(HANDLERS)}."
            else:
                try:
                    out = HANDLERS[c.name](**json.loads(c.arguments or "{}"))  # [malformed_tool_args]
                except (json.JSONDecodeError, TypeError) as e:
                    out = f"Error: invalid arguments ({e}). Please call the tool again with valid JSON."
            items.append({"type": "function_call_output", "call_id": c.call_id, "output": out})
    raise AgentError("The agent ran out of steps.")


if __name__ == "__main__":
    try:
        print("ANSWER:", run("What is the population of Kerala?"))
    except AgentError as e:
        print(f"Sorry: {e}", file=sys.stderr)
        sys.exit(1)
