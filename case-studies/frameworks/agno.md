# ChaosLLM resilience report

- **Target:** `python case-studies/drivers/frameworks/agno_app.py`
- **Mode:** mock
- **Run at:** 2026-12-24 18:49:31
- **API:** OpenAI chat completions
- **Calls:** 36 total, 22 wasted (no usable answer), 9 more than a healthy run needs
- **Score:** 76.7/100 (grade **B**), 10/15 passed

| Scenario | Expected | Result | Requests | Time |
|---|---|---|---|---|
| Rate-limit burst (429) | recover | 🟡 failed gracefully | 3 | 3.35s |
| Flaky server (503) | recover | ✅ recovered | 4 | 2.28s |
| One-off 500 | recover | ✅ recovered | 3 | 1.99s |
| Slow model | recover | ✅ recovered | 2 | 9.51s |
| Hung request | recover | ❌ hung | 1 | 60.05s |
| Dropped connection | recover | ✅ recovered | 3 | 1.51s |
| Model retired (404) | recover | 🟡 failed gracefully | 1 | 1.05s |
| Broken tool-call JSON | recover | ✅ recovered | 2 | 1.23s |
| Hallucinated tool | recover | ✅ recovered | 2 | 1.27s |
| Empty reply | recover | ❌ wrong output | 1 | 1.32s |
| Empty choices list | recover | 🟡 failed gracefully | 1 | 1.22s |
| Stream cut mid-answer | recover | ➖ not triggered | 2 | 1.12s |
| Context too long (400) | graceful | ✅ failed gracefully | 1 | 1.09s |
| Quota exhausted | graceful | ✅ failed gracefully | 3 | 2.35s |
| Full outage | graceful | ✅ failed gracefully | 3 | 2.6s |
| Chaos monkey (mixed) | recover | ✅ recovered | 4 | 1.99s |

## How to fix

- **Rate-limit burst (429)**: Retry 429s with exponential backoff, and wait at least the Retry-After time before retrying.
- **Hung request**: Always set a request timeout (the OpenAI and Claude SDKs wait 10 minutes by default!) and retry after it fires.
- **Model retired (404)**: Keep a fallback model list; on 404 model_not_found switch models instead of retrying the dead one.
- **Empty reply**: Check for empty content; retry once or nudge the model instead of showing a blank answer.
- **Empty choices list**: Never index choices[0] blindly; check the list and retry or raise a clear error.
