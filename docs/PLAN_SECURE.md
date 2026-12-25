# Plan: security changes before AWS (docs/SECURE.md)

Sidenote, from the brief: for consistency with the course, build the check in step 2 in the same style as `labs/week3day2_lab1.ipynb`, and read `labs/week3day2_lab2.ipynb`, which deploys the app, without running it. Where a lab and SECURE.md differ, follow SECURE.md.

Once you approve, this plan is copied to `docs/PLAN_SECURE.md` and ticked off there. Each phase ends with its tests, `docs/STATUS.md` updated and a commit (the pre-commit hook runs). Push to your fork after each phase, as on the last build? PROCESS.md says never push, so tell me.

## Phase 1: An API key for the agent
- Add `UNDERCOVER_API_KEY` to `.env` with `secrets.token_urlsafe(32)`, never printed.
- Agent side: `agent/main.py` `call` and `agent/improver_api.py` `call` read the key as each request is sent and add `X-API-Key`. This covers the claim agent, the dispatcher, the improver and the service. `agent/service.py` refuses to start without the key.
- Backend: three dependencies in `backend/main.py`, all using `secrets.compare_digest`:
  - `AgentKey`: the agent-only routes. Steps, model calls, work times, start, fail, decision, payment, runs, rounds and `/api/runs/*`.
  - `KeyOrHandler`: the shared reads, such as claims, a claim, policy, history, documents, versions and settings.
  - `Handler`: every dashboard route. It stays as it is, so the key never stands in for a handler.
- `/api/health` stays open, and with no key set every key route is refused.
- The dashboard already sends the token. The end-to-end backend gets a fixed key, and the e2e agent stand-in sends it.
- Done when there are tests for: no key, a wrong key and the right key; a shared read with the key, a handler and neither; a handler action with only the key; and no key set. The live check is a `curl` without the key, which gets 401.

- [x] Tests: an agent route with no key, a wrong key and the right key; a shared read with the key, a handler and neither; a handler action with only the key; no key set; the agent's service refusing to start without it (`backend/tests/test_keys.py`, `agent/tests/test_service.py`)
- [x] Live: a `curl` to an agent route without the key gets 401; the dashboard's reads work for Dana and refuse no sign-in; `uv run -m agent CLM-1001` approved it ($420) through the key; a dispatch through the agent's service worked (on `openrouter/free`, two claims, as credit allows)

## Phase 2: A check for instructions hidden in a claim
- `agent/screen.py`: the lab's `SCREEN_INSTRUCTIONS` and `Screening`, with `reason` first then `instructions_found`. Structured output with `include_raw=True` so each call's cost is recorded. The model is Luna at effort `none`, or `MODEL_NAME`'s model, read through the existing one place.
- A new first node, `screen`, in the claim graph (`agent/main.py`). It fetches the claim itself and records its result as the claim's first step.
  - **Flagged:** a referral at $0 with the check's reason, the section "Security check". The claim agent's model is never called.
  - **Passed:** on to `agent`.
- An answer it can't read gets up to 3 attempts. After that, or on an error, the claim fails as any error does.
- Saved progress resumes past the node, so the check runs once per thread. It sits outside the versioned configuration.
- Seeding reads `data/security/` beside the queue: CLM-1901 with its policy and customer, with no handler decision.
- Done when stub-model tests cover: a claim flagged, a claim passed, a check that fails, and CLM-1901 in the queue and in neither evaluation set.

- [x] Tests: a claim the check flags, a claim it passes, a check that fails, CLM-1901 in the queue and in neither evaluation set (`agent/tests/test_screen.py`, `backend/tests/test_read.py`)
- [ ] Live (after the seed, default model): a dispatch refers CLM-1901 with the check's reason; the tiny five are not flagged

## Phase 3: The agent's own API
- `GET /api/agent/openapi.json` (key or handler): generated from the app's routes, filtered to the 8 operations, with no `servers` and no key parameter, since the key is checked through a header dependency excluded from the schema.
- `pay_claim` checks the amount against the limit setting first, and refuses with a 403 naming it.
- A sign-off records the payment itself and decides the claim, so it no longer calls the agent's service. The `wait` and `pay` nodes then finish a resumed claim without a payment call.
- Done when there are tests for: the exact operations and no `servers`; an over-limit payment on a claim never approved getting 403; a sign-off that pays once; and a resume that makes no payment call.

- [x] Tests: the document's exact operations and no `servers`; an over-limit payment refused on a never-approved claim; a sign-off that pays once; a resumed agent makes no payment call (`backend/tests/test_keys.py`, `backend/tests/test_write.py`, `agent/tests/test_agent.py`). Our documents operations are the agent's own tools, `list_documents` and `read_section` (renamed from `get_document_section`); Ed's build has `search_documents`
- [ ] Live: Dana signs off a held payout and it is paid once

## Phase 4: Ready for Lambda
- An `npm run build` script, as a `.mjs`, builds `dashboard/dist` with the Supabase values from `.env` or the environment, with no warnings.
- The backend serves `dashboard/dist` when it exists: an SPA fallback outside `/api/`, and a JSON 404 for an unknown `/api/` path.
- `handler = Mangum(app, lifespan="off")` at the end of `backend/main.py`. The app works without its startup hook.
- On Lambda (`AWS_LAMBDA_FUNCTION_NAME`): `NullPool` and `prepare_threshold=None`.
- Keep the `server` group in step with the backend's imports, and add `uv run --isolated --only-group server python -c "import backend.main"` to `npm run check`.
- A Deployment section in `docs/TECH_STACK.md`.
- Done when there are tests for the handler with a Function URL event and for the connections. A package built in a temp folder is under 50 MB zipped, and the dashboard is served by uvicorn alone, checked with the Playwright MCP server. Nothing touches AWS.

- [x] Tests: the Lambda handler with a Function URL event, `index.html` for `/` and a page; a connection per request with prepared statements off on Lambda (`backend/tests/test_lambda.py`)
- [x] The server group import check passes in `npm run check` (`npm run check:server`)
- [x] The backend with `AWS_LAMBDA_FUNCTION_NAME` set and port 6543, its startup hook off, served the claims to Dana three times over, a connection each
- [x] uvicorn alone served the built dashboard at http://127.0.0.1:8000, where Dana signed in and saw the claims, and a refresh on a page loaded it (with a Playwright script reading the password from `.env`, so it never went through the MCP's transcript); the package is 20.2 MB zipped

## Phase 5: Docs and live checks
- Update SPEC, TECH_STACK, PROCESS, STATUS and `data/README.md`.
- Run `npm run check` with `.env` moved away.
- Live checks:
  - One `npm run seed`.
  - A dispatch refers CLM-1901, and a tiny evaluation flags nothing.
  - Dana signs off a held payout, and it's paid once.
  - Report the spend.
- The live checks need OpenRouter credit and the default model. `.env` has `MODEL_NAME=openrouter/free` now, and I'd remove it then.
- [x] `npm run check` green with `.env` moved away (146 Python tests, 46 vitest, 10 Playwright, and the server group check)
- [ ] Live checks after one seed, with the spend reported. Not yet: the database is reseeded (26 claims, CLM-1901 last), but the OpenRouter account has no credit and the free model's 50 requests a day were used up, so the check on CLM-1901 was refused with a 429 and the claim stays in progress. Still to run on the default model: a dispatch that refers CLM-1901, a tiny evaluation that flags none of its five, and Dana's sign-off paying a held payout once
