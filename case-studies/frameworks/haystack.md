# ChaosLLM resilience report

- **Target:** `python case-studies/drivers/frameworks/haystack_app.py`
- **Mode:** mock
- **Run at:** 2026-12-22 23:06:20
- **API:** OpenAI chat completions
- **Calls:** 51 total, 28 wasted (no usable answer), 21 more than a healthy run needs
- **Score:** 96.7/100 (grade **A**), 14/15 passed

| Scenario | Expected | Result | Requests | Time |
|---|---|---|---|---|
| Rate-limit burst (429) | recover | ✅ recovered | 5 | 4.06s |
| Flaky server (503) | recover | ✅ recovered | 4 | 2.06s |
| One-off 500 | recover | ✅ recovered | 3 | 1.47s |
| Slow model | recover | ✅ recovered | 2 | 9.2s |
| Hung request | recover | ✅ recovered | 3 | 31.66s |
| Dropped connection | recover | ✅ recovered | 3 | 1.89s |
| Model retired (404) | recover | 🟡 failed gracefully | 1 | 1.04s |
| Broken tool-call JSON | recover | ✅ recovered | 3 | 1.08s |
| Hallucinated tool | recover | ✅ recovered | 2 | 1.05s |
| Empty reply | recover | ✅ recovered | 3 | 1.08s |
| Empty choices list | recover | ✅ recovered | 3 | 1.03s |
| Stream cut mid-answer | recover | ➖ not triggered | 2 | 1.04s |
| Context too long (400) | graceful | ✅ failed gracefully | 1 | 1.04s |
| Quota exhausted | graceful | ✅ failed gracefully | 6 | 15.37s |
| Full outage | graceful | ✅ failed gracefully | 6 | 13.69s |
| Chaos monkey (mixed) | recover | ✅ recovered | 4 | 1.9s |

## How to fix

- **Model retired (404)**: Keep a fallback model list; on 404 model_not_found switch models instead of retrying the dead one.
