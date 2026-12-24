## ResilienceBench: groq: openai/gpt-oss-120b

**12/15 correct** (pass the hidden check) · 12 verified by the fixer's own loop · 0 verified but wrong · 15/15 found by scan · 4 bad attempts thrown away · 1993.7 s · 9,629 tokens in / 11,050 out

| Case | Rule | Found | Verified | Correct | Attempts | Note |
|---|---|:-:|:-:|:-:|--:|---|
| timeout_openai | timeout | ✅ | ✅ | ✅ | 1 |  |
| timeout_async_in_function | timeout | ✅ | ✅ | ✅ | 1 |  |
| timeout_kwargs_dict | timeout | ✅ | ✅ | ✅ | 1 |  |
| timeout_anthropic | timeout | ✅ | ✅ | ✅ | 2 |  |
| requests_timeout | requests_timeout | ✅ | ✅ | ✅ | 1 |  |
| empty_choices_simple | empty_choices | ✅ | ✅ | ✅ | 1 |  |
| empty_choices_in_loop | empty_choices | ✅ | ✅ | ✅ | 1 |  |
| empty_candidates_gemini | empty_choices | ✅ | ✅ | ✅ | 1 |  |
| tool_json_basic | tool_json | ✅ | ✅ | ✅ | 1 |  |
| tool_json_in_agent_loop | tool_json | ✅ | ✅ | ✅ | 1 |  |
| unknown_tool | unknown_tool | ✅ | ✅ | ✅ | 1 |  |
| bounded_retry_tenacity | bounded_retry | ✅ | ✅ | ✅ | 1 |  |
| selective_retry | selective_retry | ✅ | ❌ | ❌ | 1 | the fixer model didn't answer (openai/gpt-oss-120b: ConnectError) |
| quota_retried | quota_no_retry | ✅ | ❌ | ❌ | 1 | the fixer model didn't answer (openai/gpt-oss-120b: ConnectError) |
| sdk_retries_off | own_retry | ✅ | ❌ | ❌ | 1 | the fixer model didn't answer (openai/gpt-oss-120b: ConnectError) |
