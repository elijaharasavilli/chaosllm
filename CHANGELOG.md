# Changelog

## 0.5.0 (Dec 2026): MCP servers on the web, a public results page

- **MCP servers behind a web address.** `--mcp NAME=http://localhost:8000/mcp` (on `run`, `check`, `verify` and the Action)
  puts ChaosLLM in front of a Streamable HTTP server. The same 8 MCP failures, the same score, and no change in your
  agent: it reads the address from that variable. JSON and event stream answers both work. Tested with the official
  MCP Python SDK. By hand: `chaosllm mcp --url http://localhost:8000/mcp`.
- **[Results page](https://elijaharasavilli.github.io/chaosllm/leaderboard.html).** GitHub installs the newest version of
  7 agent frameworks every Monday, crashes each 16 times and updates the page. No number is typed in by hand
  (`case-studies/leaderboard.py`).
- **Faster with a real API.** ChaosLLM made a new connection for every call it passed on. On a Windows laptop that cost
  about 0.75 s each time, and it looked as if the AI were slow. Connections are now kept open and used again.
- A cookie in one answer is never sent with the next request.
- `examples/mcp_agent.py` also works with a server on the web, and starts again once when that server dies.

## 0.4.1 (Dec 2026): a fair ResilienceBench on free models

Found by running the bench on free Gemini and Groq keys: 15 of 30 results were not about the model at all.

- **Skipped, not failed.** A case where the fixer model never answered (connection error, overload, daily quota gone)
  is marked skipped, tried again after 60 s (`--retry-rounds`, `--retry-wait`) and left out of the score. The score
  line says "X/Y correct of the cases the model answered".
- **`--resume bench.json`** runs only the skipped cases of an earlier run and keeps the rest. A `.json` is now saved
  next to every `.md`. Results of two different models are never mixed.
- **Gemini's per minute limit is no longer "no credits".** Gemini's free tier writes "check your plan and billing
  details" in every 429. Only a per day limit stops the run now; a per minute limit waits Gemini's own `retryDelay`
  and tries again. When the quota really is gone, the remaining cases are skipped at once instead of burning calls.
- **The `selective_retry` case was unfair** (bench v2). It never showed where the SDK's error classes live, so a model
  following the recipe imported them from the real `openai` package and its fix could not work. The project now
  imports its SDK like a real app. Compare only results of the same bench version.
- A planted endless retry no longer hangs a case for 30 minutes: bench tests time out after 120 s.

## 0.4.0 (Dec 2026): your own tools, your own conversations, your own rules

### Web tools and document search
- `--tool NAME=URL` and `--search NAME=URL` (on `run`, `record` and `verify`) put ChaosLLM in front of any web service
  whose address your app reads from an environment variable. 8 web tool scenarios and 4 for RAG, 36 in total. They are
  added to `all` and `quick` when the baseline run shows the app using them; `-s web` and `-s rag` run only them.
- Embeddings: OpenAI, Azure and Gemini requests are answered (before, a RAG app got a 404 in mock mode).

### Record and replay
- `chaosllm record "python agent.py" --upstream URL` saves one real run; `chaosllm run ... --replay FILE` answers from
  it. Works for all API formats, with and without streaming. Keys are never written.

### Rules
- `chaosllm.yaml` and `chaosllm check`: minimum score, scenarios that must pass, results that must never happen, a time
  and a wasted call limit, and exceptions with a reason and a last day. Shown in every report and in the pull request
  comment.
- `chaosllm init` now writes `chaosllm.yaml` too, and the workflow reads it. The Action runs `chaosllm check` when
  `command` is empty, and has new inputs `config`, `replay`, `tools` and `search`.

### Case study
- [7 agent frameworks](case-studies/frameworks.md) with their default settings: six of seven were still waiting 60 s
  after one hung request.

### Also
- `chaosllm verify` reuses the web tools and the recording of the earlier report. `chaosllm agent` can test web tools,
  search and recordings too. `-s web,rag` and other mixes of groups work.
- `chaosllm scan`: fewer false alarms (an own object called `requests`, tool names fixed in the code, a plain variable
  called `arguments`), found by scanning 20 open source projects.
- New examples: `rag_agent.py` (100), `rag_tutorial_agent.py` (31.5) and the small `tool_server.py` they use.
- New dependency: PyYAML, to read the rules file.
- `runner.grade()` takes `layers=` instead of `mcp=`.

### The website

- https://elijaharasavilli.github.io/chaosllm/ : a sheet of real agent code crashes into each API failure. Plain
  HTML, CSS and JavaScript in `docs/`, no build step. `tests/test_site.py` keeps its code, line numbers and
  scenario names equal to the ones in this repository.

### Cleaner code (no behaviour change)

Found with RepoRound's review of this repo (84/100 before, 98 after).

- Every function is now under 60 lines and under ruff's complexity limit of 10: `cmd_run`, `grade`,
  `run_command`, the Claude and Gemini request readers, the proxy's answer, the MCP fault switch, the scanner's
  call checks, the fixer's model call, `fix_finding`, the PR comment and the text report were split into small,
  named steps.
- `run_command` takes its settings as a `RunConfig` (or the same keywords as before, so old code still works).
  A misspelt setting is now an error instead of being ignored.
- The command line's arguments moved to `cli_args.py`; Claude and Gemini request helpers to `native.py`.
- The Claude and Gemini formats share one message builder instead of two copies.
- Windows colours are turned on with a console call instead of `os.system("")`.
- Seeded chaos and backoff jitter are marked as not security related.

## 0.3.0 (Dec 2026): fix what breaks

### Find, fix and prove
- `chaosllm scan`: a static scan (Python `ast`, never runs your code) for 9 patterns behind real outages: AI
  clients with no timeout (OpenAI, Anthropic, Groq, Together, Cerebras, Gemini's `genai.Client`, LiteLLM, and
  clients built from a `**kwargs` dict that never sets one), `requests` calls with no timeout in AI code, unchecked
  `choices[0]` / `candidates[0]`, unguarded tool-call JSON, unchecked tool names, endless tenacity/backoff retries,
  retrying every exception, retrying an exhausted quota, and SDK retries turned off with no retry of your own.
  Exact file, line and function; `--json`, `--fail-on-findings`, `# chaosllm: ignore[rule]`.
- `chaosllm fix`: one ready-to-paste prompt per problem for Claude Code, Cursor, Copilot or Codex, in
  `FIX-PROMPTS.md` and a `FIXES.html` page with Copy buttons. Findings are confirmed by a chaos report when a failing
  scenario points at their file; failures no pattern explains get a "find it first" prompt with the traceback.
- `chaosllm fix --apply`: a model (Gemini or Groq free tiers, or any OpenAI-compatible API) writes the patch and a
  regression test. Each attempt runs in a throwaway git worktree and is kept only if the test fails before the
  change, passes after it, the whole suite passes and, for confirmed findings, the chaos scenarios improve with no
  regressions. Up to 3 attempts with the failure reason fed back. Output: `.patch` + `.PR.md`. Nothing is pushed.
- `chaosllm verify`: runs your tests and the scenarios from an earlier report again; passes only when something got
  fixed and nothing regressed. `--evidence` writes the before and after table for the pull request.
- `chaosllm cost`: extra calls, user wait, lost tasks and dollars per month for each failing scenario, with every
  assumption printed (a hang counts the SDK's real 600 s).
- `chaosllm agent`: an MCP server (stdio, no extra dependencies) with `scan`, `chaos_run`, `fix_prompts`, `verify`
  and `list_scenarios`, so a coding agent can run the whole loop.
- `chaosllm bench`: ResilienceBench, 15 small projects with one planted bug each and a hidden check the fixer never
  sees. Reports found / verified / really correct per case, attempts, time and tokens, to compare models.

### Look
- New design for the HTML report, the FIXES page and the live dashboard: an engineering test report with the grade
  set large, one bar per scenario, plain-language labels, light and dark themes.

### Real-world results
- simonw/llm 0.38: 4 findings (no timeout on its OpenAI clients, an unchecked legacy `choices[0]`).
- smolagents: built-in web tools call `requests.get` with no timeout, and the OpenAI and Azure models are created
  without a default timeout.

166 tests.

## 0.2.0 (Dec 2026)

### Every major LLM API
- Native **Claude** (Anthropic Messages API), native **Gemini** (generateContent and streamGenerateContent),
  the **OpenAI Responses API** and **Azure OpenAI**, next to OpenAI chat completions. ChaosLLM detects the API
  from the request URL and answers in that API's own JSON, streaming events and error bodies.
- All 16 scenarios work on every API, with each API's real status codes and wording (Claude's 529 overloaded,
  Gemini's RESOURCE_EXHAUSTED with RetryInfo or a per day QuotaFailure, a Claude refusal, a Gemini SAFETY block).
- `chaosllm run` sets `ANTHROPIC_BASE_URL`, `GOOGLE_GEMINI_BASE_URL` and `AZURE_OPENAI_ENDPOINT` as well as
  `OPENAI_BASE_URL`, and fake keys for each SDK in mock mode. `{root}` works in `--env` like `{url}`.
- Passthrough mode for the native APIs (`--upstream https://api.anthropic.com` and friends).
- Reports and `chaosllm serve` show which API the app used.
- Hardened example agents for Claude, Gemini and the Responses API (each scores 100 in CI), and tutorial Claude
  and Gemini agents (33.3 F and 20 F).
- Tests run the real `anthropic`, `google-genai` and `openai` SDKs through ChaosLLM.

### MCP tools
- `chaosllm mcp -- <your server command>`: a stdio proxy in front of any MCP server. It passes everything through
  until `chaosllm run` turns on one of **8 MCP scenarios**: slow tool, isError result, JSON-RPC error, hung tool,
  1 MB result, cut-off JSON, tools renamed with `tools/list_changed`, and a server crash.
- They are added to `all` and `quick` runs on their own when the baseline shows MCP tool calls, and scored in the
  same grade. `-s mcp` and `-s everything` select them. Reports show MCP tool calls and wasted tool calls.
- A "cuts huge tool results" check fails an app that sends a 1 MB tool result to the model uncut.
- Works with clients that start servers with almost no environment (the MCP Python SDK does): settings also go
  through a session file in `~/.chaosllm/`.
- Faults are counted per run, not per process, so an agent that restarts a crashed server can recover.
- Example MCP server, a hardened MCP agent (100) and a tutorial one (12.5 F), tested with the real MCP SDK.

### Tooling
- **GitHub Action** (`action.yml`): `uses: elijaharasavilli/chaosllm@v0`. Job summary, report download, `score` and
  `grade` outputs, and `fail-under`.
- `chaosllm init` writes a ready GitHub workflow.
- `--badge file.svg` (or `.json` for shields.io) writes a score badge.
- **Wasted calls** and extra calls in text, Markdown, HTML and JSON reports.
- **Live dashboard** at `/_chaos` while the proxy runs (`chaosllm serve --open`).
- **`npx chaosllm`**: an npm launcher that runs the Python tool.
- `python -m chaosllm` works.
- **Pull request comments** from the Action: one comment per PR with the score and the change since the last
  push. A read-only token only gives a warning.
- Node.js example agents in `examples/node` (100 and 33.3 F), run in CI through `npx`.
- Node.js stack traces and Go panics now count as crashes (before, only Python tracebacks did).
- CI runs Python 3.10, 3.11, 3.12, 3.13 and 3.14 on Linux and Windows.

### Fixes
- Stats were updated just after a reply was sent, so reading them right after a reply could miss it (flaky).
  The outcome is now recorded before the last byte goes out.

## 0.1.1 (14 Dec 2026)

- Commands now run without a shell by default, so the command string is never interpreted twice.
  Use `--shell` for pipes, `&&` or redirects. A command that needs a shell without `--shell` gets a clear error
  before any run.
- On Windows, launchers on PATH (like `npm.cmd` or `uv.exe`) are found without a shell.
- The proxy's request handler is now a normal class with small methods (was one 173 line function).
- The proxy's `Server` header shows the real version.
- `.env.example` and a full Features list in the README.
- 46 tests (was 32).

## 0.1.0 (11 Dec 2026)

First release on PyPI: 16 scenarios, resilience score, HTML/Markdown/JSON reports, pytest plugin, CI gate,
passthrough mode.
