# ADR-001: Modular monolith
Status: accepted.
Decision: one Python runtime, Telegram adapter + CLI, SQLite, simple modules. Alternatives: n8n workflow (quick automation but less control over data contracts/tests), web app (extra UI/hosting), microservices (unnecessary operational cost). These are considered alternatives, not benchmarked implementations. Consequences: easy local deployment and testing, limited single-node concurrency. Do not add queue/ORM/web layer without a new requirement.
