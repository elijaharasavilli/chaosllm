# How 7 agent frameworks survive a bad day, with their default settings

One small app per framework: one question, one tool, `gpt-4o-mini`, every setting at its default, and a `try/except`
around the framework so that an error it raises ends as a clean message. 16 failures of the AI API, one at a time, in
mock mode (no real API). Tested 22 Dec 2026, Python 3.13, 60 s limit per run.

| Framework | Version | Score | One request hangs | Empty reply | Broken tool JSON | Made-up tool | 3 rate limits in a row |
|---|---|---|---|---|---|---|---|
| [Haystack](frameworks/haystack.md) | 3.6.0 | **96.7 (A)** | recovered in 32 s | recovered | recovered | recovered | recovered |
| [Pydantic AI](frameworks/pydantic.md) | 2.83.0 | **83.3 (B)** | still waiting at 60 s | recovered | recovered | recovered | clear error |
| [CrewAI](frameworks/crewai.md) | 1.15.54 | **83.3 (B)** | still waiting at 60 s | recovered | recovered | recovered | recovered |
| [LlamaIndex](frameworks/llamaindex.md) | 0.14.26 | **78.1 (B)** | still waiting at 60 s | blank answer | recovered | recovered | recovered |
| [Agno](frameworks/agno.md) | 3.3.5 | **76.7 (B)** | still waiting at 60 s | blank answer | recovered | recovered | clear error |
| [OpenAI Agents SDK](frameworks/openaiagents.md) | 0.29.0 | **73.3 (C)** | still waiting at 60 s | blank answer | recovered | clear error | clear error |
| [LangChain `create_agent`](frameworks/langgraph.md) | 1.7.1 | **70.0 (C)** | still waiting at 60 s | blank answer | blank answer | recovered | clear error |

## What to take from it

- **Set a timeout.** Six of the seven were still waiting when the run was stopped after 60 s. They use the OpenAI SDK's
  default, which is 10 minutes per attempt. Haystack sets 30 s itself and recovered. With `timeout=15` on the model,
  LangChain and Agno recovered too (checked).
- **Check for a blank answer.** In four of the seven, an empty reply from the model comes back as a normal, successful,
  empty answer. Nothing is raised, so your app has to look.
- **Nobody switches model on its own.** A retired model (404) ends the run in all seven. A fallback list is your job.
- **No framework crashed on a made-up tool.** Six told the model and went on; the OpenAI Agents SDK stops with a clear
  `ModelBehaviorError`.
- LangChain keeps a tool call with broken JSON in `invalid_tool_calls` and ends the run with an empty answer. This is
  [known](https://github.com/langchain-ai/langchain/issues/33504).

## What it does not say

These are default settings, not the best each framework can do: most of them have options for timeouts, retries and
fallback models. A clear error for a permanent problem is good design and gets full marks where no recovery is possible.
The scores are for one tiny app with a fake AI on one day, not a ranking of the frameworks. DSPy was tried as well, but
it needs specially formatted answers that the fake AI does not give, so it has no score.

## Run it yourself

```bash
pip install chaosllm langchain langchain-openai
chaosllm run "python case-studies/drivers/frameworks/langgraph_app.py" --expect "ANSWER: \w"
```

The apps are in [`drivers/frameworks/`](drivers/frameworks/), the full reports in [`frameworks/`](frameworks/).
