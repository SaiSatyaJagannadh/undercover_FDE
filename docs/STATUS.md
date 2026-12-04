# Status

The claims pilot from `docs/SPEC.md`, built to `docs/PLAN.md`.

## Built

- `backend/`: FastAPI on SQLite (`backend/db.py`), seeded from `data/` without `data/evals/`. Read routes for the claims queue, a claim, a policy, a customer's claim history, the policy wording, the agent's instructions (`backend/instructions.md`) and the handlers.

## Not built yet

Phases 2 to 6 of `docs/PLAN.md`.

## Running it

```bash
uv sync && npm install
npm run dev           # backend on :8000, dashboard on :5173
npm run check         # every check
```

The database is `undercover.db` at the repo root, or the file in `UNDERCOVER_DB`. It is seeded on first start; set `UNDERCOVER_RESET=1` to reseed it.
