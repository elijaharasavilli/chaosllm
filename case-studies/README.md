# Case studies

## Ask India's Data (my own production app)

[Ask India's Data](https://github.com/elijaharasavilli/Ask-Indias-Data) is a text-to-SQL agent live on Render. Its AI
client already had retries, model fallback and a backup provider, because free tiers kept failing in production.
ChaosLLM still found two real bugs:

| Scenario | Before | Why | Fix |
|---|---|---|---|
| Model retired (404) | failed gracefully | a 404 was treated as fatal, so the question ended even though fallback models were configured. This is exactly what happened in production when `gemini-2.5-flash` was retired. | mark the model as unavailable and switch to the next one immediately |
| Empty choices list | failed gracefully | `r.choices[0]` raised `IndexError` on a 200 reply with `"choices": []` | treat it like a busy model and retry |

**Score: 93.3 → 100.** Both fixes are covered by new tests in AID's `tests/test_llm_client.py`.

- Before: [aid-before.md](aid-before.md)
- After: [aid-after.md](aid-after.md)
- Harness: [aid_agent.py](aid_agent.py) (run it from the AID folder)

## Tutorial agent vs hardened agent

See the main README: the tool-calling loop most tutorials teach scores **33.3 (F)**, and the hardened version scores **100 (A)**.
