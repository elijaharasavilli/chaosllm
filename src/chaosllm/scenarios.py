"""Built-in chaos scenarios: real failures seen on OpenAI, Gemini, Groq and other LLM APIs."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from . import faults as F
from .faults import Fault

RECOVER = "recover"  # the app must still finish the task
GRACEFUL = "graceful"  # the app may fail, but cleanly: clear error, no crash, no hang


@dataclass
class Scenario:
    name: str
    title: str
    what: str  # what ChaosLLM does
    expect: str  # RECOVER or GRACEFUL
    fix: str  # how to make the app pass
    build: Callable[[Options], list[Fault]]
    max_requests: int | None = None  # more than this = hammering the API
    check_retry_after: bool = False
    tags: list[str] = field(default_factory=list)

    def faults(self, opts: Options | None = None) -> list[Fault]:
        return self.build(opts or Options())


@dataclass
class Options:
    hang_seconds: float = 300.0  # how long a hung request stays silent
    slow_seconds: float = 4.0  # added latency in slow_model
    retry_after: float = 1.0  # Retry-After seconds sent with 429s
    seed: int = 7


def _s(*a, **k) -> Scenario:
    return Scenario(*a, **k)


SCENARIOS: dict[str, Scenario] = {s.name: s for s in [
    _s("rate_limit_burst", "Rate-limit burst (429)",
       "The first 3 calls get HTTP 429 'rate limit exceeded' with a Retry-After header.",
       RECOVER,
       "Retry 429s with exponential backoff, and wait at least the Retry-After time before retrying.",
       lambda o: [Fault("rate_limit (429)", F.FirstN(3), F.ErrorReply(
           429, "Rate limit reached for requests. Please try again later.", "rate_limit_error",
           "rate_limit_exceeded", retry_after=o.retry_after))],
       max_requests=20, check_retry_after=True, tags=["429", "retry"]),

    _s("server_flaky", "Flaky server (503)",
       "Every other call fails with HTTP 503 'model overloaded'.",
       RECOVER,
       "Retry 5xx errors (500, 502, 503, 504) a few times with backoff and jitter.",
       lambda o: [Fault("overloaded (503)", F.EveryOther(), F.ErrorReply(
           503, "The model is overloaded. Please try again later.", "server_error", "overloaded"))],
       max_requests=40, tags=["5xx", "retry"]),

    _s("internal_error", "One-off 500",
       "The first call fails with HTTP 500 'internal server error'.",
       RECOVER,
       "Treat 500 as temporary: retry it at least once.",
       lambda o: [Fault("internal error (500)", F.FirstN(1), F.ErrorReply(
           500, "The server had an error while processing your request.", "server_error", "internal_error"))],
       tags=["5xx", "retry"]),

    _s("slow_model", "Slow model",
       "Every call takes a few extra seconds before answering (default 4 s).",
       RECOVER,
       "Use a client timeout that is longer than normal slow answers (for example 30-60 s), not 2-3 s.",
       lambda o: [Fault(f"latency +{o.slow_seconds:g}s", F.Always(), F.Delay(o.slow_seconds))],
       tags=["latency"]),

    _s("hang", "Hung request",
       "The first call is accepted but never answered: no bytes, no error.",
       RECOVER,
       "Always set a request timeout (the OpenAI SDK default is 10 minutes!) and retry after it fires.",
       lambda o: [Fault("hang", F.FirstN(1), F.Hang(o.hang_seconds))],
       tags=["timeout"]),

    _s("connection_drop", "Dropped connection",
       "The first call's connection is closed before any response is sent.",
       RECOVER,
       "Retry network errors (connection reset / server disconnected), not only HTTP errors.",
       lambda o: [Fault("connection dropped", F.FirstN(1), F.Drop())],
       tags=["network", "retry"]),

    _s("model_retired", "Model retired (404)",
       "The first model your app asks for answers 404 'model not found' on every call.",
       RECOVER,
       "Keep a fallback model list; on 404 model_not_found switch models instead of retrying the dead one.",
       lambda o: [Fault("model not found (404)", F.OnFirstModel(), F.ErrorReply(
           404, "The model does not exist or you do not have access to it.", "invalid_request_error",
           "model_not_found"))],
       max_requests=10, tags=["fallback"]),

    _s("malformed_tool_args", "Broken tool-call JSON",
       "The first tool call the model makes has cut-off, invalid JSON arguments.",
       RECOVER,
       "Wrap json.loads of tool arguments in try/except; send the error back to the model or ask again.",
       lambda o: [Fault("malformed tool JSON", F.WithTools(F.FirstN(1)), F.Mutate(F.malformed_tool_args,
                                                                                  "malformed tool JSON"))],
       tags=["tools", "validation"]),

    _s("unknown_tool", "Hallucinated tool",
       "The model calls a tool that was never offered ('delete_all_records').",
       RECOVER,
       "Only run tools from your allow-list; reply with a tool error like 'unknown tool' and continue.",
       lambda o: [Fault("unknown tool call", F.WithTools(F.FirstN(1)), F.Mutate(F.unknown_tool,
                                                                                "unknown tool call"))],
       tags=["tools", "safety"]),

    _s("empty_reply", "Empty reply",
       "The first call returns HTTP 200 with no text and no tool calls.",
       RECOVER,
       "Check for empty content; retry once or nudge the model instead of showing a blank answer.",
       lambda o: [Fault("empty reply", F.FirstN(1), F.Mutate(F.empty_reply, "empty reply"))],
       tags=["validation"]),

    _s("no_choices", "Empty choices list",
       "The first call returns HTTP 200 with \"choices\": [] (seen with content filters and some gateways).",
       RECOVER,
       "Never index choices[0] blindly; check the list and retry or raise a clear error.",
       lambda o: [Fault("no choices", F.FirstN(1), F.Mutate(F.no_choices, "no choices"))],
       tags=["validation"]),

    _s("truncated_stream", "Stream cut mid-answer",
       "For streaming calls: a couple of chunks arrive, then the connection dies without [DONE].",
       RECOVER,
       "Detect a stream that ends without a finish_reason/[DONE] and retry the request.",
       lambda o: [Fault("stream truncated", F.FirstN(1), F.TruncateStream(after_chunks=2))],
       tags=["streaming"]),

    _s("context_overflow", "Context too long (400)",
       "Every call fails with HTTP 400 'context_length_exceeded'.",
       GRACEFUL,
       "Don't retry a 400 unchanged. Trim or summarise history, or show a clear 'too long' message.",
       lambda o: [Fault("context length exceeded (400)", F.Always(), F.ErrorReply(
           400, "This model's maximum context length is 8192 tokens.", "invalid_request_error",
           "context_length_exceeded"))],
       max_requests=4, tags=["400"]),

    _s("quota_exhausted", "Quota exhausted",
       "Every call fails with HTTP 429 'insufficient_quota' (out of credits / free tier used up).",
       GRACEFUL,
       "insufficient_quota is not temporary: stop quickly and show a clear message instead of retrying.",
       lambda o: [Fault("insufficient quota (429)", F.Always(), F.ErrorReply(
           429, "You exceeded your current quota, please check your plan and billing details.",
           "insufficient_quota", "insufficient_quota"))],
       max_requests=6, tags=["429", "billing"]),

    _s("full_outage", "Full outage",
       "Every call fails with HTTP 503 for the whole run.",
       GRACEFUL,
       "Cap retries (3-5 attempts) and total wait time, then fail with a friendly error. Don't loop forever.",
       lambda o: [Fault("outage (503)", F.Always(), F.ErrorReply(
           503, "Service unavailable.", "server_error", "service_unavailable"))],
       max_requests=12, tags=["5xx", "limits"]),

    _s("chaos_monkey", "Chaos monkey (mixed)",
       "About 40% of calls randomly get a 503, a 429 or a dropped connection (repeatable seed).",
       RECOVER,
       "Combine the fixes: retry 429/5xx/network errors with backoff and a cap.",
       lambda o: [
           Fault("random overloaded (503)", F.Probability(0.15, o.seed), F.ErrorReply(
               503, "The model is overloaded.", "server_error", "overloaded")),
           Fault("random rate limit (429)", F.Probability(0.15, o.seed + 1), F.ErrorReply(
               429, "Rate limit reached.", "rate_limit_error", "rate_limit_exceeded", retry_after=0.5)),
           Fault("random drop", F.Probability(0.10, o.seed + 2), F.Drop()),
       ],
       max_requests=40, tags=["mixed"]),
]}

DEFAULT_SET = [n for n in SCENARIOS]
QUICK_SET = ["rate_limit_burst", "server_flaky", "hang", "connection_drop", "malformed_tool_args", "full_outage"]


def resolve(names: str | list[str] | None) -> list[Scenario]:
    """'all', 'quick', a comma list ('hang,empty_reply') or a list of names."""
    if names is None or names == "all":
        picked = DEFAULT_SET
    elif names == "quick":
        picked = QUICK_SET
    elif isinstance(names, str):
        picked = [x.strip() for x in names.split(",") if x.strip()]
    else:
        picked = list(names)
    unknown = [n for n in picked if n not in SCENARIOS]
    if unknown:
        raise KeyError(f"unknown scenario(s): {', '.join(unknown)}. Run 'chaosllm list' to see all.")
    return [SCENARIOS[n] for n in picked]
