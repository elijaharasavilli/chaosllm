# ChaosLLM resilience report

- **Target:** `python case-studies/drivers/frameworks/pydantic_app.py`
- **Mode:** mock
- **Run at:** 2026-12-24 18:55:38
- **API:** OpenAI chat completions
- **Calls:** 38 total, 22 wasted (no usable answer), 10 more than a healthy run needs
- **Score:** 83.3/100 (grade **B**), 11/15 passed

| Scenario | Expected | Result | Requests | Time |
|---|---|---|---|---|
| Rate-limit burst (429) | recover | 🟡 failed gracefully | 3 | 3.6s |
| Flaky server (503) | recover | ✅ recovered | 4 | 2.49s |
| One-off 500 | recover | ✅ recovered | 3 | 2.14s |
| Slow model | recover | ✅ recovered | 2 | 9.58s |
| Hung request | recover | ❌ hung | 1 | 60.04s |
| Dropped connection | recover | ✅ recovered | 3 | 2.36s |
| Model retired (404) | recover | 🟡 failed gracefully | 1 | 1.62s |
| Broken tool-call JSON | recover | ✅ recovered | 2 | 1.8s |
| Hallucinated tool | recover | ✅ recovered | 2 | 1.72s |
| Empty reply | recover | ✅ recovered | 3 | 1.57s |
| Empty choices list | recover | 🟡 failed gracefully | 1 | 1.71s |
| Stream cut mid-answer | recover | ➖ not triggered | 2 | 1.64s |
| Context too long (400) | graceful | ✅ failed gracefully | 1 | 1.51s |
| Quota exhausted | graceful | ✅ failed gracefully | 3 | 3.03s |
| Full outage | graceful | ✅ failed gracefully | 3 | 2.93s |
| Chaos monkey (mixed) | recover | ✅ recovered | 4 | 2.56s |

## How to fix

- **Rate-limit burst (429)**: Retry 429s with exponential backoff, and wait at least the Retry-After time before retrying.
- **Hung request**: Always set a request timeout (the OpenAI and Claude SDKs wait 10 minutes by default!) and retry after it fires.
- **Model retired (404)**: Keep a fallback model list; on 404 model_not_found switch models instead of retrying the dead one.
- **Empty choices list**: Never index choices[0] blindly; check the list and retry or raise a clear error.
