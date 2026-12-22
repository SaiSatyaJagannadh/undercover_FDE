# Code standards

1. Keep it simple, do not overcomplicate.
2. Comments only when necessary.
3. Be concise: a short README and no emojis.
4. IMPORTANT: avoid overly defensive code. Handle exceptions only when necessary.
5. Use uv: ALWAYS `uv run`, NEVER `python3`.
6. TypeScript: strict mode, never `any`.
7. The agent has six parts: its tools and harness (`agent/main.py`), the claim agent's graph (`agent/main.py`), its configuration (instructions, model and reasoning effort, in versions the backend serves; version 1's instructions are `backend/instructions/claim.md`), the agent's service (`agent/service.py`), the dispatcher (`agent/dispatcher.py`) and the improver (`agent/improver.py`, its recipe in versions from `backend/instructions/recipe.md`). The dispatcher touches the claim agent only through `work_claim(claim_id, run_id)`, and the improver runs evaluations only through the dispatcher.
8. Code, not a model, decides which claims a run works, keeps track of it and sums it up. Every number a handler sees comes from our records. Code, not the improver, keeps or rolls back a version (`backend/improve.py`).
9. Each client reaches only what it needs. The claim agent's client (`agent/main.py`) never reaches scores, evaluations or the handlers' decisions; the improver has its own client (`agent/improver_api.py`), whose view holds nothing from the held-out set but its scores. The dashboard's Supabase client (`dashboard/src/auth.ts`) only signs handlers in and out and gives their token; everything else goes through the backend's `/api`.
