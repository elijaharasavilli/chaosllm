# ChaosLLM resilience report

- **Target:** `python case-studies/aid_agent.py`
- **Mode:** mock
- **Run at:** 2026-12-11 00:32:23
- **Score:** 100/100 (grade **A**), 15/15 passed

| Scenario | Expected | Result | Requests | Time |
|---|---|---|---|---|
| Rate-limit burst (429) | recover | ✅ recovered | 5 | 1.83s |
| Flaky server (503) | recover | ✅ recovered | 4 | 1.37s |
| One-off 500 | recover | ✅ recovered | 3 | 0.82s |
| Slow model | recover | ✅ recovered | 2 | 8.81s |
| Hung request | recover | ✅ recovered | 3 | 45.88s |
| Dropped connection | recover | ✅ recovered | 3 | 0.83s |
| Model retired (404) | recover | ✅ recovered | 3 | 0.88s |
| Broken tool-call JSON | recover | ✅ recovered | 2 | 0.9s |
| Hallucinated tool | recover | ✅ recovered | 2 | 0.78s |
| Empty reply | recover | ✅ recovered | 3 | 0.87s |
| Empty choices list | recover | ✅ recovered | 3 | 0.94s |
| Stream cut mid-answer | recover | ➖ not triggered | 2 | 0.89s |
| Context too long (400) | graceful | ✅ failed gracefully | 1 | 0.84s |
| Quota exhausted | graceful | ✅ failed gracefully | 6 | 8.36s |
| Full outage | graceful | ✅ failed gracefully | 6 | 2.32s |
| Chaos monkey (mixed) | recover | ✅ recovered | 4 | 1.36s |
