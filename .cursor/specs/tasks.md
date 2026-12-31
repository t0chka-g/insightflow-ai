# Tasks — update with evidence, not estimates

- [x] A01 Read contracts and source; resolve contradictions; skeleton/pyproject/config. (NF01, T19) Сверен PDF и R/F/T, записан ADR-004, создан и проверен lock.
- [x] A02 Canonical models and CSV parsing, validation, fixture and templates. (F01–F02, T01–T02) 45 строк за 3 дня, 15 SKU, проверки CSV/кодировок и ошибок.
- [x] A03 Analytics metrics, signals, missingness and scenario calculation. (F03, T03–T08) Проверены независимые значения, граничные пороги, разрывы и сценарий.
- [x] A04 Text/JSON renderers and offline CLI. (F04/F06, T09) Два dry-run CLI дали идентичный JSON; 209 000 RUB и 418 заказов.
- [x] A05 Summary provider, prompt, validation and fallback. (F04, T10) Mock модели и HTTP-транспорта SDK, тесты схемы, usage и fallback.
- [x] A06 Telegram sender, explicit CLI send. (F05/F06, T11) Mock принял реальную сводку; таймаут не приводит к повторной отправке.
- [x] A07 Menu, demo, upload flow and guards. (F07/F12, T12) Демо, меню и загрузка через Dispatcher с mock транспортом.
- [x] A08 XLS/XLSX/TSV readers, sheet and column mapping, quality messages. (F07, T13) Синтетические XLS/XLSX/TSV, листы, подтверждение, лимиты и диагностика.
- [x] A09 SQLite storage and scoped repository tests. (F08, T14) Временная SQLite, перезапуск, удаление и отрицательные проверки изоляции.
- [x] A10 Settings, history, reanalysis, reset/delete and selected report context. (F08/F12, T14/T17) Настройки и повторный анализ хранят разные снимки; проверены кнопки истории.
- [x] A11 Excel report, formula safety, chart generation and bot buttons. (F09/F10, T15) Валидные XLSX/PNG, контроль типов, формул и рядов.
- [x] A12 AI dialogue, tools, grounding, bounded loops, privacy and fallback. (F11, T16) 8 из 8 golden сценариев на моках, лимиты, контекст и отказ от неподтверждённых фактов.
- [x] A13 Integrate all bot routes; verify cancel, stale callbacks, unavailable dependencies, resource limits. (F12, T12/T14/T16) Проверены отмена и устаревший callback, таймаут, пустой ключ, слот и ACL.
- [x] A14 README, SVG/PNG diagram, prompts, fixture, demo script, cost/limits/business questions. (F13, T18) README, схема SVG, шаблон, два демо-файла, промпты и сценарий записи.
- [x] A15 Docker/Compose, CI, .env.example, .gitignore, verified dependencies. (F14, T19) Рабочий образ, Compose, offline workflow, шаблон env и исключения Git.
- [x] A16 Run full offline suite, Ruff, CLI demo, actual available Docker checks; record output/evidence and fix failures. (F14, T01–T19) 56 pytest, Ruff, команды CLI, wheel/sdist, Compose и offline Docker smoke.
- [x] A17 Review against R01–R09 and F01–F14; report unfinished or unverified items, exact launch commands. (F14) Матрица и ревью по пяти критериям, запуск и инструкции LIVE1–LIVE2.
- [ ] LIVE1 Owner: real Telegram and LLM smoke per testing.md (only mark after observed).
- [ ] LIVE2 Owner: record and submit voice demo (only mark after actual recording).

Команды, доказательства и открытые live-проверки описаны в [отчёте](../../docs/verification.md).
