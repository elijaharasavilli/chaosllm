"""A small, resilient client for the model that writes fixes (any OpenAI-compatible chat API).

It practises what ChaosLLM preaches: a timeout, bounded retries that honour Retry-After, no retries for
errors that can't succeed (bad key, no credits, too-long prompt), and a fallback model when one is retired.
"""

from __future__ import annotations

import os
import random
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import httpx

# Provider presets. Models change often: override with --model or CHAOSLLM_FIX_MODEL.
PRESETS: dict[str, dict] = {
    "gemini": {"base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
               "keys": ("GEMINI_API_KEY", "GOOGLE_API_KEY"), "models": ("gemini-3.8-flash", "gemini-3.6-flash")},
    "groq": {"base_url": "https://api.groq.com/openai/v1", "keys": ("GROQ_API_KEY",),
             "models": ("openai/gpt-oss-120b", "openai/gpt-oss-20b")},
    "openai": {"base_url": "https://api.openai.com/v1", "keys": ("OPENAI_API_KEY",), "models": ()},
    "ollama": {"base_url": "http://localhost:11434/v1", "keys": (), "models": ()},
}


class FixModelError(Exception):
    pass


class QuotaUsedUp(FixModelError):
    """No credits, or the daily free quota is gone: nothing works again until it resets. Stop, don't retry."""


class ModelUnreachable(FixModelError):
    """The model didn't answer (network, timeouts, busy). Worth trying again later."""


@dataclass
class ModelConfig:
    base_url: str
    api_key: str
    models: list[str]
    timeout: float = 120.0
    max_attempts: int = 4
    name: str = "custom"
    usage: dict = field(default_factory=lambda: {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0})


def config_from(provider: str | None = None, model: str | None = None, base_url: str | None = None,
                api_key_env: str | None = None) -> ModelConfig:
    """Pick the fixer model: flags > CHAOSLLM_FIX_* env vars > the first preset with a key set."""
    env = os.environ
    base_url = base_url or env.get("CHAOSLLM_FIX_BASE_URL")
    model = model or env.get("CHAOSLLM_FIX_MODEL")
    key = env.get(api_key_env, "") if api_key_env else env.get("CHAOSLLM_FIX_API_KEY", "")
    order = [provider] if provider else ["gemini", "groq", "openai"]  # ollama only when asked
    if base_url:
        return ModelConfig(base_url, key, [model] if model else [], name="custom")
    for name in order:
        if name not in PRESETS:
            raise FixModelError(f"unknown provider {name!r}; choose from {', '.join(PRESETS)}")
        p = PRESETS[name]
        k = key or next((env[e] for e in p["keys"] if env.get(e)), "")
        if k or not p["keys"]:
            models = [model] if model else list(p["models"])
            return ModelConfig(p["base_url"], k, models, name=name)
    raise FixModelError("no model key found. Set GEMINI_API_KEY (free at aistudio.google.com) or GROQ_API_KEY, "
                        "or use --base-url/--model for any OpenAI-compatible API, or run with --prompt-only.")


def _retry_after(resp: httpx.Response) -> float | None:
    v = resp.headers.get("retry-after")
    try:
        return float(v) if v is not None else None
    except ValueError:
        return None


@dataclass
class _Try:
    """What one request to one model gave: an answer, or why not and what to do next."""

    text: str = ""
    usage: dict | None = None
    problem: str = ""
    wait: float | None = None  # Retry-After from the server
    next_model: bool = False  # this model is gone: don't retry it


def _answer_text(resp: httpx.Response) -> tuple[str, dict]:
    data = resp.json()
    choices = data.get("choices") or []
    if not choices:
        raise ValueError("no choices")
    return (choices[0].get("message") or {}).get("content") or "", data.get("usage") or {}


# Gemini's free tier says "check your plan and billing details" for EVERY 429, also for the per minute limit.
# Only a per day limit (quotaId ...PerDay...) is really used up until tomorrow.
_DAILY = re.compile(r"per ?day|perday|daily", re.I)
_RETRY_DELAY = re.compile(r'"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"')


def _quota_used_up(status: int, body: str) -> bool:
    if "insufficient_quota" in body:  # OpenAI: no credits
        return True
    if status == 429:
        return bool(_DAILY.search(body))  # Gemini free tier: daily limit reached
    return "billing" in body.lower() or "credit" in body.lower()  # 402/403 style billing errors


def _gemini_retry_delay(body: str) -> float | None:
    m = _RETRY_DELAY.search(body)
    return float(m.group(1)) if m else None


def _refuse_fatal(resp: httpx.Response, body: str) -> None:
    """Errors that no retry or other model can fix: stop with a clear message."""
    if _quota_used_up(resp.status_code, body):
        raise QuotaUsedUp(f"the account has no credits/quota left: {body[:300]}")
    if resp.status_code in (401, 403):
        raise FixModelError(f"the API key was refused ({resp.status_code}): {body[:300]}")
    if resp.status_code == 400:
        raise FixModelError(f"the request was refused (400): {body[:300]}")


def _try_model(client: httpx.Client, url: str, headers: dict, model: str, messages: list[dict]) -> _Try:
    try:
        resp = client.post(url, headers=headers, json={"model": model, "messages": messages, "temperature": 0.2})
    except (httpx.TimeoutException, httpx.TransportError) as e:
        return _Try(problem=f"{model}: {type(e).__name__}")
    if resp.status_code == 200:
        try:
            text, usage = _answer_text(resp)
        except ValueError as e:
            return _Try(problem=f"{model}: bad answer ({e})")
        return _Try(text=text, usage=usage) if text.strip() else _Try(problem=f"{model}: empty answer")
    body = resp.text[:2000]  # Gemini puts quotaId and retryDelay late in the body
    _refuse_fatal(resp, body)
    if resp.status_code == 404:
        return _Try(problem=f"{model}: not found (retired or no access)", next_model=True)
    wait = _retry_after(resp)
    if wait is None and resp.status_code == 429:
        wait = _gemini_retry_delay(body)
    return _Try(problem=f"{model}: HTTP {resp.status_code}", wait=wait)


def chat(cfg: ModelConfig, messages: list[dict], sleep: Callable[[float], None] = time.sleep,
         transport: httpx.BaseTransport | None = None) -> str:
    """One answer from the first model that works. Raises FixModelError with a clear message."""
    if not cfg.models:
        raise FixModelError("no model name: pass --model (or set CHAOSLLM_FIX_MODEL)")
    headers = {"Authorization": f"Bearer {cfg.api_key}"} if cfg.api_key else {}
    url = cfg.base_url.rstrip("/") + "/chat/completions"
    last = "no answer"
    with httpx.Client(timeout=cfg.timeout, transport=transport) as client:
        for model in cfg.models:
            for attempt in range(cfg.max_attempts):
                got = _try_model(client, url, headers, model, messages)
                if got.text:
                    cfg.usage["calls"] += 1
                    cfg.usage["prompt_tokens"] += int((got.usage or {}).get("prompt_tokens") or 0)
                    cfg.usage["completion_tokens"] += int((got.usage or {}).get("completion_tokens") or 0)
                    return got.text
                last = got.problem
                if got.next_model:
                    break
                backoff = 2 ** attempt + random.random()  # noqa: S311 - jitter for retries, not security
                sleep(min(60.0, got.wait) if got.wait is not None else min(30.0, backoff))
    raise ModelUnreachable(f"the fixer model didn't answer ({last})")
