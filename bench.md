## ResilienceBench: gemini: gemini-3.8-flash

**3/15 correct** (pass the hidden check) · 3 verified by the fixer's own loop · 0 verified but wrong · 15/15 found by scan · 15 bad attempts thrown away · 1430.5 s · 6,280 tokens in / 1,713 out

| Case | Rule | Found | Verified | Correct | Attempts | Note |
|---|---|:-:|:-:|:-:|--:|---|
| timeout_openai | timeout | ✅ | ✅ | ✅ | 2 |  |
| timeout_async_in_function | timeout | ✅ | ✅ | ✅ | 3 |  |
| timeout_kwargs_dict | timeout | ✅ | ✅ | ✅ | 1 |  |
| timeout_anthropic | timeout | ✅ | ❌ | ❌ | 1 | the account has no credits/quota left: [{ |
| requests_timeout | requests_timeout | ✅ | ❌ | ❌ | 1 | the account has no credits/quota left: [{ |
| empty_choices_simple | empty_choices | ✅ | ❌ | ❌ | 1 | the account has no credits/quota left: [{ |
| empty_choices_in_loop | empty_choices | ✅ | ❌ | ❌ | 1 | the account has no credits/quota left: [{ |
| empty_candidates_gemini | empty_choices | ✅ | ❌ | ❌ | 1 | the account has no credits/quota left: [{ |
| tool_json_basic | tool_json | ✅ | ❌ | ❌ | 1 | the account has no credits/quota left: [{ |
| tool_json_in_agent_loop | tool_json | ✅ | ❌ | ❌ | 1 | the account has no credits/quota left: [{ |
| unknown_tool | unknown_tool | ✅ | ❌ | ❌ | 1 | the account has no credits/quota left: [{ |
| bounded_retry_tenacity | bounded_retry | ✅ | ❌ | ❌ | 1 | the account has no credits/quota left: [{ |
| selective_retry | selective_retry | ✅ | ❌ | ❌ | 1 | the account has no credits/quota left: [{ |
| quota_retried | quota_no_retry | ✅ | ❌ | ❌ | 1 | the account has no credits/quota left: [{ |
| sdk_retries_off | own_retry | ✅ | ❌ | ❌ | 1 | the account has no credits/quota left: [{ |
