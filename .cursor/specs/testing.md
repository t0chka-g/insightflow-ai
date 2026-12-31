# Testing and acceptance

Use pytest; offline default, no secrets, deterministic synthetic fixtures, temporary DB, fake network clients, no network in CI. Tests assert actual expected numbers and signal codes, not implementation details. Create fixture of 15 SKU over 3 days with normal and abnormal cases; additional small fixtures isolate each rule. Compute expected values independently (hand-derived examples below), not by calling the code under test. Trace tests to F and R IDs.

| ID | Coverage / acceptance |
|---|---|
| T01 | CSV comma/semicolon, BOM/CP1251, decimal comma, SKU leading zeros, invalid rows and missing mandatory fields; proper diagnostics |
| T02 | Demo 45 rows, 15 distinct SKUs, exactly 3 dates; fixture includes expected signals and at least one normal SKU; repeat produces same metrics |
| T03 | Two SKU revenue 100 and 900, advertising 20 and 90: total DRR 11%, not 15%; 0 denominator unavailable; missing costs not zero |
| T04 | Latest stock 40, units sold 10/day => 4 days, not sum of stocks; stock exactly 3 critical, exactly 7 not low; missing dates/zero velocity unavailable; orders proxy explicitly marked |
| T05 | Day1 orders 10, day2 8 => -20% warning; baseline zero unavailable; comparison windows equal and complete; missing row not zero |
| T06 | DRR boundaries 15%, 30%, >30%; ad spend without sales and zero revenue handled; no duplicate warning + critical for same category |
| T07 | Duplicate/conflicting row rules, optional field coverage, date/sku normalization, invalid negative values, oversized input and unsafe XLSX rejection |
| T08 | Stable priority sorting, distinct SKU count, no-signal report, missing ROAS/COGS, scenario 100 spend on 1000 revenue at -20% => 80 and 8% with caveat |
| T09 | CLI demo dry-run and analyze dry-run produce report without any network; same computation as bot |
| T10 | AI valid summary, unknown/duplicate IDs, injection, malformed JSON, unsupported claims, missing key, timeout; facts never changed and fallback present |
| T11 | Telegram mocked send receives rendered real summary, errors surfaced, no duplicate retry on ambiguous delivery; message length and escaping |
| T12 | Bot flow demo and file upload through confirmation and summary; invalid input, stale callbacks, cancellation, per-owner guard; no inert menu actions |
| T13 | XLS/XLSX/TSV, multi-sheet selection, ambiguous headers, template; confirm mapping; limits and input sanitation |
| T14 | SQLite restart persistence, report settings snapshot, history, delete, two-owner isolation including guessed IDs and tool context |
| T15 | XLSX opens via openpyxl, correct sheets, numeric values and formula injection prevention; charts are valid nonempty PNG with correct source series |
| T16 | Tool calling valid and invalid arguments, known metric refs, insufficient history, unknown SKU, bounded loop, provider failure, context reset |
| T17 | Settings validation, cross-field thresholds, reanalysis new snapshot, old report unchanged |
| T18 | README commands verified in clean env when possible; diagram exists, sample CSV, prompts, assumptions, alternatives, cost caveats, demo video script |
| T19 | Ruff, tests, no credentials or runtime files in git status, .env.example, Docker build/start smoke if available; document not run items |

For AI evaluation use a small golden set of at least 8 questions/scenarios: known SKU metric, comparison, stock risk, high DRR, missing metric, what-if, unknown SKU, prompt injection. Record expected tool and facts; offline mock verifies orchestration, not model intelligence. Optional real-provider run records actual outputs and manual factual assessment. No fake precision/recall, no invented tokens or claims of 100% accuracy. Report number passed/failed, examples and limitations. Tests of deterministic detectors use actual expected alerts and negatives.

## Live checks (manual, not implied by offline tests)

LIVE1: configure private bot via BotFather, allow tester ID, obtain chat ID safely, set env and run bot. Send real demo CSV and XLSX, confirm mapping, receive actual summary; run /demo; open history and export. With model key enabled, ask one grounded question and inspect answer; disable key and verify fallback. CLI --send is an additional reproduction route. Record observed result, not tokens or personal data. If external network/keys unavailable, mark unverified. Never claim real sending based on mocks.

LIVE2: user records 2–3 minute voice screencast: show upload → detection → actual Telegram summary → one follow-up → Excel briefly; explain why deterministic rules + LLM, validation, limitations, and a real alternative considered or tested. Do not fake screen recording. Include script in `docs/demo_script.md`; only owner submits it.

### Проверка реального AI по запросу

Запуск `uv run --locked pytest --live-llm -m live_llm -q -s` использует настроенную модель только на синтетическом демо. Он проверяет схему сводки и восемь вопросов, включая цифры, пропуски и отказ от чужих данных. Детерминированный fallback не засчитывается как валидированный ответ провайдера. Обычный pytest оставляет сетевые проверки выключенными.
