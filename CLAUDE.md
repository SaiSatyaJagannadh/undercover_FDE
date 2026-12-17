# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

The project instructions are in `AGENTS.md`, imported below. Before planning, building, changing or answering questions about the product, read the files in `docs/` that it lists.

@AGENTS.md

## Commands

```bash
uv sync && npm install    # install everything, including the pre-commit hook and Playwright's Chromium
npm run dev               # backend on :8000 and dashboard on :5173
npm run check             # every check: Python, TypeScript, end-to-end
npm run check:python      # ruff format and lint, pyright, pytest
npm run check:ts          # prettier, eslint, tsc, vitest
npm run e2e               # Playwright
npm run format            # ruff format and prettier
npm run seed              # rebuild the database from data/, emptying the scoreboard
uv run -m agent CLM-1001  # the agent works one claim; dispatches and evaluations start from the dashboard
uv run -m backend.score   # compare the agent's decisions with the handlers' (data/evals/)
```

Single tests:

```bash
uv run pytest agent/tests/test_agent.py::test_run --no-cov    # --no-cov, or the 80% threshold fails a partial run
npx vitest run --root dashboard src/App.test.tsx
npx playwright test e2e/queue.spec.ts                         # add -g "title" for one test
```

Always `uv run`, never `python3`. `package.json` scripts must also work on Windows: `uv run` commands or `.mjs` files.

## Architecture

- `backend/` (FastAPI) owns the data and the business rules. Every route is under `/api` and has an `operation_id`, a one-line docstring and no optional inputs.
  - Data lives in SQLite through stdlib `sqlite3` (`backend/db.py`, no ORM), seeded from `data/` when empty. `UNDERCOVER_DB` sets the file (default `undercover.db`); `UNDERCOVER_RESET=1` reseeds on startup.
  - Claim states: `waiting` → `in_progress` → `decided`, or `waiting_for_signoff` when an approval is over $1,000. The limit is enforced in `pay_claim` (403), not in the agent's instructions; a handler's sign-off releases the payment.
  - The agent's instructions are `backend/instructions.md`, served by `get_instructions`, so the dashboard shows exactly what the agent reads.
  - `backend/score.py` scores evaluations from the records; the handlers' decisions are in a table no claim operation reads, so the agent can't reach the answer key.
- `agent/` (LangChain `create_agent` on OpenRouter) is a separate client of the backend: it reaches claims and its instructions only over HTTP, never by importing backend code or reading `data/`. Its entry point is `run(claim_id, thread_id, llm=None)`, which starts the claim and posts each tool call and the final reply as steps. Backend refusals come back to the model as text, not exceptions.
- `dashboard/` (React, Vite) calls the backend through Vite's `/api` proxy (`BACKEND_URL`, default `http://127.0.0.1:8000`). Views switch on the URL hash (`#/claims/CLM-1001`); the claim page polls every 2 seconds while open.
- `e2e/` (Playwright) runs its own backend on :8100 with `UNDERCOVER_DB=e2e.db` and a dashboard on :5174, so it never touches the dev database.
- `data/` is the seed data, described in `data/README.md`. `data/evals/` is the answer key: don't open it unless asked, and never let the agent see it.

Tests never call a model. Agent tests pass a stub model through `llm` and replace `agent.main.backend` with FastAPI's `TestClient`, so no server is needed (see `agent/tests/test_agent.py`).

`MODEL_NAME` overrides the default model, and `OPENROUTER_API_KEY` comes from `.env`.

`docs/STATUS.md` records what is built; check it rather than assuming, since `docs/SPEC.md` describes more than the code may have.
