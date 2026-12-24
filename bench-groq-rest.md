## ResilienceBench: groq: openai/gpt-oss-120b

**2/3 correct** (pass the hidden check) · 3 verified by the fixer's own loop · 1 verified but wrong · 3/3 found by scan · 2 bad attempts thrown away · 70.8 s · 4,967 tokens in / 4,776 out

| Case | Rule | Found | Verified | Correct | Attempts | Note |
|---|---|:-:|:-:|:-:|--:|---|
| selective_retry | selective_retry | ✅ | ✅ | ❌ | 3 | hidden check failed: FAILED tests\test_hidden.py::test_rate_limit_still_retried - fakesdk.RateLimi... |
| quota_retried | quota_no_retry | ✅ | ✅ | ✅ | 1 |  |
| sdk_retries_off | own_retry | ✅ | ✅ | ✅ | 1 |  |
