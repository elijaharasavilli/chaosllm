## ResilienceBench: gemini: gemini-3.8-flash

**5/12 correct** (pass the hidden check) · 6 verified by the fixer's own loop · 1 verified but wrong · 12/12 found by scan · 8 bad attempts thrown away · 1510.0 s · 5,996 tokens in / 2,365 out

| Case | Rule | Found | Verified | Correct | Attempts | Note |
|---|---|:-:|:-:|:-:|--:|---|
| timeout_anthropic | timeout | ✅ | ✅ | ✅ | 2 |  |
| requests_timeout | requests_timeout | ✅ | ✅ | ✅ | 1 |  |
| empty_choices_simple | empty_choices | ✅ | ✅ | ✅ | 1 |  |
| empty_choices_in_loop | empty_choices | ✅ | ✅ | ✅ | 1 |  |
| empty_candidates_gemini | empty_choices | ✅ | ❌ | ❌ | 1 | the fixer model didn't answer (gemini-3.6-flash: ConnectError) |
| tool_json_basic | tool_json | ✅ | ❌ | ❌ | 1 | the fixer model didn't answer (gemini-3.6-flash: ConnectError) |
| tool_json_in_agent_loop | tool_json | ✅ | ❌ | ❌ | 1 | the fixer model didn't answer (gemini-3.6-flash: ConnectError) |
| unknown_tool | unknown_tool | ✅ | ❌ | ❌ | 1 | the fixer model didn't answer (gemini-3.6-flash: ConnectError) |
| bounded_retry_tenacity | bounded_retry | ✅ | ❌ | ❌ | 1 | the fixer model didn't answer (gemini-3.6-flash: ConnectError) |
| selective_retry | selective_retry | ✅ | ✅ | ❌ | 1 | hidden check failed: FAILED tests\test_hidden.py::test_rate_limit_still_retried - fakesdk.RateLimi... |
| quota_retried | quota_no_retry | ✅ | ✅ | ✅ | 1 |  |
| sdk_retries_off | own_retry | ✅ | ❌ | ❌ | 2 | the account has no credits/quota left: [{ |
