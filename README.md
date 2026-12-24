<div align="center">

# ChaosLLM

<a href="https://elijaharasavilli.github.io/chaosllm/"><img src="docs/site/og.png" alt="A sheet of agent code hits a wall marked 429 and shatters. Your AI app works. Until the API doesn't." width="100%" /></a>

### [See the crash tests live](https://elijaharasavilli.github.io/chaosllm/)

**Chaos testing for LLM apps and AI agents, and the fixes that go with it.**
Find out how your app behaves when the AI API rate-limits you, goes down, hangs, or returns broken tool calls,
and when its tools and document search fail, *before* your users find out. Then find the exact line, fix it, and prove the fix.

[![CI](https://github.com/elijaharasavilli/chaosllm/actions/workflows/ci.yml/badge.svg)](https://github.com/elijaharasavilli/chaosllm/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.10%2B-0F1C26?logo=python&logoColor=E4EAE8)
![Scenarios](https://img.shields.io/badge/scenarios-36-0B7A63?labelColor=0F1C26)
![License](https://img.shields.io/badge/license-MIT-0B7A63?labelColor=0F1C26)
[![PyPI](https://img.shields.io/pypi/v/chaosllm?color=0B7A63&labelColor=0F1C26)](https://pypi.org/project/chaosllm/)

<img src="docs/report-before.png" alt="ChaosLLM report: a typical tutorial agent fails most scenarios" width="49%" />
<img src="docs/report-after.png" alt="ChaosLLM report: the hardened agent scores A" width="49%" />

</div>

### 🎬 Demo (71s, with voiceover)

https://github.com/user-attachments/assets/5721310c-e6a3-4df9-90f1-e7bb9f70e986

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
- **8 MCP tool scenarios**: slow, failing, hung, huge, garbled, renamed tools and a crashing MCP server, scored
  in the same run (`chaosllm mcp -- your-server`, and new in 0.5 servers on the web: `--mcp NAME=URL`)
- **New in 0.4, 8 web tool scenarios and 4 for document search (RAG)**: a weather API that hangs, a vector database
  that finds nothing, a sign-in page instead of data ([how](#web-tools-and-document-search-rag))
- **New in 0.4, record and replay**: save one real run, then crash-test your own conversations offline, with no key
  and no cost ([how](#record-and-replay))
- **New in 0.4, a rules file**: `chaosllm.yaml` says what must never break, and `chaosllm check` blocks the pull
  request that breaks it ([how](#the-rules-file))
- **A resilience score and a grade** for your app, with a fix tip for every failed scenario
- **Extra checks**: does your app hammer the API, and does it respect Retry-After?
- **Works with OpenAI, Claude and Gemini**: OpenAI chat completions, the OpenAI Responses API, Azure OpenAI,
  Claude's native Messages API and Gemini's native generateContent, each in its real wire format
- **No code changes**: ChaosLLM points each official SDK at itself through the SDK's own base URL variable
- **Free and offline by default**: a built-in fake LLM answers, so runs need no key and no internet
- **Passthrough mode** for real APIs: OpenAI, Gemini, Groq, OpenRouter, Ollama, vLLM
- **Reports** in the terminal, HTML, Markdown and JSON
- **pytest plugin** and a **CI gate** (`--fail-under`), plus a **GitHub Action** and `chaosllm init` to set it up
- **Wasted calls** in every report: how many calls got no usable answer, and how many extra calls your retries cost
- **Score badge** for your README (`--badge`) and a **live dashboard** at `/_chaos` while the proxy runs
- **`npx chaosllm`** for JavaScript and TypeScript projects (no Python knowledge needed), with a Node.js example
  agent that scores 100; crashes are spotted in Python, Node.js and Go apps
- **Pull request comments**: the Action posts the score on each PR and shows if it went up or down
- **Case studies**: my own app (93.3 → 100), plus smolagents, shell_gpt and llm ([read them](case-studies/))
- **Fix what breaks**: `chaosllm scan` points at the exact lines that make an AI app fragile,
  `chaosllm fix` writes a ready-to-paste prompt for your coding agent (or, with `--apply`, lets a model write the
  patch and keeps it only if it is proven), `chaosllm verify` proves a fix before you merge it, and
  `chaosllm cost` shows what each failure costs a month
- **`chaosllm agent`**: an MCP server, so Claude Code, Cursor or Codex can scan, chaos-test, fix and verify in a
  loop on their own
- **ResilienceBench**: 15 small projects with one planted bug each and a hidden check, to measure how well a
  model fixes resilience bugs (`chaosllm bench`)

## Quick start

```bash
pip install chaosllm          # or: pip install -e .  from a clone
chaosllm run "python my_agent.py" --expect "ANSWER: \w" -o report.html
```

ChaosLLM sets each official SDK's base URL variable to its proxy for every run, so most apps need no changes
(see [OpenAI, Claude, Gemini and Azure](#openai-claude-gemini-and-azure)). If your app uses its own variable name:

```bash
chaosllm run "python app.py" --env MY_APP_BASE_URL={url}
```

The command runs directly, without a shell. If it needs pipes, `&&` or redirects, add `--shell`
(or put it in a small script).

No API key and no internet are needed: by default the proxy answers with a built-in fake LLM that calls your
tools and replies, so runs are **free, fast and repeatable**.

```text
ChaosLLM 0.5.0  ·  16 scenarios (+ the ones for the tools your app uses)  ·  mode mock  ·  timeout 60s each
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
| `rag_tutorial_agent.py` | 31.5 / 100 | F | searches documents and calls a weather API |
| `rag_agent.py` | 100 / 100 | A | the same agent, hardened |

## It finds real bugs

I ran ChaosLLM on my own live app, [Ask India's Data](https://github.com/elijaharasavilli/Ask-Indias-Data), which
already had retries and model fallback. It found **two real bugs**: a retired model (404) ended the question
instead of falling back (the same failure that hit production when `gemini-2.5-flash` was retired), and an empty
`choices` list crashed the client. Score: **93.3 → 100** after the fixes.
[Read the case study](case-studies/README.md).

I also ran the same small app on **7 agent frameworks** with their default settings. When one AI request hung, six of
the seven were still waiting after 60 seconds, and four turned an empty reply into a blank answer without any error.
[Read the study](case-studies/frameworks.md), or see the
**[results page](https://elijaharasavilli.github.io/chaosllm/leaderboard.html)**, where GitHub tests the newest versions again every Monday.

## Fix what breaks

A score tells you *that* the app breaks. These commands tell you *where*, write the fix, and prove it.

```bash
chaosllm scan .                                   # the exact lines, no code is run
chaosllm run "python agent.py" -o report.json     # what really breaks
chaosllm fix . -r report.json --app "python agent.py" --test "pytest -q" --html FIXES.html
chaosllm verify --before report.json --app "python agent.py" --test "pytest -q" --evidence PR-EVIDENCE.md
chaosllm cost report.json --tasks-per-day 5000 --cost-per-call 0.004
```

**`scan`** reads your Python code (it never imports or runs it) and finds the patterns behind real outages:

| Rule | What it catches | Scenarios that expose it |
|---|---|---|
| `timeout` | an OpenAI, Anthropic, Groq, Gemini or LiteLLM client with no timeout (the SDK default is 10 minutes) | hang, slow_model |
| `requests_timeout` | `requests` calls with no timeout in AI code: the AI API or a tool's web call | hang, mcp_hang |
| `empty_choices` | `choices[0]` / `candidates[0]` read without checking the list | no_choices, empty_reply |
| `tool_json` | `json.loads(...arguments)` with no try/except | malformed_tool_args |
| `unknown_tool` | `TOOLS[call.function.name]` with no check for made-up tool names | unknown_tool |
| `bounded_retry` | tenacity `@retry` with no `stop=`, backoff with no limit | full_outage, server_flaky |
| `selective_retry` | retrying every exception, including 400s that can never succeed | context_overflow, model_retired |
| `quota_no_retry` | retrying `RateLimitError` without telling an empty account apart | quota_exhausted |
| `own_retry` | `max_retries=0` and no retry anywhere | rate_limit_burst, server_flaky |

Silence a line with `# chaosllm: ignore` (or `# chaosllm: ignore[timeout]`). `--fail-on-findings` makes it a CI
check. Tests, examples and virtual environments are skipped unless you ask for them.

<img src="docs/fixes-page.png" alt="FIXES.html: each problem with its file, line, code and a Copy prompt button" width="70%" />

**`fix`** links findings to a chaos report: a finding is *confirmed* when a failing scenario points at its file.
It writes `FIX-PROMPTS.md` (and `FIXES.html` with a Copy button per item): one prompt per problem for Claude Code,
Cursor, Copilot or Codex, with the file and line, the known fix, the rules (smallest change, no new dependencies,
a regression test that doesn't call a real API) and the checks the agent must pass before it is done. It needs no
API key.

**`fix --apply`** lets a model write the patch. It uses your `GEMINI_API_KEY` or `GROQ_API_KEY` (free tiers work),
or any OpenAI-compatible API with `--base-url` and `--model`. Each attempt runs in a throwaway git worktree and is
kept only if the new test fails on the old code, passes on the new code, and the whole test suite passes (and, for
confirmed findings, the chaos scenarios improve with no regressions). Bad attempts go back to the model with the
reason, three tries at most. Verified fixes land in `.chaosllm/fixes/` as a `.patch` and a `.PR.md`. Nothing is
pushed and your files are never touched.

**`verify`** runs your tests and the same scenarios again. It passes only if the tests pass, a failing scenario now
passes and nothing that passed before fails now, and it writes the before and after table for the pull request.

**`cost`** turns a report into money and time: extra calls per incident, how long users wait (a hang counts the
SDK's real 10 minutes, not the test timeout), tasks lost, with every assumption printed.

### Let your coding agent do the loop

```bash
claude mcp add chaosllm -- chaosllm agent
```

`chaosllm agent` is an MCP server with five tools: `scan`, `chaos_run`, `fix_prompts`, `verify` and
`list_scenarios`. Ask your agent to "make this app survive API failures" and it can run the whole loop itself,
stopping only when `verify` says verified.

### ResilienceBench

```bash
chaosllm bench --provider gemini -o bench.md
```

15 small projects, each with one planted bug from the table above and a **hidden check** the fixer never sees.
For each case it reports whether `scan` found the bug, whether the fixer's own checks passed, and whether the patch
is really correct. Run it with different models to compare them on the same bugs.

Free models are often busy. A case where the model never answered (network, overload, a used up daily quota) is
**skipped, not failed**: it is tried again after a minute and left out of the score. A `.json` is saved next to the
`.md`, and `--resume` later runs only the skipped cases and keeps the rest:

```bash
chaosllm bench --provider gemini --resume bench.json -o bench.md
```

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

The others are below: [MCP tools](#mcp-tools), and
[web tools and document search](#web-tools-and-document-search-rag).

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

## The rules file

A score alone hides things: an app can score 90 and still hang. `chaosllm.yaml` says what matters for *your* app, in
one file next to your code:

```yaml
version: 1
app: python my_agent.py
expect: 'ANSWER: \w'
timeout: 60
scenarios: all
tools:
  WEATHER_URL: https://api.example.com
search:
  QDRANT_URL: http://localhost:6333
# replay: agent.recording.json      # answer from a recording: no key, no internet

rules:
  min_score: 90
  must_pass: [rate_limit_burst, hang, web_hang]
  never: [crashed, hung]            # also: wrong_output, failed_gracefully
  max_seconds: 45                   # no single run may take longer
  max_wasted_calls: 40
  allow:                            # a failure you accept for now
    - scenario: model_retired
      reason: only one model until the new account is ready
      until: 2027-03-01
```

```bash
chaosllm init --command "python my_agent.py"    # writes a first chaosllm.yaml and the GitHub workflow
chaosllm check                                  # run the app and check every rule
chaosllm check --from-report report.json        # check an existing report, without running the app
```

```text
Rules in chaosllm.yaml
  ✔ score is at least 90  (score 93.3)
  ✘ never hung  (Web tool: hung)
✘ 1 rule(s) broken.
```

Exit code 0 means every rule is kept, 1 means a rule is broken, 2 means the run could not start. An exception under
`allow` needs a reason and a last day; after that day it counts again, so "temporary" can't become forever. It covers
`must_pass` and `never`; the score is not changed. A misspelt setting is an error with a suggestion, never ignored.
This repository checks [its own rules file](chaosllm.yaml) in CI.

## Use it in CI

```yaml
- run: pip install chaosllm
- run: |
    chaosllm run "python my_agent.py" --expect "ANSWER: \w" --fail-under 90 -o chaos-report.html
```

Use `run: |` as shown: the `: ` inside `"ANSWER: \w"` would otherwise break the YAML.
`--fail-under 90` makes the job fail if your resilience score drops below 90. This repository does exactly that
with its own hardened example agents, on Linux and Windows, Python 3.10 to 3.14.

### The GitHub Action (easiest)

```yaml
- uses: actions/checkout@v4
- uses: actions/setup-python@v5
  with:
    python-version: "3.12"
- run: pip install -r requirements.txt   # your own app's dependencies
- uses: elijaharasavilli/chaosllm@v0
  with:
    command: "python my_agent.py"
    fail-under: "80"
    expect: 'ANSWER: \w'
```

Or keep everything in [`chaosllm.yaml`](#the-rules-file) and leave out `command`: the Action then checks your rules, and
the pull request comment shows which one broke.

```yaml
- uses: elijaharasavilli/chaosllm@v0      # reads chaosllm.yaml
```

It installs ChaosLLM, runs all scenarios, writes the report into the job summary, uploads the HTML report and
badge as a download, and fails the job if the score is under `fail-under`. Other inputs: `config`, `replay`, `tools`, `search`, `mcp`, `scenarios`, `timeout`,
`python-version`, `chaosllm-version`, `working-directory`, `shell`, `artifact-name` (set a different one per
matrix job). Outputs: `score` and `grade`.

Don't want to write the YAML by hand? Run `chaosllm init --command "python my_agent.py"` in your project and it
creates `chaosllm.yaml` and `.github/workflows/chaosllm.yml` for you.

### Score badge

```bash
chaosllm run "python my_agent.py" --badge chaos-badge.svg      # a small SVG: chaos score | 93.3/100 (A)
chaosllm run "python my_agent.py" --badge badge.json           # shields.io endpoint format
```

### Wasted calls

Every report ends with a line like `Calls: 61 total, 23 wasted (no usable answer), 18 more than a healthy run needs`.
Wasted calls are calls that got an error, a dropped connection, a hang, a cut stream or a broken answer. An app that retries
forever against a dead API shows a big number here, so it is a quick way to spot retry storms.

### From JavaScript or TypeScript

```bash
npx chaosllm run "node my-agent.js" --fail-under 80
```

The npm package is a small launcher. It finds Python (or `uvx` / `pipx`) and runs the real tool, so your app can
be written in any language. [`examples/node`](examples/node) has a hardened Node.js agent that scores **100** with
the official `openai` package, and a tutorial style one that scores **33.3 (F)** on the quick set. A Node.js stack
trace or a Go panic counts as a crash, the same as a Python traceback.

### Pull request comments

On pull requests the Action posts the score as one comment and updates it on every push:

> ### ChaosLLM resilience score: **93.3/100 (A)** ✅  ·  up 13.3 from 80 ⬆️

Failed scenarios are listed with their fix. Give the workflow `permissions: pull-requests: write`
(`chaosllm init` adds it). Without that permission, or on a pull request from a fork, it only prints a warning.
Turn it off with `pr-comment: "false"`.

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

For Claude and Gemini clients use `proxy.root_url`, because their SDKs add their own `/v1...` paths:

```python
anthropic.Anthropic(base_url=proxy.root_url, api_key="x")
genai.Client(api_key="x", http_options=types.HttpOptions(base_url=proxy.root_url))
```

The same for a web tool, with `ToolChaos`:

```python
from chaosllm import SCENARIOS, Tool, ToolChaos

def test_weather_tool_survives_a_hang():
    with ToolChaos([Tool.parse("WEATHER=https://api.example.com")], SCENARIOS["web_hang"].faults()) as chaos:
        assert get_weather("Kochi", base_url=chaos.url("WEATHER"))
        assert chaos.stats()["tool_calls"] == 2    # one timeout, one retry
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

## OpenAI, Claude, Gemini and Azure

ChaosLLM works out which API your app speaks from the URL each request uses, and answers in that API's own
format: its JSON, its streaming events and its error bodies. Your app's own SDK sees exactly what the real API
would send.

| API | SDK | ChaosLLM sets | Example agent |
|---|---|---|---|
| OpenAI chat completions | `openai` | `OPENAI_BASE_URL` | [`robust_agent.py`](examples/robust_agent.py) |
| OpenAI Responses | `openai` (`client.responses`) | `OPENAI_BASE_URL` | [`responses_agent.py`](examples/responses_agent.py) |
| Azure OpenAI | `openai.AzureOpenAI` | `AZURE_OPENAI_ENDPOINT` | |
| Claude (Messages API) | `anthropic` | `ANTHROPIC_BASE_URL` | [`claude_agent.py`](examples/claude_agent.py) |
| Gemini (generateContent) | `google-genai` | `GOOGLE_GEMINI_BASE_URL` | [`gemini_agent.py`](examples/gemini_agent.py) |

Anything else that speaks the OpenAI format (Groq, OpenRouter, Ollama, vLLM, LM Studio, Gemini's OpenAI
endpoint) works through `OPENAI_BASE_URL`. In mock mode ChaosLLM also fills in fake API keys, so no real key is
needed.

The same 16 scenarios run on every API. Errors use each API's real wording and status codes:

| Scenario | OpenAI and Azure | Claude | Gemini |
|---|---|---|---|
| Rate limit | 429 `rate_limit_exceeded` + `Retry-After` | 429 `rate_limit_error` + `retry-after` | 429 `RESOURCE_EXHAUSTED`, per minute quota, `RetryInfo` |
| Overloaded | 503 | **529** `overloaded_error` | 503 `UNAVAILABLE` |
| Model retired | 404 `model_not_found` | 404 `not_found_error` | 404 `NOT_FOUND` |
| Context too long | 400 `context_length_exceeded` | 400 `prompt is too long` | 400 `INVALID_ARGUMENT` |
| Quota used up | 429 `insufficient_quota` | 400 `credit balance is too low` | 429 `RESOURCE_EXHAUSTED`, per day quota, no `RetryInfo` |
| Empty choices | `"choices": []` | `stop_reason: "refusal"`, no content | no candidates, `blockReason: SAFETY` |
| Broken tool JSON | cut-off `arguments` | cut-off `input_json_delta` when streaming, empty `input` otherwise | `args` with the required fields missing |

Where an API can't express a failure exactly (Gemini's tool arguments are always a JSON object), ChaosLLM sends
the closest thing that API really sends, and the scenario still checks the same habit: validate tool arguments
before you use them.

What the example agents found: the tutorial Claude loop scores **33.3 (F)** and the tutorial Gemini loop
scores **20 (F)**, partly because Google's SDK does not retry anything by default. The hardened versions score
**100 (A)** on all 16 scenarios, and CI checks that on every push.

## MCP tools

AI agents also break when their tools break. ChaosLLM can sit in front of any **stdio MCP server** and fail its
tool calls on purpose. Change the command your agent uses to start the server:

```text
python my_server.py      ->   chaosllm mcp -- python my_server.py
npx some-mcp-server      ->   chaosllm mcp -- npx some-mcp-server
```

That's the only change. Outside a test it passes every message through untouched. Then run your agent as usual:

```bash
chaosllm run "python my_agent.py" --expect "ANSWER: \w"
```

When the baseline run shows MCP tool calls, ChaosLLM adds these 8 scenarios to the same run and the same score
(`-s mcp` runs only them, `-s everything` runs all 36):

| Scenario | What ChaosLLM does | Your app should |
|---|---|---|
| `mcp_slow_tool` | Every tool call answers 4 s late | recover |
| `mcp_tool_error` | First 2 tool calls return `isError: true` | recover (check isError, retry or tell the model) |
| `mcp_rpc_error` | First tool call fails with JSON-RPC error -32603 | recover |
| `mcp_hang` | First tool call is never answered | recover (timeout, then retry) |
| `mcp_huge_result` | First tool call returns about 1 MB of text | recover, and cut it before it reaches the model |
| `mcp_garbled_result` | First 2 tool calls return cut-off JSON | recover |
| `mcp_tools_changed` | Tools get renamed and `tools/list_changed` is sent | recover (re-list, retry with the new name) |
| `mcp_server_crash` | The server dies on the first tool call | fail gracefully (or restart it) |

Reports add a line like `MCP tool calls: 14 total, 8 wasted`. The example
[`mcp_agent.py`](examples/mcp_agent.py) scores **100**; the tutorial style
[`mcp_tutorial_agent.py`](examples/mcp_tutorial_agent.py) scores **12.5 (F)**: it crashes on 6 of the 8 and hangs
on one.

Good to know: the official MCP Python SDK starts servers with only a few environment variables (HOME, PATH...).
So during a run ChaosLLM also writes a small session file to `~/.chaosllm/` that the MCP proxy reads, and it works
no matter how your agent starts the server. Run one `chaosllm run` at a time on a machine when you test MCP.

### MCP servers behind a web address

For a server that speaks **Streamable HTTP**, your agent needs no change. Name the environment variable it reads the
address from, and the real address:

```bash
chaosllm run "python my_agent.py" --expect "ANSWER: \w" --mcp WEATHER_MCP_URL=http://localhost:8000/mcp
```

The same 8 scenarios run. "The server crashes" means here: the first tool call gets no answer, and the old session is gone
afterwards (404), like after a restart. In `chaosllm.yaml` write it under `mcp:`. To try one failure by hand:
`chaosllm mcp --url http://localhost:8000/mcp --scenario mcp_hang --port 8099`.
The old HTTP+SSE transport (two addresses) is not supported.

## Web tools and document search (RAG)

Most agents also call ordinary web services: a weather API, your own backend, a vector database. Tell ChaosLLM which
**environment variable** holds the address, and what the real address is:

```bash
chaosllm run "python my_agent.py" --tool WEATHER_URL=https://api.example.com --search QDRANT_URL=http://localhost:6333
```

ChaosLLM sets that variable to itself, passes every call on to the real address, and breaks some of them. If the
variable is already set on your computer, `--tool WEATHER_URL` is enough. `--tool` is for any web service, `--search`
for one that finds documents. The scenarios are added on their own when the baseline run shows the app using them
(`-s web,rag` runs only them):

| Scenario | What ChaosLLM does | Your app should |
|---|---|---|
| `web_slow_tool` | Every call answers 4 s late | recover |
| `web_tool_error` | First 2 calls: 503 | recover |
| `web_rate_limit` | First 2 calls: 429 with `Retry-After` | recover, and wait at least Retry-After |
| `web_hang` | First call is never answered | recover (timeout, then retry) |
| `web_drop` | First connection closed with no reply | recover |
| `web_html_page` | First 2 calls: 200, but a sign-in page instead of data | recover |
| `web_huge_result` | First call returns about 1 MB | recover, and cut it before it reaches the model |
| `web_tool_down` | Every call: 503 | fail gracefully (or answer without the tool) |
| `rag_no_results` | Every search finds nothing | fail gracefully (or say so) |
| `rag_blank_document` | The best hit has no text (`null`) | recover |
| `rag_index_missing` | Every search: 404 index not found | fail gracefully (or answer without documents) |
| `rag_embeddings_error` | First 2 embeddings calls: 503 | recover |

"No results" and "no text" work on the reply formats of Qdrant, Chroma, Elasticsearch and other JSON search APIs. Calls
that create or fill an index are never broken. The fake AI also answers **embeddings** requests (OpenAI, Azure and
Gemini), with vectors made from the words of the text, so a search still finds the right document.

[`rag_agent.py`](examples/rag_agent.py) scores **100** on all of them, and
[`rag_tutorial_agent.py`](examples/rag_tutorial_agent.py) **31.5 (F)** overall.

Good to know: the app has to read the address from an environment variable. gRPC, WebSockets and streamed tool replies
are not supported.

## Record and replay

The fake AI is free, but it doesn't know your app. Record one real run instead, and every chaos run uses your own
conversation:

```bash
chaosllm record "python my_agent.py" --upstream https://api.openai.com/v1 --tool WEATHER_URL=https://api.example.com
chaosllm run "python my_agent.py" --replay agent.recording.json      # no key, no internet, no cost
```

`record` runs your app once with no chaos and saves the AI answers, the embeddings and the web tool replies in one JSON
file. Commit it, and CI can test a real conversation without any secret. Streaming works, for all the
[APIs](#openai-claude-gemini-and-azure) above.

Under chaos an app doesn't send exactly the same requests again: it retries, or tells the model that a tool call was
broken. A request that is not in the recording gets the **closest** recorded answer, the last step whose conversation
is already part of the new one. The report shows how well it fitted:

```text
Replay: 120 answers as recorded, 14 closest match, 0 not in the recording
```

**Your keys are not saved**: headers are left out, and values that look like keys are replaced, also in web addresses
(`?appid=...`). Your prompts and answers *are* in the file, so read it before you commit it. MCP tools are not
recorded; they run for real. Record again when you change your prompts a lot.

## Real APIs (passthrough mode)

To test against a real model, healthy requests are forwarded and only the faults are injected. Your app's own API
key is passed through, and ChaosLLM never stores it.

```bash
chaosllm run "python app.py" --mode passthrough --upstream https://api.groq.com/openai/v1
chaosllm run "python app.py" --mode passthrough --upstream https://generativelanguage.googleapis.com/v1beta/openai
```

Any OpenAI-compatible API works: OpenAI, Gemini's OpenAI endpoint, Groq, OpenRouter, Ollama, vLLM, LM Studio.
For the native APIs, give the API's root as the upstream:

```bash
chaosllm run "python claude_app.py" --mode passthrough --upstream https://api.anthropic.com
chaosllm run "python gemini_app.py" --mode passthrough --upstream https://generativelanguage.googleapis.com
chaosllm run "python azure_app.py" --mode passthrough --upstream https://YOUR-RESOURCE.openai.azure.com
```

Passthrough tests one API per run, because there is one upstream.

## Watch it live

```bash
chaosllm serve --scenario rate_limit_burst --port 8900 --open
# then point any app (even a JS or Go one) at http://127.0.0.1:8900/v1 and watch the requests stream in
```

`--open` opens the **live dashboard** (`http://127.0.0.1:8900/_chaos`) in your browser. It shows requests, faults,
wasted calls and a strip of the last 80 calls (green fine, red failed, blue still waiting). It works offline and
only reads; it never changes your app.

## How it works

```mermaid
flowchart LR
  A[Your app] -- OPENAI_BASE_URL --> P[ChaosLLM proxy]
  P -- fault fires? --> F[429 / 503 / hang / drop / broken JSON]
  P -- healthy --> M[Built-in mock LLM]
  P -. passthrough mode .-> U[Real API]
  P -. replay .-> C[Recording of a real run]
  A -- WEATHER_URL, QDRANT_URL --> T[Web tool proxy]
  T -- healthy --> W[Real tools and search]
  T -- fault fires? --> F
  P --> S[Stats: requests, retries, Retry-After, bursts]
  S --> R[Verdict + score + fix tips]
```

- `proxy.py`: a small threaded HTTP server that answers like a real LLM API, including streaming
- `formats.py`: OpenAI chat, OpenAI Responses, Azure OpenAI, Claude and Gemini. Each request is turned into one
  internal shape so every scenario works on every API, then the answer is turned back into the API's own format
- `faults.py`: schedules (*when*) and actions (*what*)
- `scenarios.py`: 36 named, documented scenarios with a fix tip each
- `mcp_http.py`: the same MCP failures for servers behind a web address
- `net.py`: the one connection pool for everything that is passed on
- `tool_proxy.py` and `tool_faults.py`: the proxy in front of web tools and document search, and what it breaks
- `recording.py`, `sse.py` and `embeddings.py`: record and replay, streams, and fake embeddings
- `contract.py`: `chaosllm.yaml` and `chaosllm check`; `wiring.py` and `process.py`: one run's proxies and process
- `runner.py`: runs your command once per scenario, kills it on timeout, and grades the result
- `report.py`: terminal, Markdown, JSON and HTML reports
- `badge.py`, `initcmd.py`, `dashboard.py`: the score badge, `chaosllm init` and the live dashboard page
- `action.yml` and `npm/`: the GitHub Action and the `npx` launcher
- `mcp_proxy.py`: the MCP stdio proxy (`chaosllm mcp`); `prcomment.py`: the pull request comment
- `fix/`: `finders.py` (the static scan), `recipes.py` (the known fix for each rule), `prompts.py` (fix prompts),
  `patcher.py` and `llm.py` (verified automatic fixes), `verify.py`, `cost.py`, `html.py` (FIXES.html),
  `agent_server.py` (`chaosllm agent`) and `bench.py` (ResilienceBench)

## Roadmap

- MCP servers over HTTP (streamable HTTP), next to stdio
- More case studies on popular open source agents, with verified fixes sent upstream

## The website

[elijaharasavilli.github.io/chaosllm](https://elijaharasavilli.github.io/chaosllm/) is plain HTML, CSS and JavaScript in
[`docs/`](docs/), with no build step and no libraries. GitHub Pages serves it. To work on it:

```bash
python -m http.server 8000 --directory docs     # open http://localhost:8000
node --test tests/site.test.mjs                 # the crash maths
```

The code, line numbers and test names on the page are checked against this repository by `tests/test_site.py`.

## Development

```bash
pip install -e ".[dev]"
pytest          # 274 tests
ruff check .
```

MIT licensed. Made by Elijah Arasavilli.
