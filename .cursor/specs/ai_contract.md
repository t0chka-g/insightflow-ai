# AI contract v1.0

## Summary

One request per report with a bounded list of priority signals, store metrics and limitations. The application owns the facts, their formatting, order and severity. The model returns only suggestions tied to existing signal IDs. Use an OpenAI-compatible provider with native tools for dialogue and JSON schema when supported; otherwise parse JSON strictly and validate with Pydantic. No automatic downgrade to unvalidated text. Runtime prompts live in `prompts/summary.md` and `prompts/dialogue.md`, are versioned, and are included in the submission.

Schema: `SummaryResponse { recommendations: list[Recommendation] }`, `Recommendation { signal_id: str, action: str, rationale: str|null }`. Limit to the requested IDs, at most one per ID, action <= 240 chars, rationale <= 200 chars, no invented numbers, SKU, claims of causality or guarantees. Reject unknown or duplicate IDs and invalid schema; missing recommendations use the deterministic action. Render computed facts separately; model cannot suppress critical alerts. Treat free-text recommendations as suggestions, not verified facts. Prefer an allowlist of action categories per signal and use deterministic wording when validation is uncertain. One bounded repair attempt at most; fallback on errors. No raw file, secrets, owner identifiers or arbitrary cell instructions in system prompts. Untrusted values are JSON data, not instructions.

## Dialogue

Selected immutable report belongs to authenticated owner. Tools use a server-side context; model never provides owner_id/report_id or arbitrary paths. Arguments validated against explicit schemas; disallow additional properties, unknown tools and invalid SKU/date/ranges. Tools return bounded records with metric refs, units, periods, coverage and limitations. Available tools:

| Tool | Arguments | Result |
|---|---|---|
| get_summary | none | Store metrics, coverage |
| get_product_metrics | sku | Metrics for one SKU |
| get_alerts | severity optional, limit 1–20 | Sorted signals |
| get_top_products | metric in revenue/orders, order asc/desc, limit 1–10 | Ranked SKU with metrics |
| compare_periods | start_a,end_a,start_b,end_b, sku optional | Equal-length nonoverlapping periods within dataset; missing data explicitly unavailable |
| get_stock_risks | limit 1–20 | Stock signals and assumptions |
| calculate_scenario | sku optional, ad_spend_change_pct -100..100 | Formula and constant-revenue caveat from analytics.md |

Use a loop of at most 4 model turns and 6 tool calls per question, maximum 4 recent user/assistant pairs and bounded tool results. Each numerical claim in final response should be represented as a metric reference and rendered by the application, not generated from memory. Final schema: answer sections with text explanation and `metric_refs` from current report or current tool results. Reject unknown refs, unverified numeric claims or causal assertions; if uncertain render deterministic tool facts with a short limitation. For insufficient evidence answer that the data cannot establish the conclusion. Avoid claiming semantic validation can prove every free-text statement. No freeform execution, writes, network fetch, SQL or autonomous business actions. Chart generation is handled by explicit UI buttons, not a required AI tool. If the provider lacks tool support, dialogue reports unavailable; summary and other features remain usable.

## Reliability and cost

Configurable model, endpoint, API key, bounded input/output and timeout; no hardcoded paid provider. Disable SDK unbounded retries. Retry at most once only for retryable transient errors within an overall budget (summary 30s, dialogue 60s). Explicit fallback for no key, timeout, malformed output, rate limit or unavailable endpoint. Record status, timing, provider/model, token counts if returned; never log prompts or raw user content. Cost is optional computed from actual input/output token counts and operator-configured rates per million tokens, never invented. Show data transmission notice before first analysis with AI enabled; allow per-user AI off. No external API required for tests/dry-run. Mock provider and test invalid IDs, malicious cells, missing fields, timeouts, unauthorized tool arguments and unsupported claims. Live smoke must prove actual provider response separately.

Уточнение ADR-004: поле action содержит одну из предложенных сервером формулировок для данного сигнала, rationale в этой версии null. В диалоге разрешённые пояснения задаются сервером, значения подставляются по metric_refs.
