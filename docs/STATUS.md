# Status

The claims pilot from `docs/SPEC.md`, built to `docs/PLAN.md`.

## Built

- `backend/`: FastAPI on SQLite (`backend/db.py`), seeded from `data/` without `data/evals/`. Routes for the claims queue, a claim, a policy, a customer's claim history, the policy wording, the agent's instructions (`backend/instructions.md`) and the handlers.
- The rules: a claim goes `waiting`, `in_progress`, then `decided`, or `waiting_for_signoff` when an approval is over $1,000.00. `pay_claim` refuses such a payment with `403` until a handler signs off, and the sign-off pays it. No real money moves.
- `agent/`: the UnderCover Agent, `create_agent` with six tools that call the API (`get_claim`, `get_policy`, `get_claim_history`, `get_policy_wording`, `record_decision`, `pay_claim`). It reads its instructions from the backend and records each step on the claim. It can't reach `data/` or `data/evals/`.
- `dashboard/`: the claims queue with each claim's status, and each claim in full with its decision, reason, payment and policy, in UnderCover's brand, light and dark. The claim page refreshes every 2 seconds, so the agent's steps appear as it works. An approval over $1,000.00 has a Sign off button with a handler list. Instructions shows the agent's instructions, read only.
- `backend/score.py`: compares the agent's decisions with the handlers' in `data/evals/decisions.json`. A command, not a route, so the agent never sees them.
- `e2e/`: Playwright tests on their own backend (port 8100, database `e2e.db`, reseeded each run) and dashboard (port 5174).

## Where it stands

The agent has decided 10 of the 25 claims, and agrees with the handlers on all 10, decision and payout. The rest wait for OpenRouter's free daily limit to reset; see the open box in Phase 6 of `docs/PLAN.md`.

## Running it

```bash
uv sync && npm install
npm run dev               # backend on :8000, dashboard on :5173
uv run -m agent           # work every waiting claim in queue order, and retry any left in progress
uv run -m agent CLM-1001  # work one claim
uv run -m backend.score   # the agent's decisions beside the handlers'
npm run check             # every check
```

The agent needs the backend running. It uses `openai/gpt-6-luna`, which needs OpenRouter credit; with none, set `MODEL_NAME=openrouter/free` in `.env`. Free models allow 50 requests a day, about 7 claims.

The database is `undercover.db` at the repo root, or the file in `UNDERCOVER_DB`. It is seeded on first start; set `UNDERCOVER_RESET=1` to reseed it.
