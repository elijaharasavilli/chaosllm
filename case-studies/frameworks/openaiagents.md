# ChaosLLM resilience report

- **Target:** `python case-studies/drivers/frameworks/openaiagents_app.py`
- **Mode:** mock
- **Run at:** 2026-12-22 23:02:19
- **API:** OpenAI chat completions
- **Calls:** 35 total, 22 wasted (no usable answer), 9 more than a healthy run needs
- **Score:** 73.3/100 (grade **C**), 9/15 passed

| Scenario | Expected | Result | Requests | Time |
|---|---|---|---|---|
| Rate-limit burst (429) | recover | 🟡 failed gracefully | 3 | 4.12s |
| Flaky server (503) | recover | ✅ recovered | 4 | 2.47s |
| One-off 500 | recover | ✅ recovered | 3 | 1.97s |
| Slow model | recover | ✅ recovered | 2 | 9.8s |
| Hung request | recover | ❌ hung | 1 | 60.07s |
| Dropped connection | recover | ✅ recovered | 3 | 1.71s |
| Model retired (404) | recover | 🟡 failed gracefully | 1 | 1.1s |
| Broken tool-call JSON | recover | ✅ recovered | 2 | 1.16s |
| Hallucinated tool | recover | 🟡 failed gracefully | 1 | 1.19s |
| Empty reply | recover | ❌ wrong output | 1 | 1.22s |
| Empty choices list | recover | 🟡 failed gracefully | 1 | 0.99s |
| Stream cut mid-answer | recover | ➖ not triggered | 2 | 1.01s |
| Context too long (400) | graceful | ✅ failed gracefully | 1 | 1.72s |
| Quota exhausted | graceful | ✅ failed gracefully | 3 | 2.53s |
| Full outage | graceful | ✅ failed gracefully | 3 | 2.69s |
| Chaos monkey (mixed) | recover | ✅ recovered | 4 | 2.34s |

## How to fix

- **Rate-limit burst (429)**: Retry 429s with exponential backoff, and wait at least the Retry-After time before retrying.
- **Hung request**: Always set a request timeout (the OpenAI and Claude SDKs wait 10 minutes by default!) and retry after it fires.
- **Model retired (404)**: Keep a fallback model list; on 404 model_not_found switch models instead of retrying the dead one.
- **Hallucinated tool**: Only run tools from your allow-list; reply with a tool error like 'unknown tool' and continue.
- **Empty reply**: Check for empty content; retry once or nudge the model instead of showing a blank answer.
- **Empty choices list**: Never index choices[0] blindly; check the list and retry or raise a clear error.
