# ChaosLLM resilience report

- **Target:** `python examples/tutorial_agent.py`
- **Mode:** mock
- **Run at:** 2026-12-11 00:37:08
- **Score:** 33.3/100 (grade **F**), 5/15 passed

| Scenario | Expected | Result | Requests | Time |
|---|---|---|---|---|
| Rate-limit burst (429) | recover | ❌ crashed | 3 | 2.72s |
| Flaky server (503) | recover | ✅ recovered | 4 | 1.59s |
| One-off 500 | recover | ✅ recovered | 3 | 1.14s |
| Slow model | recover | ✅ recovered | 2 | 8.68s |
| Hung request | recover | ❌ hung | 1 | 15.02s |
| Dropped connection | recover | ✅ recovered | 3 | 1.15s |
| Model retired (404) | recover | ❌ crashed | 1 | 0.7s |
| Broken tool-call JSON | recover | ❌ crashed | 1 | 0.66s |
| Hallucinated tool | recover | ❌ crashed | 1 | 0.81s |
| Empty reply | recover | ❌ wrong output | 1 | 0.67s |
| Empty choices list | recover | ❌ crashed | 1 | 0.69s |
| Stream cut mid-answer | recover | ➖ not triggered | 2 | 0.7s |
| Context too long (400) | graceful | ❌ crashed | 1 | 0.72s |
| Quota exhausted | graceful | ❌ crashed | 3 | 1.98s |
| Full outage | graceful | ❌ crashed | 3 | 1.88s |
| Chaos monkey (mixed) | recover | ✅ recovered | 4 | 1.6s |

## How to fix

- **Rate-limit burst (429)**: Retry 429s with exponential backoff, and wait at least the Retry-After time before retrying.
- **Hung request**: Always set a request timeout (the OpenAI SDK default is 10 minutes!) and retry after it fires.
- **Model retired (404)**: Keep a fallback model list; on 404 model_not_found switch models instead of retrying the dead one.
- **Broken tool-call JSON**: Wrap json.loads of tool arguments in try/except; send the error back to the model or ask again.
- **Hallucinated tool**: Only run tools from your allow-list; reply with a tool error like 'unknown tool' and continue.
- **Empty reply**: Check for empty content; retry once or nudge the model instead of showing a blank answer.
- **Empty choices list**: Never index choices[0] blindly; check the list and retry or raise a clear error.
- **Context too long (400)**: Don't retry a 400 unchanged. Trim or summarise history, or show a clear 'too long' message.
- **Quota exhausted**: insufficient_quota is not temporary: stop quickly and show a clear message instead of retrying.
- **Full outage**: Cap retries (3-5 attempts) and total wait time, then fail with a friendly error. Don't loop forever.
