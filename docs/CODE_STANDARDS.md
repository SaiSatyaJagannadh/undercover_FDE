# Code standards

1. Keep it simple, do not overcomplicate.
2. Comments only when necessary.
3. Be concise: a short README and no emojis.
4. IMPORTANT: avoid overly defensive code. Handle exceptions only when necessary.
5. Use uv: ALWAYS `uv run`, NEVER `python3`.
6. TypeScript: strict mode, never `any`.
7. The agent has five parts: its tools and harness (`agent/main.py`), the claim agent's graph (`agent/main.py`), its instructions (`backend/instructions/claim.md`, served by the backend), the agent's service (`agent/service.py`) and the dispatcher (`agent/dispatcher.py`). The dispatcher touches the claim agent only through `work_claim(claim_id, run_id)`.
8. Code, not a model, decides which claims a run works, keeps track of it and sums it up. Every number a handler sees comes from our records.
