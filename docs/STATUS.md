# Status

The claims pilot from `docs/SPEC.md`, built to `docs/PLAN.md`.

## Built

- `backend/`: FastAPI on SQLite (`backend/db.py`), seeded from `data/` without `data/evals/`. Read routes for the claims queue, a claim, a policy, a customer's claim history, the policy wording, the agent's instructions (`backend/instructions.md`) and the handlers.
- The rules: a claim goes `waiting`, `in_progress`, then `decided`, or `waiting_for_signoff` when an approval is over $1,000.00. `pay_claim` refuses such a payment with `403` until a handler signs off, and the sign-off pays it. No real money moves.
- `agent/`: the UnderCover Agent, `create_agent` with six tools that call the API (`get_claim`, `get_policy`, `get_claim_history`, `get_policy_wording`, `record_decision`, `pay_claim`). It reads its instructions from the backend and records each step on the claim. It can't reach `data/` or `data/evals/`.
- `dashboard/`: the claims queue with each claim's status, and each claim in full with its decision, reason, payment and policy, in UnderCover's brand, light and dark. The claim page refreshes every 2 seconds, so the agent's steps appear as it works. An approval over $1,000.00 has a Sign off button with a handler list. Instructions shows the agent's instructions, read only.
- `e2e/`: Playwright tests on their own backend (port 8100, database `e2e.db`, reseeded each run) and dashboard (port 5174).

## Not built yet

Phase 6 of `docs/PLAN.md`.

## Running it

```bash
uv sync && npm install
npm run dev           # backend on :8000, dashboard on :5173
npm run check         # every check
uv run -m agent           # work every waiting claim in queue order (backend must be running)
uv run -m agent CLM-1001  # work one claim
```

The database is `undercover.db` at the repo root, or the file in `UNDERCOVER_DB`. It is seeded on first start; set `UNDERCOVER_RESET=1` to reseed it.

The agent uses `openai/gpt-6-luna`, which needs OpenRouter credit. With none, set `MODEL_NAME=openrouter/free` in `.env`.
