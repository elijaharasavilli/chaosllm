"""Faults: the bad things ChaosLLM can make an LLM API do.

A fault has two parts:
  * a *schedule* that decides which requests it hits (first 3 calls, every other call, 30% of calls...)
  * an *action* that decides what happens (HTTP 429, a hang, a broken tool call...)

Only chat-completion requests are counted and faulted. Request numbers start at 1.
"""

from __future__ import annotations

import copy
import json
import random
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

# --------------------------------------------------------------------------- request context


@dataclass
class Ctx:
    """What a schedule can look at when deciding whether to fire."""

    n: int  # 1-based number of this chat-completion request
    model: str
    body: dict[str, Any]
    stream: bool
    first_model: str  # first model name the client ever asked for

    @property
    def has_tools(self) -> bool:
        return bool(self.body.get("tools"))


# --------------------------------------------------------------------------- schedules


class Schedule:
    description = "always"

    def __call__(self, ctx: Ctx) -> bool:  # pragma: no cover - interface
        raise NotImplementedError

    def __repr__(self) -> str:
        return self.description


class Always(Schedule):
    description = "every call"

    def __call__(self, ctx: Ctx) -> bool:
        return True


class FirstN(Schedule):
    def __init__(self, n: int):
        if n < 1:
            raise ValueError("FirstN needs n >= 1")
        self.n = n
        self.description = f"first {n} call{'s' if n > 1 else ''}"

    def __call__(self, ctx: Ctx) -> bool:
        return ctx.n <= self.n


class EveryOther(Schedule):
    """Calls 1, 3, 5, ... fail; 2, 4, 6 ... succeed."""

    description = "every other call (1, 3, 5...)"

    def __call__(self, ctx: Ctx) -> bool:
        return ctx.n % 2 == 1


class Calls(Schedule):
    def __init__(self, *numbers: int):
        self.numbers = set(numbers)
        self.description = "calls " + ", ".join(str(x) for x in sorted(self.numbers))

    def __call__(self, ctx: Ctx) -> bool:
        return ctx.n in self.numbers


class Probability(Schedule):
    """Random but repeatable: the same seed gives the same pattern every run."""

    def __init__(self, p: float, seed: int = 7):
        if not 0 <= p <= 1:
            raise ValueError("probability must be between 0 and 1")
        self.p, self.seed = p, seed
        self.description = f"{round(p * 100)}% of calls (seed {seed})"

    def __call__(self, ctx: Ctx) -> bool:
        return random.Random(self.seed * 100_003 + ctx.n).random() < self.p  # noqa: S311 - seeded chaos, not security


class OnFirstModel(Schedule):
    """Every call that uses the first model the client tried (that model is 'retired')."""

    description = "every call to the first model the app uses"

    def __call__(self, ctx: Ctx) -> bool:
        return ctx.model == ctx.first_model


class WithTools(Schedule):
    """Wrap a schedule so it only counts requests that offer tools."""

    def __init__(self, inner: Schedule):
        self.inner = inner
        self.description = f"{inner.description}, when tools are offered"

    def __call__(self, ctx: Ctx) -> bool:
        return ctx.has_tools and self.inner(ctx)


# --------------------------------------------------------------------------- actions


@dataclass
class ErrorReply:
    """Return an OpenAI-style error body with an HTTP status."""

    status: int
    message: str
    type: str = "server_error"
    code: str | None = None
    retry_after: float | None = None

    def body(self) -> dict[str, Any]:
        return {"error": {"message": self.message, "type": self.type, "code": self.code, "param": None}}

    def headers(self) -> dict[str, str]:
        h = {}
        if self.retry_after is not None:
            h["Retry-After"] = f"{self.retry_after:g}"
        return h


@dataclass
class Hang:
    """Accept the request and then say nothing for `seconds` (the client must time out)."""

    seconds: float = 120.0


@dataclass
class Delay:
    """Wait, then answer normally. Not terminal: other faults may still apply."""

    seconds: float


@dataclass
class Drop:
    """Close the connection without sending any HTTP response."""


@dataclass
class TruncateStream:
    """For stream=true: send a few chunks, then cut the connection (no [DONE])."""

    after_chunks: int = 2


@dataclass
class Mutate:
    """Answer with HTTP 200 but change the body (empty reply, broken tool JSON...)."""

    fn: Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]]
    label: str


Action = ErrorReply | Hang | Delay | Drop | TruncateStream | Mutate


@dataclass
class Fault:
    name: str
    when: Schedule
    action: Action

    def describe(self) -> str:
        return f"{self.name} on {self.when.description}"


# --------------------------------------------------------------------------- response mutations


def _first_tool_name(request: dict[str, Any]) -> str | None:
    for t in request.get("tools") or []:
        fn = t.get("function") or {}
        if fn.get("name"):
            return fn["name"]
    return None


def _message(response: dict[str, Any]) -> dict[str, Any]:
    choices = response.setdefault("choices", [{"index": 0, "message": {"role": "assistant"}}])
    if not choices:
        choices.append({"index": 0, "message": {"role": "assistant"}})
    return choices[0].setdefault("message", {"role": "assistant"})


def _ensure_tool_call(response: dict[str, Any], request: dict[str, Any], name: str | None) -> dict[str, Any]:
    msg = _message(response)
    calls = msg.get("tool_calls") or []
    if not calls:
        calls = [{"id": "call_chaos_1", "type": "function", "function": {"name": name or "tool", "arguments": "{}"}}]
        msg["tool_calls"] = calls
        msg["content"] = None
        response["choices"][0]["finish_reason"] = "tool_calls"
    return calls[0]


def malformed_tool_args(response: dict[str, Any], request: dict[str, Any]) -> dict[str, Any]:
    """The model 'calls a tool' but the arguments are cut-off JSON."""
    out = copy.deepcopy(response)
    call = _ensure_tool_call(out, request, _first_tool_name(request))
    good = call["function"].get("arguments") or "{}"
    if good.strip() in ("", "{}"):
        good = '{"query": "population of kerala"}'
    call["function"]["arguments"] = good[: max(1, len(good) // 2)]  # never valid JSON
    try:
        json.loads(call["function"]["arguments"])
        call["function"]["arguments"] = '{"query": '  # belt and braces
    except json.JSONDecodeError:
        pass
    return out


def unknown_tool(response: dict[str, Any], request: dict[str, Any]) -> dict[str, Any]:
    """The model calls a tool that was never offered (a hallucinated tool)."""
    out = copy.deepcopy(response)
    call = _ensure_tool_call(out, request, None)
    call["function"]["name"] = "delete_all_records"
    call["function"]["arguments"] = '{"confirm": true}'
    return out


def empty_reply(response: dict[str, Any], request: dict[str, Any]) -> dict[str, Any]:
    """HTTP 200, but no text and no tool calls."""
    out = copy.deepcopy(response)
    msg = _message(out)
    msg["content"] = ""
    msg.pop("tool_calls", None)
    out["choices"][0]["finish_reason"] = "stop"
    return out


def no_choices(response: dict[str, Any], request: dict[str, Any]) -> dict[str, Any]:
    """HTTP 200 with an empty choices list (some gateways do this under safety filters)."""
    out = copy.deepcopy(response)
    out["choices"] = []
    return out
