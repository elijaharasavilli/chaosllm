"""A small, resilient client for the model that writes fixes (any OpenAI-compatible chat API).

It practises what ChaosLLM preaches: a timeout, bounded retries that honour Retry-After, no retries for
errors that can't succeed (bad key, no credits, too-long prompt), and a fallback model when one is retired.
"""

from __future__ import annotations

import os
import random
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
                try:
                    resp = client.post(url, headers=headers, json={"model": model, "messages": messages,
                                                                  "temperature": 0.2})
                except (httpx.TimeoutException, httpx.TransportError) as e:
                    last = f"{model}: {type(e).__name__}"
                    sleep(min(30.0, 2 ** attempt + random.random()))
                    continue
                body = resp.text[:500]
                if resp.status_code == 200:
                    try:
                        data = resp.json()
                        choices = data.get("choices") or []
                        if not choices:
                            raise ValueError("no choices")
                        text = (choices[0].get("message") or {}).get("content") or ""
                    except ValueError as e:
                        last = f"{model}: bad answer ({e})"
                        sleep(min(30.0, 2 ** attempt + random.random()))
                        continue
                    if not text.strip():
                        last = f"{model}: empty answer"
                        sleep(min(30.0, 2 ** attempt + random.random()))
                        continue
                    u = data.get("usage") or {}
                    cfg.usage["calls"] += 1
                    cfg.usage["prompt_tokens"] += int(u.get("prompt_tokens") or 0)
                    cfg.usage["completion_tokens"] += int(u.get("completion_tokens") or 0)
                    return text
                if resp.status_code in (401, 403):
                    raise FixModelError(f"the API key was refused ({resp.status_code}): {body}")
                if "insufficient_quota" in body or "billing" in body.lower():
                    raise FixModelError(f"the account has no credits/quota left: {body}")
                if resp.status_code == 404:
                    last = f"{model}: not found (retired or no access)"
                    break  # next model
                if resp.status_code == 400:
                    raise FixModelError(f"the request was refused (400): {body}")
                last = f"{model}: HTTP {resp.status_code}"
                wait = _retry_after(resp)
                sleep(min(60.0, wait if wait is not None else 2 ** attempt + random.random()))
    raise FixModelError(f"the fixer model didn't answer ({last})")
