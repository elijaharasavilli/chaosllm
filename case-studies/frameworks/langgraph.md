# ChaosLLM resilience report

- **Target:** `python case-studies/drivers/frameworks/langgraph_app.py`
- **Mode:** mock
- **Run at:** 2026-12-22 23:02:28
- **API:** OpenAI chat completions
- **Calls:** 35 total, 22 wasted (no usable answer), 9 more than a healthy run needs
- **Score:** 70/100 (grade **C**), 9/15 passed

| Scenario | Expected | Result | Requests | Time |
|---|---|---|---|---|
| Rate-limit burst (429) | recover | 🟡 failed gracefully | 3 | 4.3s |
| Flaky server (503) | recover | ✅ recovered | 4 | 2.38s |
| One-off 500 | recover | ✅ recovered | 3 | 1.92s |
| Slow model | recover | ✅ recovered | 2 | 10.39s |
| Hung request | recover | ❌ hung | 1 | 60.07s |
| Dropped connection | recover | ✅ recovered | 3 | 2.85s |
| Model retired (404) | recover | 🟡 failed gracefully | 1 | 1.57s |
| Broken tool-call JSON | recover | ❌ wrong output | 1 | 1.8s |
| Hallucinated tool | recover | ✅ recovered | 2 | 1.62s |
| Empty reply | recover | ❌ wrong output | 1 | 1.64s |
| Empty choices list | recover | 🟡 failed gracefully | 1 | 2.2s |
| Stream cut mid-answer | recover | ➖ not triggered | 2 | 2.05s |
| Context too long (400) | graceful | ✅ failed gracefully | 1 | 1.57s |
| Quota exhausted | graceful | ✅ failed gracefully | 3 | 3.63s |
| Full outage | graceful | ✅ failed gracefully | 3 | 3.1s |
| Chaos monkey (mixed) | recover | ✅ recovered | 4 | 3.14s |

## How to fix

- **Rate-limit burst (429)**: Retry 429s with exponential backoff, and wait at least the Retry-After time before retrying.
- **Hung request**: Always set a request timeout (the OpenAI and Claude SDKs wait 10 minutes by default!) and retry after it fires.
- **Model retired (404)**: Keep a fallback model list; on 404 model_not_found switch models instead of retrying the dead one.
- **Broken tool-call JSON**: Parse tool arguments inside try/except (json.loads, JSON.parse); send the error back to the model or ask again.
- **Empty reply**: Check for empty content; retry once or nudge the model instead of showing a blank answer.
- **Empty choices list**: Never index choices[0] blindly; check the list and retry or raise a clear error.
