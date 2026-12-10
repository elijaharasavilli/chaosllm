# ChaosLLM resilience report

- **Target:** `python case-studies/aid_agent.py`
- **Mode:** mock
- **Run at:** 2026-12-11 00:33:59
- **Score:** 93.3/100 (grade **A**), 13/15 passed

| Scenario | Expected | Result | Requests | Time |
|---|---|---|---|---|
| Rate-limit burst (429) | recover | ✅ recovered | 5 | 1.88s |
| Flaky server (503) | recover | ✅ recovered | 4 | 1.34s |
| One-off 500 | recover | ✅ recovered | 3 | 0.83s |
| Slow model | recover | ✅ recovered | 2 | 8.85s |
| Hung request | recover | ✅ recovered | 3 | 60.85s |
| Dropped connection | recover | ✅ recovered | 3 | 0.85s |
| Model retired (404) | recover | 🟡 failed gracefully | 1 | 0.84s |
| Broken tool-call JSON | recover | ✅ recovered | 2 | 0.82s |
| Hallucinated tool | recover | ✅ recovered | 2 | 0.77s |
| Empty reply | recover | ✅ recovered | 3 | 0.85s |
| Empty choices list | recover | 🟡 failed gracefully | 1 | 0.77s |
| Stream cut mid-answer | recover | ➖ not triggered | 2 | 0.82s |
| Context too long (400) | graceful | ✅ failed gracefully | 1 | 0.87s |
| Quota exhausted | graceful | ✅ failed gracefully | 6 | 8.36s |
| Full outage | graceful | ✅ failed gracefully | 6 | 2.34s |
| Chaos monkey (mixed) | recover | ✅ recovered | 4 | 1.34s |

## How to fix

- **Model retired (404)**: Keep a fallback model list; on 404 model_not_found switch models instead of retrying the dead one.
- **Empty choices list**: Never index choices[0] blindly; check the list and retry or raise a clear error.
