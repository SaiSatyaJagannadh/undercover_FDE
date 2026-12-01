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
```

Single tests:

```bash
uv run pytest agent/tests/test_agent.py::test_run --no-cov    # --no-cov, or the 80% threshold fails a partial run
npx vitest run --root dashboard src/App.test.tsx
npx playwright test e2e/health.spec.ts                        # add -g "title" for one test
```

Always `uv run`, never `python3`. `package.json` scripts must also work on Windows: `uv run` commands or `.mjs` files.

## Architecture

- `backend/` (FastAPI) owns the data and the business rules. Every route is under `/api` and has an `operation_id`, a one-line docstring and no optional inputs.
- `agent/` (LangChain `create_agent` on OpenRouter) is a separate client of the backend: it reaches claims and its instructions only over HTTP, never by importing backend code or reading `data/`. Its entry point is `run(claim_id, thread_id, llm=None)`.
- `dashboard/` (React, Vite) calls the backend through Vite's `/api` proxy.
- `data/` is the seed data, described in `data/README.md`. `data/evals/` is the answer key: don't open it unless asked, and never let the agent see it.

Tests never call a model. Agent tests pass a stub model through `llm` and replace `agent.main.backend` with FastAPI's `TestClient`, so no server is needed (see `agent/tests/test_agent.py`).

`MODEL_NAME` overrides the default model, and `OPENROUTER_API_KEY` comes from `.env`.

`docs/STATUS.md` records what is built; check it rather than assuming, since `docs/SPEC.md` describes more than the code may have.
