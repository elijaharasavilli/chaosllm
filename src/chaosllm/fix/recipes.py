"""Fix recipes: the known right fix for each kind of resilience bug.

A recipe does most of the thinking, so a fixer (a model, a coding agent or a person) only has to adapt a
known pattern to the code in front of it. Each recipe names the ChaosLLM scenarios that prove the fix.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Recipe:
    key: str
    title: str
    problem: str  # what goes wrong, in plain words
    steps: tuple[str, ...]  # how to fix it
    example: str  # a short Python example of the fixed pattern
    test_idea: str  # what the regression test should check
    scenarios: tuple[str, ...]  # ChaosLLM scenarios that must pass after the fix
    avoid: tuple[str, ...] = field(default_factory=tuple)  # common wrong fixes


RECIPES: dict[str, Recipe] = {r.key: r for r in [
    Recipe(
        "timeout",
        "Set a request timeout on the AI client",
        "The client is created without a timeout. The OpenAI and Anthropic SDKs then wait up to 10 minutes "
        "for a server that accepted the request but never answers, and retry that twice, so one stuck call "
        "can block the user for half an hour.",
        (
            "Pass an explicit timeout when the client is created (for example 60 s; longer only for very "
            "long generations or streaming).",
            "If the project lets users configure the client, make the timeout a setting with a sensible "
            "default instead of hard-coding it.",
            "Keep the SDK's own retries (or the project's retry loop), so a timed-out call is retried a few "
            "times and then fails with a clear error.",
        ),
        "client = OpenAI(api_key=key, base_url=base_url, timeout=60.0)  # was: no timeout (600 s default)",
        "Point the client at a server that accepts the connection and never answers; the call must fail "
        "within the timeout (well under 600 s).",
        ("hang", "slow_model"),
        ("Don't set a tiny timeout (2-5 s): normal slow answers would fail.",),
    ),
    Recipe(
        "requests_timeout",
        "Set a timeout on raw HTTP calls",
        "requests calls without a timeout wait forever if the server stops answering. In an AI app that "
        "can be the AI API itself or a tool the agent uses (search, web page fetch, your own backend), and "
        "either way the whole agent run hangs.",
        (
            "Add timeout=(connect, read), for example timeout=(10, 120).",
            "Catch the timeout exception and retry a limited number of times, or fail with a clear error.",
        ),
        "resp = requests.post(url, json=body, headers=headers, timeout=(10, 120))",
        "A server that never answers must make the call fail within the timeout.",
        ("hang", "mcp_hang", "web_hang"),
    ),
    Recipe(
        "empty_choices",
        "Handle a reply with no choices",
        "The code reads choices[0] (or candidates[0]) without checking the list is non-empty. Some providers "
        "and gateways return an empty list on content filtering or upstream errors, which crashes with "
        "IndexError: list index out of range.",
        (
            "Check the list before indexing it.",
            "When it is empty, raise a clear, specific error (or retry once if the project treats it as "
            "temporary), including the finish reason or error field if the response has one.",
        ),
        "if not response.choices:\n"
        "    raise RuntimeError(f\"model {model!r} returned no choices: {getattr(response, 'error', None)}\")\n"
        "message = response.choices[0].message",
        "A response with choices=[] must give the clear error (or one retry), never IndexError.",
        ("no_choices", "empty_reply"),
    ),
    Recipe(
        "tool_json",
        "Survive broken tool-call JSON",
        "The model's tool-call arguments are parsed with json.loads without handling bad JSON. Models "
        "sometimes return cut-off or invalid JSON, which crashes the agent.",
        (
            "Wrap the parse in try/except json.JSONDecodeError (ValueError).",
            "On failure, send the error back to the model as the tool result (\"arguments were not valid "
            "JSON: ...\") so it can try again, or retry the model call once. Don't crash the run.",
            "Cap how many times this can repeat, so a model that keeps failing can't loop forever.",
        ),
        "try:\n"
        "    args = json.loads(call.function.arguments or \"{}\")\n"
        "except json.JSONDecodeError as e:\n"
        "    messages.append(tool_error(call.id, f\"arguments were not valid JSON: {e}\"))\n"
        "    continue",
        "A tool call whose arguments are '{\"city\": \"Par' must not crash; the agent must recover or stop "
        "cleanly.",
        ("malformed_tool_args",),
    ),
    Recipe(
        "unknown_tool",
        "Handle a tool name the agent doesn't have",
        "The tool is looked up by the name the model chose, without checking it exists. Models sometimes "
        "call tools that don't exist, which crashes with KeyError.",
        (
            "Check the name first (if name not in tools) or catch KeyError.",
            "Send the model an error tool result listing the real tool names, so it can pick again.",
        ),
        "fn = tools.get(name)\n"
        "if fn is None:\n"
        "    messages.append(tool_error(call.id, f\"unknown tool {name!r}; available: {sorted(tools)}\"))\n"
        "    continue",
        "A tool call to 'get_wether' (not defined) must not crash.",
        ("unknown_tool",),
    ),
    Recipe(
        "bounded_retry",
        "Put a limit on retries",
        "A retry decorator has no stop condition, so during a real outage the app retries forever, hammering "
        "the API and never telling the user.",
        (
            "Add a stop condition: a maximum number of attempts and/or a maximum total wait.",
            "Use exponential backoff with jitter between attempts.",
            "After the last attempt, re-raise a clear error.",
        ),
        "@retry(stop=stop_after_attempt(5), wait=wait_random_exponential(min=1, max=30), reraise=True)",
        "With every call failing (503), the function must give up after the limit with a clear error.",
        ("full_outage", "server_flaky"),
    ),
    Recipe(
        "selective_retry",
        "Only retry errors that can succeed later",
        "Every exception is retried, including errors that will never succeed on retry: a bad request (400), "
        "a wrong key (401/403), a retired model (404) or a prompt that is too long. The user waits through "
        "all the retries and then gets the same error.",
        (
            "Retry only temporary failures: 429 rate limits, 5xx, timeouts and connection errors.",
            "Raise 400/401/403/404 and context-length errors at once (a retired model can switch to a "
            "fallback model if the project has one).",
        ),
        "retry=retry_if_exception_type((RateLimitError, APITimeoutError, APIConnectionError, "
        "InternalServerError))",
        "A 400 'context length exceeded' must fail on the first call, not after every retry.",
        ("context_overflow", "model_retired"),
    ),
    Recipe(
        "quota_no_retry",
        "Don't retry an exhausted quota",
        "Out-of-credit errors also come as HTTP 429 (OpenAI: code insufficient_quota), so retry logic for "
        "rate limits retries them too. No retry can add credits: the user waits minutes, then sees the error.",
        (
            "Before retrying a 429, check the error code/body: insufficient_quota (and daily/billing quota "
            "messages) must not be retried.",
            "Keep retrying normal rate limits, and keep honouring Retry-After.",
        ),
        "def should_retry(e):\n"
        "    if 'insufficient_quota' in str(e):\n"
        "        return False  # billing problem: retrying can't help\n"
        "    return isinstance(e, RateLimitError)",
        "A 429 with code insufficient_quota must fail on the first call; a normal 429 must still retry.",
        ("quota_exhausted", "rate_limit_burst"),
    ),
    Recipe(
        "own_retry",
        "Retry temporary errors somewhere",
        "The SDK's built-in retries are turned off (max_retries=0) and the code has no retry of its own, so a "
        "single 429 or 503 fails the whole task.",
        (
            "Either keep the SDK retries (remove max_retries=0, or set 2-3), or add a small bounded retry "
            "around the call for 429/5xx/timeouts with backoff that honours Retry-After.",
        ),
        "client = OpenAI(max_retries=3, timeout=60.0)",
        "With the first 3 calls returning 429, the task must still finish.",
        ("rate_limit_burst", "server_flaky", "internal_error"),
    ),
]}


def recipe_for(key: str) -> Recipe:
    return RECIPES[key]
