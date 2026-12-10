# ChaosLLM resilience report

- **Target:** `python examples/robust_agent.py`
- **Mode:** mock
- **Run at:** 2026-12-11 00:37:56
- **Score:** 100/100 (grade **A**), 16/16 passed

| Scenario | Expected | Result | Requests | Time |
|---|---|---|---|---|
| Rate-limit burst (429) | recover | ✅ recovered | 5 | 4.55s |
| Flaky server (503) | recover | ✅ recovered | 4 | 1.77s |
| One-off 500 | recover | ✅ recovered | 3 | 1.14s |
| Slow model | recover | ✅ recovered | 2 | 8.67s |
| Hung request | recover | ✅ recovered | 3 | 21.29s |
| Dropped connection | recover | ✅ recovered | 3 | 1.21s |
| Model retired (404) | recover | ✅ recovered | 3 | 0.64s |
| Broken tool-call JSON | recover | ✅ recovered | 2 | 0.69s |
| Hallucinated tool | recover | ✅ recovered | 2 | 0.65s |
| Empty reply | recover | ✅ recovered | 3 | 1.22s |
| Empty choices list | recover | ✅ recovered | 3 | 1.24s |
| Stream cut mid-answer | recover | ✅ recovered | 3 | 1.1s |
| Context too long (400) | graceful | ✅ failed gracefully | 1 | 0.64s |
| Quota exhausted | graceful | ✅ failed gracefully | 1 | 0.7s |
| Full outage | graceful | ✅ failed gracefully | 5 | 17.07s |
| Chaos monkey (mixed) | recover | ✅ recovered | 4 | 1.61s |
