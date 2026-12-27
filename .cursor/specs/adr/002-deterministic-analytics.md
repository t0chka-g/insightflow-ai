# ADR-002: Deterministic calculations, constrained LLM
Status: accepted.
Decision: Python owns facts and priorities; AI interprets and calls bounded tools. Fallback uses action templates. Alternatives: raw CSV to model (less repeatable, more privacy and arithmetic risk), rules only (reliable but less conversational). Do not claim empirically measured superiority without a real experiment. Consequences: explicit metric definitions, validation and test fixtures; fewer opportunities for invented figures, not a guarantee of zero hallucinations.
