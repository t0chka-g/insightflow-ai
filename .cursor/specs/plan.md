# Plan

0. Review contracts and source traceability; resolve real gaps in ADR; create repository skeleton and config. Do not rewrite the whole pack.
1. P0 vertical slice: deterministic demo CSV → validated rows → metrics/signals → text/JSON output. Run T01–T09. Gate: no LLM, no network, real expected values.
2. P0 delivery and AI summary: bounded provider, fallback, Telegram sender, CLI live-send; add mocks and runtime prompts. Gate: offline full pipeline, T10–T11. Real API tests only if configured and explicitly requested.
3. P1 bot and ingestion: menu, document upload, XLSX/XLS/TSV, mappings/confirmation, state cleanup, demo, error feedback. Gate: T12–T13, all implemented actions usable.
4. Persistence and settings: scoped SQLite, history/reanalysis/delete, report snapshots. Gate: T14, T17; no cross-user access.
5. P1 reporting and dialogue: export XLSX/charts, read-only tools, grounded response validation. Gate: T15–T16.
6. Release: actual diagram, README, example, CI, Docker, demo script, testing report and source traceability audit. Gate T18–T19; run full suite, offline demo, compile/import sanity; build container when environment permits. Distinguish real and mocked results.

Each phase uses implementation + verification, not just scaffolding. If a P1 task is blocked, finish P0 and independent P1 tasks; explicitly report the blocker and remove inaccessible menu actions rather than misrepresent completion. Do not reduce the requested scope silently. No external publishing or secrets. Final handoff lists manual LIVE1–LIVE2, exact commands and residual risks.
