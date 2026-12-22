"""A hardened Gemini agent (Google Gen AI SDK, native generateContent). Every fix maps to a ChaosLLM scenario.

Run it under chaos:   chaosllm run "python examples/gemini_agent.py" --expect "ANSWER: \\w"
The Google Gen AI SDK reads GOOGLE_GEMINI_BASE_URL, which ChaosLLM sets to its proxy.
"""
import os
import random
import re
import sys
import time

import httpx
from google import genai
from google.genai import errors, types

POPULATION = {"kerala": 33_406_061, "bihar": 104_099_452, "goa": 1_458_545}
LOOKUP = types.FunctionDeclaration(
    name="lookup_population", description="Population of an Indian state (Census 2011).",
    parameters_json_schema={"type": "object", "properties": {"state": {"type": "string"}}, "required": ["state"]})
CONFIG = types.GenerateContentConfig(tools=[types.Tool(function_declarations=[LOOKUP])])
HANDLERS = {"lookup_population": lambda state: str(POPULATION.get(str(state).lower(), "unknown state"))}

MODELS = os.environ.get("AGENT_MODELS", "gemini-3-flash,gemini-3-flash-lite").split(",")  # [model_retired]
TIMEOUT = float(os.environ.get("AGENT_TIMEOUT", "20"))  # seconds                     [hang, slow_model]
MAX_ATTEMPTS = 5  # cap retries                                                       [full_outage]
MAX_STEPS = 8


class AgentError(Exception):
    """A clean, expected failure: a friendly message and exit 1 (no traceback)."""


NETWORK_ERRORS: tuple = (httpx.HTTPError, ConnectionError, TimeoutError)
try:  # newer google-genai versions use the httpx2 package
    import httpx2
    NETWORK_ERRORS += (httpx2.HTTPError,)
except ImportError:
    pass

client = genai.Client(http_options=types.HttpOptions(timeout=int(TIMEOUT * 1000)))  # no SDK retries: ours below


def backoff(attempt: int, retry_after: float | None) -> None:
    wait = min(8.0, 0.5 * 2 ** attempt) * random.uniform(0.8, 1.2)  # noqa: S311 - backoff jitter, not security
    if retry_after:
        wait = max(wait, retry_after)  # honour RetryInfo.retryDelay      [rate_limit_burst]
    time.sleep(wait)


def details_of(err: errors.APIError) -> list:
    body = err.details if isinstance(err.details, dict) else {}
    return (body.get("error") or {}).get("details") or []


def retry_delay_of(err: errors.APIError) -> float | None:
    for d in details_of(err):
        m = re.fullmatch(r"([\d.]+)s", str(d.get("retryDelay") or ""))
        if m:
            return float(m.group(1))
    return None


def is_daily_quota(err: errors.APIError) -> bool:
    """Gemini sends 429 for both. A per-minute limit passes; a used-up daily quota won't come back today."""
    ids = [v.get("quotaId", "") for d in details_of(err) for v in d.get("violations") or []]
    return any("PerDay" in i for i in ids)


def read_stream(stream) -> list:
    """Collect the reply's parts from the streamed chunks."""
    parts, finish = [], None
    for chunk in stream:
        if not chunk.candidates:  # blocked prompt: no candidates       [no_choices]
            continue
        cand = chunk.candidates[0]
        parts += (cand.content.parts if cand.content and cand.content.parts else [])
        finish = cand.finish_reason or finish
    if finish is None:  # the stream ended without a finish reason      [truncated_stream]
        raise ConnectionError("stream ended early")
    if not any(p.function_call or (p.text or "").strip() for p in parts):
        raise ValueError("empty reply")  # [empty_reply, no_choices]
    return parts


def recover_client_error(err: errors.ClientError, attempt: int, model_idx: list) -> None:
    """A 4xx from Gemini: wait on a per-minute limit, switch model if retired, otherwise stop cleanly."""
    if err.code == 429:
        if is_daily_quota(err):  # not temporary                          [quota_exhausted]
            raise AgentError("The AI quota is used up. Please try again later.") from None
        backoff(attempt, retry_delay_of(err))
    elif err.code == 404:  # model retired -> next model          [model_retired]
        if model_idx[0] + 1 >= len(MODELS):
            raise AgentError("No available model.") from None
        model_idx[0] += 1
    else:  # 400 and friends: don't retry                      [context_overflow]
        raise AgentError(f"The request was rejected: {err.message}") from None


def call_model(contents: list, model_idx: list) -> list:
    """One model turn with retries. Streams, and returns the reply's parts."""
    for attempt in range(MAX_ATTEMPTS):
        try:
            return read_stream(client.models.generate_content_stream(model=MODELS[model_idx[0]], contents=contents,
                                                                     config=CONFIG))
        except errors.ClientError as e:
            recover_client_error(e, attempt, model_idx)
        except (errors.ServerError, *NETWORK_ERRORS, ValueError):
            backoff(attempt, None)  # 500, 503, timeouts, drops   [server_flaky, hang, connection_drop]
    raise AgentError("The AI service is unavailable right now. Please try again in a minute.")  # [full_outage]


def run(question: str) -> str:
    contents = [types.Content(role="user", parts=[types.Part(text=question)])]
    model_idx = [0]
    for _ in range(MAX_STEPS):
        parts = call_model(contents, model_idx)
        calls = [p.function_call for p in parts if p.function_call]
        if not calls:
            return "".join(p.text or "" for p in parts)
        contents.append(types.Content(role="model", parts=parts))
        answers = []
        for c in calls:
            if c.name not in HANDLERS:  # allow-list only                       [unknown_tool]
                result = {"error": f"unknown tool '{c.name}'. Available: {', '.join(HANDLERS)}."}
            else:
                try:
                    result = {"result": HANDLERS[c.name](**(c.args or {}))}
                except TypeError as e:  # missing arguments                [malformed_tool_args]
                    result = {"error": f"invalid arguments ({e}). Please call the tool again."}
            answers.append(types.Part.from_function_response(name=c.name or "", response=result))
        contents.append(types.Content(role="user", parts=answers))
    raise AgentError("The agent ran out of steps.")


if __name__ == "__main__":
    try:
        print("ANSWER:", run("What is the population of Kerala?"))
    except AgentError as e:
        print(f"Sorry: {e}", file=sys.stderr)
        sys.exit(1)
