# ChaosLLM resilience report

- **Target:** `python case-studies/drivers/frameworks/llamaindex_app.py`
- **Mode:** mock
- **Run at:** 2026-12-24 18:47:16
- **API:** OpenAI chat completions
- **Calls:** 40 total, 25 wasted (no usable answer), 13 more than a healthy run needs
- **Score:** 78.1/100 (grade **B**), 12/16 passed

| Scenario | Expected | Result | Requests | Time |
|---|---|---|---|---|
| Rate-limit burst (429) | recover | ✅ recovered | 5 | 5.5s |
| Flaky server (503) | recover | ✅ recovered | 4 | 3.21s |
| One-off 500 | recover | ✅ recovered | 3 | 2.63s |
| Slow model | recover | ✅ recovered | 2 | 10.13s |
| Hung request | recover | ❌ hung | 1 | 60.06s |
| Dropped connection | recover | ✅ recovered | 3 | 2.56s |
| Model retired (404) | recover | 🟡 failed gracefully | 1 | 2.11s |
| Broken tool-call JSON | recover | ✅ recovered | 2 | 2.1s |
| Hallucinated tool | recover | ✅ recovered | 2 | 2.2s |
| Empty reply | recover | ❌ wrong output | 1 | 2.81s |
| Empty choices list | recover | ❌ wrong output | 1 | 2.54s |
| Stream cut mid-answer | recover | ✅ recovered | 2 | 2.21s |
| Context too long (400) | graceful | ✅ failed gracefully | 1 | 2.64s |
| Quota exhausted | graceful | ✅ failed gracefully | 4 | 5.42s |
| Full outage | graceful | ✅ failed gracefully | 4 | 5.37s |
| Chaos monkey (mixed) | recover | ✅ recovered | 4 | 3.39s |

## How to fix

- **Hung request**: Always set a request timeout (the OpenAI and Claude SDKs wait 10 minutes by default!) and retry after it fires.
- **Model retired (404)**: Keep a fallback model list; on 404 model_not_found switch models instead of retrying the dead one.
- **Empty reply**: Check for empty content; retry once or nudge the model instead of showing a blank answer.
- **Empty choices list**: Never index choices[0] blindly; check the list and retry or raise a clear error.
