<div align="center">

# ChaosLLM

**Chaos testing for LLM apps and AI agents.**
Find out how your app behaves when the AI API rate-limits you, goes down, hangs, or returns broken tool calls,
*before* your users find out.

[![CI](https://github.com/elijaharasavilli/chaosllm/actions/workflows/ci.yml/badge.svg)](https://github.com/elijaharasavilli/chaosllm/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.10%2B-0b0b0c?logo=python&logoColor=C6F432)
![Scenarios](https://img.shields.io/badge/scenarios-16-C6F432?labelColor=0b0b0c)
![License](https://img.shields.io/badge/license-MIT-C6F432?labelColor=0b0b0c)
[![PyPI](https://img.shields.io/pypi/v/chaosllm?color=C6F432&labelColor=0b0b0c)](https://pypi.org/project/chaosllm/)

<img src="docs/report-before.png" alt="ChaosLLM report: a typical tutorial agent scores F" width="49%" />
<img src="docs/report-after.png" alt="ChaosLLM report: the hardened agent scores A" width="49%" />

</div>

### 🎬 Demo (58 s, with voiceover)

https://github.com/user-attachments/assets/2ff51605-094e-4910-8ac6-2a5a88b52b0c

## Why

Every LLM app talks to an API that fails in ways normal tests never cover:

- free tiers answer **429 rate limit** in the middle of a task
- models get **retired** and start answering 404
- a request **hangs** forever (the OpenAI SDK's default timeout is 10 minutes)
- the model returns **cut-off JSON** in a tool call, or calls a **tool that doesn't exist**
- a stream **dies halfway** through the answer

Unit tests use happy fake responses, so these bugs ship. ChaosLLM sits between your app and the API and makes
those failures happen on purpose, one scenario at a time, then gives your app a **resilience score** and tells you
exactly what to fix.

I built it after my own project ([Ask India's Data](https://github.com/elijaharasavilli/Ask-Indias-Data)) kept
breaking on free-tier 429s, retired models and dropped Gemini thought signatures.

## Features

- **16 real failure scenarios**: 429 with Retry-After, 503, 500, latency, hangs, dropped connections, a retired
  model, cut-off tool JSON, a hallucinated tool, empty replies, empty `choices`, a cut stream, context overflow,
  quota exhausted, a full outage and a random mix
- **A resilience score and a grade** for your app, with a fix tip for every failed scenario
- **Extra checks**: does your app hammer the API, and does it respect Retry-After?
- **No code changes**: your app only needs to read `OPENAI_BASE_URL`
- **Free and offline by default**: a built-in fake LLM answers, so runs need no key and no internet
- **Passthrough mode** for real APIs: OpenAI, Gemini, Groq, OpenRouter, Ollama, vLLM
- **Reports** in the terminal, HTML, Markdown and JSON
- **pytest plugin** and a **CI gate** (`--fail-under`)
- **Case studies**: my own app (93.3 → 100), plus smolagents, shell_gpt and llm ([read them](case-studies/))

## Quick start

```bash
pip install chaosllm          # or: pip install -e .  from a clone
chaosllm run "python my_agent.py" --expect "ANSWER: \w" -o report.html
```

Your app only needs to read the standard `OPENAI_BASE_URL` environment variable (the official OpenAI SDK does
this automatically). ChaosLLM sets it to its proxy for each run. If your app uses its own variable name:

```bash
chaosllm run "python app.py" --env MY_APP_BASE_URL={url}
```

The command runs directly, without a shell. If it needs pipes, `&&` or redirects, add `--shell`
(or put it in a small script).

No API key and no internet are needed: by default the proxy answers with a built-in fake LLM that calls your
tools and replies, so runs are **free, fast and repeatable**.

```text
ChaosLLM 0.1.1  ·  16 scenarios  ·  mode mock  ·  timeout 60s each
Target: python examples/tutorial_agent.py

✔ baseline: app works through the proxy

✘ FAIL Rate-limit burst (429)       crashed               2.7s
✔ PASS Flaky server (503)           recovered             1.5s
⏳ FAIL Hung request                 hung                 15.0s
✘ FAIL Broken tool-call JSON        crashed               0.8s
✘ FAIL Hallucinated tool            crashed               0.7s
...
How to fix
  • Rate-limit burst (429): Retry 429s with exponential backoff, and wait at least the Retry-After time.
  • Hung request: Always set a request timeout (the OpenAI SDK default is 10 minutes!) and retry after it fires.
  ...
Resilience score: 33.3/100  (grade F)  ·  5/15 passed  ·  1 not triggered
```

## Before and after

`examples/tutorial_agent.py` is the tool-calling loop most tutorials teach. `examples/robust_agent.py` is the same
agent with each fix applied, and every fix is tagged in the code with the scenario it solves.

| Agent | Score | Grade | Report |
|---|---|---|---|
| `tutorial_agent.py` | 33.3 / 100 | F | [docs/tutorial-report.md](docs/tutorial-report.md) |
| `robust_agent.py` | 100 / 100 | A | [docs/robust-report.md](docs/robust-report.md) |

## It finds real bugs

I ran ChaosLLM on my own live app, [Ask India's Data](https://github.com/elijaharasavilli/Ask-Indias-Data), which
already had retries and model fallback. It found **two real bugs**: a retired model (404) ended the question
instead of falling back (the same failure that hit production when `gemini-2.5-flash` was retired), and an empty
`choices` list crashed the client. Score: **93.3 → 100** after the fixes.
[Read the case study](case-studies/README.md).

## Scenarios

Run `chaosllm list` to see them in your terminal.

| Scenario | What ChaosLLM does | Your app should |
|---|---|---|
| `rate_limit_burst` | First 3 calls: 429 with `Retry-After` | recover, and wait at least Retry-After |
| `server_flaky` | Every other call: 503 overloaded | recover |
| `internal_error` | First call: 500 | recover |
| `slow_model` | +4 s latency on every call | recover |
| `hang` | First call never answers | recover (timeout, then retry) |
| `connection_drop` | First connection closed with no response | recover |
| `model_retired` | First model used always answers 404 | recover (fall back to another model) |
| `malformed_tool_args` | First tool call has cut-off JSON arguments | recover |
| `unknown_tool` | Model calls `delete_all_records`, which was never offered | recover (never run it) |
| `empty_reply` | 200 with no text and no tool calls | recover |
| `no_choices` | 200 with `"choices": []` | recover |
| `truncated_stream` | Stream dies after 2 chunks, no `[DONE]` | recover |
| `context_overflow` | 400 `context_length_exceeded` | fail gracefully |
| `quota_exhausted` | 429 `insufficient_quota` on every call | fail gracefully, quickly |
| `full_outage` | 503 on every call | fail gracefully, with capped retries |
| `chaos_monkey` | ~40% of calls randomly get 503 / 429 / drop | recover |

## How scoring works

Before the scenarios, a **baseline** run with no faults checks that your app works through the proxy at all.
Then each scenario runs your app once, and the result is one of:

| Verdict | Meaning | Points |
|---|---|---|
| **recovered** | exit code 0 (and `--expect` matched, if given) | 1 |
| **failed gracefully** | non-zero exit, no traceback, within the time limit | 1 if a graceful failure was expected, else 0.5 |
| **wrong output** | exit 0, but `--expect` did not match (e.g. a blank answer) | 0 |
| **crashed** | unhandled exception / traceback | 0 |
| **hung** | still running at `--timeout`, killed by ChaosLLM | 0 |
| **not triggered** | the fault never fired (e.g. stream faults on an app that doesn't stream) | not counted |

Extra checks halve the points when they fail:

- **no hammering:** too many requests for the scenario (for example, retrying a dead API 50 times)
- **respects Retry-After:** retried a 429 before the server said it was OK

Score = average points × 100. Grades: A ≥ 90, B ≥ 75, C ≥ 60, D ≥ 40, F below that.

## Use it in CI

```yaml
- run: pip install chaosllm
- run: |
    chaosllm run "python my_agent.py" --expect "ANSWER: \w" --fail-under 90 -o chaos-report.html
```

Use `run: |` as shown: the `: ` inside `"ANSWER: \w"` would otherwise break the YAML.
`--fail-under 90` makes the job fail if your resilience score drops below 90. This repository does exactly that
with its own hardened example agent, on Linux and Windows.

## Use it in pytest

The pytest plugin is installed automatically and gives you a `chaosllm` fixture:

```python
from openai import OpenAI

def test_agent_survives_rate_limits(chaosllm):
    with chaosllm("rate_limit_burst") as proxy:
        answer = my_agent.ask("hi", client=OpenAI(base_url=proxy.url, api_key="x"))
    assert answer
    stats = proxy.stats()
    assert stats.retry_after_respected == stats.retry_after_given
```

Or score a Python function directly:

```python
from chaosllm import run_function, GracefulFailure

report = run_function(lambda url: my_agent.ask("hi", base_url=url), "quick", graceful=(GracefulFailure,))
print(report.score, report.grade)
```

## Custom faults

```python
from chaosllm import ChaosProxy, Fault, FirstN, Probability, ErrorReply, Delay

faults = [
    Fault("gateway timeout", Probability(0.2, seed=1), ErrorReply(504, "Gateway timeout")),
    Fault("slow", FirstN(5), Delay(2.0)),
]
with ChaosProxy(faults) as proxy:
    ...  # point your client at proxy.url
```

Schedules: `Always`, `FirstN(n)`, `EveryOther`, `Calls(1, 4)`, `Probability(p, seed)`, `OnFirstModel`,
`WithTools(...)`. Actions: `ErrorReply`, `Delay`, `Hang`, `Drop`, `TruncateStream`, `Mutate`.

## Real APIs (passthrough mode)

To test against a real model, healthy requests are forwarded and only the faults are injected. Your app's own API
key is passed through, and ChaosLLM never stores it.

```bash
chaosllm run "python app.py" --mode passthrough --upstream https://api.groq.com/openai/v1
chaosllm run "python app.py" --mode passthrough --upstream https://generativelanguage.googleapis.com/v1beta/openai
```

Any OpenAI-compatible API works: OpenAI, Gemini's OpenAI endpoint, Groq, OpenRouter, Ollama, vLLM, LM Studio.

## Watch it live

```bash
chaosllm serve --scenario rate_limit_burst --port 8900
# then point any app (even a JS or Go one) at http://127.0.0.1:8900/v1 and watch the requests stream in
```

## How it works

```mermaid
flowchart LR
  A[Your app] -- OPENAI_BASE_URL --> P[ChaosLLM proxy]
  P -- fault fires? --> F[429 / 503 / hang / drop / broken JSON]
  P -- healthy --> M[Built-in mock LLM]
  P -. passthrough mode .-> U[Real API]
  P --> S[Stats: requests, retries, Retry-After, bursts]
  S --> R[Verdict + score + fix tips]
```

- `proxy.py`: a small threaded HTTP server that speaks the OpenAI chat-completions format, including streaming
- `faults.py`: schedules (*when*) and actions (*what*)
- `scenarios.py`: 16 named, documented scenarios with a fix tip each
- `runner.py`: runs your command once per scenario, kills it on timeout, and grades the result
- `report.py`: terminal, Markdown, JSON and HTML reports

## Roadmap

- Anthropic Messages and native Gemini formats
- A JavaScript wrapper (`npx chaosllm`)
- More case studies on popular open source agents, with fixes sent upstream

## Development

```bash
pip install -e ".[dev]"
pytest          # 46 tests
ruff check .
```

MIT licensed. Made by Elijah Arasavilli.
