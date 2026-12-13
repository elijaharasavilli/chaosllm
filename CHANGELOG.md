# Changelog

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
