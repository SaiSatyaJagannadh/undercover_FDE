# Process

`uv sync` and `npm install` at the repo root install everything, including a git pre-commit hook. `npm run dev` starts the backend, the agent (an AgentCore app on :8080), the Copilot (an AgentCore app on :8081), the context layer (`uv run -m context`, on :8006) and the dashboard, with the settings in `.env`. `npm run seed` rebuilds the database from `data/`, emptying the scoreboard. The tests never read `.env`.

Live trials with the real model are dispatches, evaluations and improvement rounds started from the dashboard, signed in, after one `npm run seed`. `.env` needs `UNDERCOVER_API_KEY` (at least 32 characters, such as `secrets.token_urlsafe(32)`): the agent refuses every request without it. `uv run --env-file .env --isolated --only-group runtime python -m runtime.main` runs the agent as Runtime does, on :8080, for its health check (`{"operation": "health"}` at `/invocations`), and `python -m runtime.copilot` the same way runs the Copilot. `npm run build` builds the dashboard into `dashboard/dist`, which the backend then serves at `/`. A tiny evaluation (five claims) is the cheapest check of the agent's quality; a round spends at most its spending limit.

`npm run check` runs every check:

- Python: ruff (lint and format), pyright, and pytest with 80% coverage
- TypeScript: ESLint, Prettier, tsc, and vitest with 80% coverage
- Playwright end-to-end tests

The pre-commit hook runs the format, lint, type and unit test checks on every commit.

## Planning

When asked to plan, as in "Please plan the pilot", write the plan to `docs/PLAN.md` and write no code.

- Split the work into phases, usually 5 or 6, each building on the last.
- Give each phase detailed success criteria that you can verify yourself: tests that pass, commands and their output, API calls and their responses, and pages you check in the browser with the Playwright MCP server. Write each one as a checkbox.
- Then stop and wait until you are asked to implement the plan.

## Implementing

When asked to implement the plan, as in "Please implement the plan for the pilot", build every phase in order without stopping. For each phase:

1. Build it, with tests.
2. Check every success criterion and fix whatever fails.
3. Tick off its criteria in `docs/PLAN.md` and update `docs/STATUS.md`.
4. Commit. The pre-commit hook runs the checks; if it fails, fix the problem and commit again.

When the last phase is done, run `npm run check` and report the results.

## Rules

- Add tests with each change. Tests never call a model, the judge, the security check, Supabase Auth, AWS, the Gateway or AgentCore Memory; use stubs and stand-ins (a stand-in Copilot in `e2e/copilot-standin.ts`, a stand-in Gateway in `agent/tests/test_routes.py`, a stand-in memory in `agent/tests/test_memory.py`, the context layer in-process). A test that records an approval works out a matching calculation first, with its suite's helper (`signins.py`, `e2e/fixtures.ts`, `agent/tests/conftest.py`). The tests use their own API key (`signins.py`, and `E2E_API_KEY` in `playwright.config.ts`).
- Outside a plan, commit each change once you have checked it.
- Run `npm run check` before you hand work over.
- Never use `git commit --no-verify`.
- Never lower a threshold, turn off a rule or exclude a file to get a green run. If a rule looks wrong, stop and ask.
- Keep `docs/STATUS.md` up to date.
- Never push.
- Don't open `data/evals/` unless you're asked to.
- Everything must work on Windows: write `package.json` scripts as `uv run` commands or `.mjs` files.
