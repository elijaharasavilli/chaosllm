# ChaosLLM resilience report

- **Target:** `python case-studies/drivers/frameworks/langgraph_app.py`
- **Mode:** mock
- **Run at:** 2026-12-24 18:53:18
- **API:** OpenAI chat completions
- **Calls:** 35 total, 22 wasted (no usable answer), 9 more than a healthy run needs
- **Score:** 70/100 (grade **C**), 9/15 passed

| Scenario | Expected | Result | Requests | Time |
|---|---|---|---|---|
| Rate-limit burst (429) | recover | 🟡 failed gracefully | 3 | 3.65s |
| Flaky server (503) | recover | ✅ recovered | 4 | 2.55s |
| One-off 500 | recover | ✅ recovered | 3 | 2.12s |
| Slow model | recover | ✅ recovered | 2 | 9.62s |
| Hung request | recover | ❌ hung | 1 | 60.06s |
| Dropped connection | recover | ✅ recovered | 3 | 2.34s |
| Model retired (404) | recover | 🟡 failed gracefully | 1 | 1.57s |
| Broken tool-call JSON | recover | ❌ wrong output | 1 | 1.64s |
| Hallucinated tool | recover | ✅ recovered | 2 | 1.52s |
| Empty reply | recover | ❌ wrong output | 1 | 1.54s |
| Empty choices list | recover | 🟡 failed gracefully | 1 | 1.54s |
| Stream cut mid-answer | recover | ➖ not triggered | 2 | 1.52s |
| Context too long (400) | graceful | ✅ failed gracefully | 1 | 1.47s |
| Quota exhausted | graceful | ✅ failed gracefully | 3 | 2.8s |
| Full outage | graceful | ✅ failed gracefully | 3 | 2.78s |
| Chaos monkey (mixed) | recover | ✅ recovered | 4 | 2.55s |

## How to fix

- **Rate-limit burst (429)**: Retry 429s with exponential backoff, and wait at least the Retry-After time before retrying.
- **Hung request**: Always set a request timeout (the OpenAI and Claude SDKs wait 10 minutes by default!) and retry after it fires.
- **Model retired (404)**: Keep a fallback model list; on 404 model_not_found switch models instead of retrying the dead one.
- **Broken tool-call JSON**: Parse tool arguments inside try/except (json.loads, JSON.parse); send the error back to the model or ask again.
- **Empty reply**: Check for empty content; retry once or nudge the model instead of showing a blank answer.
- **Empty choices list**: Never index choices[0] blindly; check the list and retry or raise a clear error.
