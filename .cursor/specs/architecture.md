# Architecture v1.0

## Runtime

One Python application, independent CLI and aiogram 3 long-polling adapter. No web server or background broker. Use Python 3.12+, pandas, openpyxl, xlrd, Pydantic, OpenAI SDK, matplotlib (Agg), sqlite3, pytest, Ruff. Use stdlib logging. Add dependencies only when justified. Dockerfile and compose.yaml with persistent local data volume and nonroot user; bind no ports. Lock actual verified versions. Single polling instance; CLI may run independently against its own data directory or configured DB with safe locking.

## Logical modules

Suggested layout (adapt names without changing boundaries):

```
pyproject.toml
src/insightflow/
  config.py
  models.py
  ingestion/{readers,mapping,validation}.py
  analytics/{metrics,signals,scenarios}.py
  ai/{provider,summary,tools,dialogue}.py
  storage/{sqlite,repository}.py
  reports/{text,excel,charts}.py
  services/{analysis,history,settings}.py
  telegram/{bot,handlers,keyboards,states}.py
  cli.py
prompts/{summary,dialogue}.md
fixtures/demo.csv
assets/architecture.svg
 tests/  # at repository root
```

Dependencies flow adapter → services → domain / ports; analytics accepts typed normalized rows and settings and returns immutable result; no imports of Telegram, network or SQLite from analytics. Renderers receive snapshots. AI tools call domain/services, never arbitrary DB queries. Keep this as a small package, avoid empty interfaces or one-file-per-class patterns.

## Storage

SQLite, parameterized SQL, foreign_keys ON, busy_timeout, WAL when supported. Idempotent schema initialization, schema version via PRAGMA user_version; no migration framework. Use short transactions and separate connections per thread/operation. Suggested tables: users(owner_id PK, settings_json, created_at), datasets(id, owner_id, created_at, source_name, normalized_json, quality_json), reports(id, owner_id, dataset_id, settings_json, snapshot_json, summary_json, ai_status, created_at). Use opaque IDs; owner constraint on every read/write/delete and ensure dataset owner matches report owner. Store normalized data only after confirmation, no persistent original file required. Delete report and unused dataset atomically; delete all own data explicitly with confirmation. Persist only bounded normalized data and report snapshot; no durable conversation history. Retain reports until deletion; document data location, backup responsibility and lack of automated retention. Use restrictive data-directory permissions, no secrets in database. Temporary upload/exports have unique names, scoped lifetime and cleanup in finally. Do not write user-provided filenames to filesystem paths. Never replace successful report when import fails.

## Configuration

`BOT_TOKEN`, `ALLOWED_USER_IDS` (explicit list for Telegram, fail closed when empty), `TELEGRAM_CHAT_ID` (CLI live-send only, explicitly configured), `LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL`, optional `LLM_INPUT_PRICE_PER_MILLION`, `LLM_OUTPUT_PRICE_PER_MILLION`, `DATA_DIR`, `LOG_LEVEL`, `MAX_CONCURRENT_ANALYSES`. .env.example uses placeholders, no real keys. AI disabled if missing key/model. CLI help and offline demo never require Telegram credentials. Validate live-specific config only for live commands. Configurable endpoint is trusted operator config, not user input. Do not transmit user data until notice/opt-in as defined in ai_contract.md.

## Concurrency and failure

Async network calls; parsing, rendering, sqlite and CPU work offloaded with asyncio.to_thread or bounded executor; global semaphore and per-owner guard. Always release guards in finally; cancellation of a worker thread does not stop it, do not release its processing slot until actual completion. Only a single selected report/context per owner, validate stale callbacks. Persist before Telegram delivery. For API failures show actionable errors. No automatic retry of an ambiguously delivered sendMessage. Respect explicit rate-limit response with bounded retry only where delivery is known not to have happened. Use plain text or properly escaped HTML and split messages <=3500 chars. Never leak another owner's data. Strict import limits and safe spreadsheet parsing from data_contract.md.

## Interfaces

Provide `python -m insightflow.cli demo --dry-run` and `python -m insightflow.cli analyze PATH --dry-run`, `python -m insightflow.cli demo --send` (explicit live smoke), and `python -m insightflow.telegram.bot`. Dry-run forces no network and outputs deterministic report plus local JSON artifact, using the same analytics and renderer. Document any equivalent final command exactly. Docker Compose starts bot, persists DATA_DIR; use compose run for CLI with a mounted data file if needed. README includes real SVG/PNG showing sources, processing, SQLite, AI and Telegram; Mermaid source optional. Keep README concise and use architecture.md for internal detail.

Уточнение ADR-004: CSV и аналитика используют stdlib и Pydantic. XLSX/XLS читают специализированные библиотеки. Загружаемые и отправляемые Telegram-файлы живут в ограниченных буферах процесса.
