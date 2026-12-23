# Case studies

**New: [how 7 agent frameworks survive a bad day](frameworks.md)** (LangChain, CrewAI, Pydantic AI, LlamaIndex, OpenAI
Agents SDK, Agno and Haystack, default settings).

ChaosLLM run on my own production app and on three popular open source LLM tools.
All runs use mock mode (no real API, no cost). Tested 11 Dec 2026.

| App | Score | Grade | What ChaosLLM found |
|---|---|---|---|
| [Ask India's Data](#ask-indias-data-my-own-production-app) (my app) | 93.3 → **100** | A | 2 real bugs, both fixed |
| [simonw/llm](#simonwllm) | 85.7 | B | No request timeout option |
| [TheR1D/shell_gpt](#ther1dshell_gpt) | 57.1 | D | Full Python traceback on every API error |
| [huggingface/smolagents](#huggingfacesmolagents) | 53.3 | D | Out of credits error retried for minutes; crash on empty `choices` |

## Ask India's Data (my own production app)

[Ask India's Data](https://github.com/elijaharasavilli/Ask-Indias-Data) is a text-to-SQL agent live on Render. Its AI
client already had retries, model fallback and a backup provider, because free tiers kept failing in production.
ChaosLLM still found two real bugs:

| Scenario | Before | Why | Fix |
|---|---|---|---|
| Model retired (404) | failed gracefully | a 404 was treated as fatal, so the question ended even though fallback models were configured. This is exactly what happened in production when `gemini-2.5-flash` was retired. | mark the model as unavailable and switch to the next one immediately |
| Empty choices list | failed gracefully | `r.choices[0]` raised `IndexError` on a 200 reply with `"choices": []` | treat it like a busy model and retry |

**Score: 93.3 → 100.** Both fixes are covered by new tests in AID's `tests/test_llm_client.py`.

- Before: [aid-before.md](aid-before.md)
- After: [aid-after.md](aid-after.md)
- Harness: [aid_agent.py](aid_agent.py) (run it from the AID folder)

## Popular open source tools

Each tool was run through all 16 scenarios with a tiny driver script in [`drivers/`](drivers/).

### How to read these scores

- The drivers have no extra error handling, so the score shows each tool's **default** behaviour.
- A library raising an exception for a permanent error (like context too long) is often the right design.
  Those runs count as "crashed" in the score, but I only reported problems that hurt real users.
- Some "hung" results are long timeouts, not bugs. shell_gpt's 60 s REQUEST_TIMEOUT equals the test timeout,
  and smolagents waits 120 to 240 s on purpose after the SDK's own 429 retries. These were not reported.

### simonw/llm

Version 0.32.1 · **85.7 (B)** · 11 of 14 passed.
Handles 503, 500 and dropped connections, and every API error comes out as a clean one line message.
The one real gap: there's no way to set a request timeout, so a hung server means waiting for the OpenAI SDK
default of 10 minutes per attempt.

### TheR1D/shell_gpt

Version 1.5.1 · **57.1 (D)** · 8 of 14 passed.
Retries 503, 500 and dropped connections, and survives empty replies and cut streams. But every API error
(quota used up, outage, context too long, retired model) ends with a full Python traceback instead of a short
message.

### huggingface/smolagents

Version 1.26.0 · **53.3 (D)** · 8 of 15 passed.
Recovers well from broken tool JSON and hallucinated tools. Two real problems:

- `is_rate_limit_error()` treats any error containing "429" as a rate limit, including `insufficient_quota`
  (account out of credits). That gets retried with backoff, so the user waits about 6 to 20 minutes for an
  error that waiting can't fix. With a 6 line fix, the same scenario fails in 3.6 s.
- An HTTP 200 reply with `"choices": []` crashes with "list index out of range".

## Reports and fixes

| Tool | Issue | PR | Status |
|---|---|---|---|
| Ask India's Data | 404 fallback, empty choices | fixed in my repo | ✅ fixed |
| smolagents | insufficient_quota retried as a rate limit | [#3441](https://github.com/huggingface/smolagents/issues/3441), fixed by the maintainers in [#3460](https://github.com/huggingface/smolagents/pull/3460) | ✅ fixed upstream |
| smolagents | empty choices crash | already fixed on main when I checked (Dec 2026) | ✅ fixed upstream |
| llm | request timeout option | added a repro to the open timeout issue | waiting |
| shell_gpt | traceback instead of a short message | (link) | waiting |

## Static scan (`chaosllm scan`, 0.3)

The same projects, scanned on 17 Dec 2026 with `chaosllm scan` (main code only; tests and examples skipped).
Every finding below was checked by hand.

| Project | Findings | What they are |
|---|---|---|
| simonw/llm 0.38 | 4 | `openai.OpenAI(**kwargs)` built without a timeout in `get_client` (sync and async), an embeddings client without a timeout, and an unchecked `completion.choices[0]` in the legacy completion model |
| huggingface/smolagents (main) | 6 | four built-in web tools call `requests.get` with no timeout (one slow site freezes the agent), and the OpenAI and Azure OpenAI models are created from `client_kwargs` with no default timeout |
| AutoReel AI (mine) | 0 | |

## Tutorial agent vs hardened agent

See the main README: the tool-calling loop most tutorials teach scores **33.3 (F)**, and the hardened version
scores **100 (A)**.

## Run it yourself

```bash
pip install chaosllm smolagents
chaosllm run "python case-studies/drivers/smolagents_driver.py" -t 120 -o smolagents.html
```

For shell_gpt: `chaosllm run 'sgpt --no-cache "say hello"' -e API_BASE_URL={url} -t 90`
For llm: `chaosllm run "python case-studies/drivers/llm_driver.py" -t 90`
