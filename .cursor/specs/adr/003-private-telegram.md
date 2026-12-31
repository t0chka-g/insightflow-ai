# ADR-003: Private Telegram and local persistence
Status: accepted.
Decision: allowlisted private chats, SQLite report snapshots, no durable raw file or full conversation history. No public SaaS, no OAuth or full RBAC. Files never sent wholesale to LLM. Consequences: easy demo and owner isolation; operators manage access, data deletion and backup. Explicit user awareness for external model processing; disable AI without losing core analysis.
