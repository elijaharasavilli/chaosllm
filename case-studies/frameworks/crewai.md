# ChaosLLM resilience report

- **Target:** `python case-studies/drivers/frameworks/crewai_app.py`
- **Mode:** mock
- **Run at:** 2026-12-24 18:44:43
- **API:** OpenAI chat completions
- **Calls:** 47 total, 29 wasted (no usable answer), 18 more than a healthy run needs
- **Score:** 83.3/100 (grade **B**), 11/15 passed

| Scenario | Expected | Result | Requests | Time |
|---|---|---|---|---|
| Rate-limit burst (429) | recover | ✅ recovered | 5 | 5.73s |
| Flaky server (503) | recover | ✅ recovered | 4 | 3.87s |
| One-off 500 | recover | ✅ recovered | 3 | 3.66s |
| Slow model | recover | ✅ recovered | 2 | 10.37s |
| Hung request | recover | ❌ hung | 1 | 60.02s |
| Dropped connection | recover | ✅ recovered | 3 | 3.05s |
| Model retired (404) | recover | 🟡 failed gracefully | 1 | 2.64s |
| Broken tool-call JSON | recover | ✅ recovered | 2 | 2.89s |
| Hallucinated tool | recover | ✅ recovered | 2 | 2.44s |
| Empty reply | recover | ✅ recovered | 3 | 3.12s |
| Empty choices list | recover | 🟡 failed gracefully | 1 | 2.92s |
| Stream cut mid-answer | recover | ➖ not triggered | 2 | 2.42s |
| Context too long (400) | graceful | ✅ failed gracefully | 2 | 2.8s |
| Quota exhausted | graceful | 🟡 failed gracefully | 9 | 9.38s |
| Full outage | graceful | ✅ failed gracefully | 3 | 3.85s |
| Chaos monkey (mixed) | recover | ✅ recovered | 4 | 3.73s |

## How to fix

- **Hung request**: Always set a request timeout (the OpenAI and Claude SDKs wait 10 minutes by default!) and retry after it fires.
- **Model retired (404)**: Keep a fallback model list; on 404 model_not_found switch models instead of retrying the dead one.
- **Empty choices list**: Never index choices[0] blindly; check the list and retry or raise a clear error.
- **Quota exhausted**: insufficient_quota is not temporary: stop quickly and show a clear message instead of retrying.
