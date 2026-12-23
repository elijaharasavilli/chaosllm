# ChaosLLM resilience report

- **Target:** `python case-studies/drivers/frameworks/pydantic_app.py`
- **Mode:** mock
- **Run at:** 2026-12-22 23:00:35
- **API:** OpenAI chat completions
- **Calls:** 38 total, 22 wasted (no usable answer), 10 more than a healthy run needs
- **Score:** 83.3/100 (grade **B**), 11/15 passed

| Scenario | Expected | Result | Requests | Time |
|---|---|---|---|---|
| Rate-limit burst (429) | recover | 🟡 failed gracefully | 3 | 4.52s |
| Flaky server (503) | recover | ✅ recovered | 4 | 2.95s |
| One-off 500 | recover | ✅ recovered | 3 | 2.82s |
| Slow model | recover | ✅ recovered | 2 | 10.15s |
| Hung request | recover | ❌ hung | 1 | 60.03s |
| Dropped connection | recover | ✅ recovered | 3 | 2.03s |
| Model retired (404) | recover | 🟡 failed gracefully | 1 | 2.4s |
| Broken tool-call JSON | recover | ✅ recovered | 2 | 2.5s |
| Hallucinated tool | recover | ✅ recovered | 2 | 2.34s |
| Empty reply | recover | ✅ recovered | 3 | 2.6s |
| Empty choices list | recover | 🟡 failed gracefully | 1 | 1.62s |
| Stream cut mid-answer | recover | ➖ not triggered | 2 | 1.61s |
| Context too long (400) | graceful | ✅ failed gracefully | 1 | 1.4s |
| Quota exhausted | graceful | ✅ failed gracefully | 3 | 3.38s |
| Full outage | graceful | ✅ failed gracefully | 3 | 3.57s |
| Chaos monkey (mixed) | recover | ✅ recovered | 4 | 3.3s |

## How to fix

- **Rate-limit burst (429)**: Retry 429s with exponential backoff, and wait at least the Retry-After time before retrying.
- **Hung request**: Always set a request timeout (the OpenAI and Claude SDKs wait 10 minutes by default!) and retry after it fires.
- **Model retired (404)**: Keep a fallback model list; on 404 model_not_found switch models instead of retrying the dead one.
- **Empty choices list**: Never index choices[0] blindly; check the list and retry or raise a clear error.
