# Plan: the claims pilot

What `docs/SPEC.md` asks for, built on the skeleton in `docs/STATUS.md`, in six phases. Each phase ends with every check green and a commit.

## The shape of it

```
dashboard (React)  ──►  backend (FastAPI + SQLite)  ◄──  agent (create_agent on OpenRouter)
   handlers' screens      owns the data and the rules       works one claim at a time over HTTP
```

- **The backend owns the rules.** The $1,000 sign-off limit is enforced in the payment route, not in the agent's instructions, so the payment is blocked even if the agent tries to pay. The agent's instructions are stored in the backend, so the dashboard shows exactly what the agent reads.
- **The agent is just another client.** It has no access to `data/` or the database, only to the API, so it can't reach `data/evals/`. A test checks that no file in `agent/` refers to `evals`, and that no route serves it.
- **The agent works out the payout; the backend records it.** The spec makes the payout the agent's job. The backend checks only that it is consistent: 0 for a decline or referral, and a payment must match the approved amount.

### Claim states

`waiting` → `in_progress` → `decided`, or `waiting_for_signoff` → `decided` once a handler signs off.

- An approval of $1,000.00 or less is `decided` and the agent pays it.
- An approval over $1,000.00 goes to `waiting_for_signoff`. A payment attempt gets `403`. The handler's sign-off releases the payment.
- A decline or referral is `decided` with no payment.

The seed data marks every claim `open`, which the backend loads as `waiting`.

### Choices worth reviewing

- **SQLite through the standard library's `sqlite3`**, no ORM. The pilot has six small tables and the queries are simple. The database file path comes from `UNDERCOVER_DB`, default `undercover.db` at the repo root (already in `.gitignore`). The backend seeds it from `data/` on startup when it is empty, and always when `UNDERCOVER_RESET=1`.
- **Steps are posted by the agent's runner, not by the model.** `run()` streams the agent's updates and posts one step per tool call and per final reply. The model can't forget to report what it did.
- **No router library on the dashboard.** Three views (queue, claim, instructions) switch on the URL hash, such as `#/claims/CLM-1001`. Links work and Playwright can open a claim directly.
- **Live steps by polling.** The claim page refetches every 2 seconds while it is open. (Changed during the build: the agent still adds steps and pays after the claim turns `decided`, so polling only while `in_progress` left the page stale.) That's enough for a pilot; server-sent events can come later.
- **Sign-off picks a handler from a list,** because the spec says no sign-in. The backend checks the handler exists and `can_approve_over_limit`.
- **End-to-end tests get their own database and ports** (backend 8100, dashboard 5174, `UNDERCOVER_RESET=1`), so they never touch the database you use with `npm run dev`. The dashboard's Vite proxy reads the backend address from `BACKEND_URL`, default `http://127.0.0.1:8000`.

### The API

Every operation has an `operation_id`, a one-line docstring and no optional inputs.

| Method and path | `operation_id` | Used by |
|---|---|---|
| `GET /api/claims` | `list_claims` | dashboard, agent CLI |
| `GET /api/claims/{claim_id}` | `get_claim` | dashboard, agent |
| `GET /api/policies/{policy_id}` | `get_policy` | dashboard, agent |
| `GET /api/customers/{customer_id}/claim-history` | `get_claim_history` | agent (previous claims only, no contact details) |
| `GET /api/policy-wording` | `get_policy_wording` | agent |
| `GET /api/instructions` | `get_instructions` | dashboard, agent |
| `GET /api/handlers` | `list_handlers` | dashboard |
| `POST /api/claims/{claim_id}/start` | `start_claim` | agent runner |
| `POST /api/claims/{claim_id}/steps` | `record_step` | agent runner |
| `POST /api/claims/{claim_id}/decision` | `record_decision` | agent: decision, payout, reason, policy section |
| `POST /api/claims/{claim_id}/payment` | `pay_claim` | agent: the amount |
| `POST /api/claims/{claim_id}/sign-off` | `sign_off_claim` | dashboard: the handler id |

The agent's tools are `get_claim`, `get_policy`, `get_claim_history`, `get_policy_wording`, `record_decision` and `pay_claim`. Its instructions come from `get_instructions`. It doesn't get the claims manual, per "Not for now".

---

## Phase 1: Backend data and read routes

Load UnderCover's records into SQLite and serve them read only.

- `backend/db.py`: the schema (claims, policies, customers, handlers, decisions, steps; nested fields as JSON text), `connect()` and `seed()` from `data/`, leaving out `data/evals/` and `data/security/`.
- `backend/instructions.md`: the agent's instructions, covering the decision rules from the spec (approve, decline, refer), the payout steps from section 10 of the wording, a reason of two or three sentences naming the section, and paying after an approval.
- `backend/main.py`: the six read routes, plus `list_handlers`; `404` for an unknown id.

Success criteria:

- [x] `uv run pytest backend --no-cov` passes, with tests for each route, the 404s and the seed (25 claims, all `waiting`)
- [x] A test checks that no route's response contains anything from `data/evals/`
- [x] With `npm run dev:backend` running, `curl localhost:8000/api/claims` returns 25 claims, `CLM-1001` first, all `waiting`
- [x] `curl localhost:8000/api/customers/CUS-3001/claim-history` returns `CLM-0412` and no email or phone
- [x] `curl localhost:8000/openapi.json` shows an `operation_id` and docstring on every route
- [x] `npm run check:python` passes

## Phase 2: Decisions, payments and sign-off

The write routes and the rules.

- `start_claim`, `record_step`, `record_decision`, `pay_claim` and `sign_off_claim`, with the state changes above.
- `record_decision` rejects a nonzero payout on a decline or referral (`422`) and a decision on a claim that isn't `in_progress` (`409`).
- `pay_claim` returns `409` unless the claim is approved and the amount matches the approved payout, `403` while it waits for sign-off, and `409` if it is already paid.
- `sign_off_claim` returns `404` for an unknown handler and `403` for one who can't approve over the limit, records who signed off and when, and pays the approved amount.

Success criteria:

- [x] Tests cover each state change and each refusal above
- [x] A test approves $1,250.00, tries to pay it and gets `403`, signs off as `HND-01`, and finds the claim `decided` and paid $1,250.00
- [x] A test approves $420.00, pays it and finds the claim `decided` and paid
- [x] `npm run check:python` passes with coverage of 80% or more

## Phase 3: The UnderCover Agent

The agent decides claims through the API.

- `agent/main.py`: the six tools as thin HTTP calls, the instructions fetched from the backend, and `run(claim_id, thread_id)`. It calls `start_claim`, streams the agent and posts each tool call and the final reply as steps.
- `agent/__main__.py`: `uv run -m agent` works every `waiting` claim in queue order; `uv run -m agent CLM-1001` works one claim. Each prints the decision and payout.
- If the run ends without a decision, the claim stays `in_progress`, and the command says so.

Success criteria:

- [x] Tests with a stub model (no model calls) decide a claim end to end against `TestClient`: the steps are recorded, and an approval is paid or held for sign-off as the rules say
- [x] A test checks that no file in `agent/` mentions `evals`
- [x] With the backend running, `uv run -m agent CLM-1001` decides `CLM-1001` with a real model, prints the decision, payout and reason, and `GET /api/claims/CLM-1001` shows the steps (one real model run, a few cents, or free with `MODEL_NAME=openrouter/free`)
- [x] `npm run check:python` passes

## Phase 4: The dashboard queue and claim view

The handlers' screens, in UnderCover's brand.

- The fonts and colors from `docs/BRAND.md`, light and dark from the system setting.
- The queue: every claim with its id, summary, type, amount claimed, status and payout. Status labels use Sea Green, Marigold, Coral and Cerulean.
- A claim in full: the story, items, documents, the policy, and the decision with its reason, policy section and payment.

Success criteria:

- [x] vitest tests render the queue and a claim from stubbed `fetch` responses
- [x] In the browser with the Playwright MCP server, with `npm run dev`: the queue shows 25 claims and their statuses, and clicking `CLM-1001` opens it with its story and documents, in both light and dark mode
- [x] `npm run check:ts` passes with coverage of 80% or more

## Phase 5: Live steps, sign-off and instructions

The rest of what the team needs to see.

- The claim view polls every 2 seconds while it is open and lists the steps as they arrive.
- A claim waiting for sign-off shows the approved payout, a handler list and a Sign off button.
- An Instructions view shows the agent's instructions, read only.
- `playwright.config.ts` and `dashboard/vite.config.ts` set up the separate end-to-end backend described above.
- End-to-end tests: the queue loads, a claim opens, and an over-limit approval made through the API is signed off on the dashboard and shows as decided and paid.

Success criteria:

- [x] vitest tests cover the steps list, sign-off and the instructions view
- [x] `npm run e2e` passes, and running it twice in a row also passes, which shows the database resets
- [x] With the Playwright MCP server: start `uv run -m agent CLM-1001` and watch steps appear on the claim page while it works, then open Instructions and find the text from `backend/instructions.md`

## Phase 6: Work the queue and check against the handlers

Run the whole queue and see how the agent compares.

- `backend/score.py` (`uv run -m backend.score`): reads the decisions from the database and the handlers' decisions from `data/evals/decisions.json`, and prints, for each claim, the agent's decision and payout beside the handler's, then the totals. It is a command, not a route, so the agent still can't see the answer key.
- `docs/STATUS.md`: what's built, and how to run the dashboard, the agent and the scoring.

Success criteria:

- [x] A test scores a small sample against stubbed decisions
- [ ] `uv run -m agent` works the whole queue with a real model, and the dashboard shows every claim `decided` or `waiting_for_signoff`. Not yet: on `openrouter/free` the run stopped after 11 claims at OpenRouter's limit of 50 free requests a day. Run `uv run -m agent` again once the limit resets, or with credit; it picks up where it stopped
- [x] `uv run -m backend.score` prints the agreement with the handlers' decisions, reported here without changing the instructions to fit the answer key. Result so far: the agent agrees on all 10 claims it has decided (CLM-1001 to CLM-1011, except CLM-1003), decision and payout
- [x] `npm run check` passes
- [x] `docs/STATUS.md` lists `npm run dev`, `uv run -m agent`, `uv run -m agent CLM-1001` and `uv run -m backend.score`

## Not in the pilot

From the spec's "Not for now": the claims manual, sign-in, real payments and messages to customers. The agent therefore won't apply the manual's rules, such as the third claim in 12 months; expect those claims to differ from the handlers' decisions.
