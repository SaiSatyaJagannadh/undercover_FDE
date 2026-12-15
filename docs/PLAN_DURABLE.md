# Plan: approvals that wait, and work that survives a restart

What `docs/DURABLE.md` asks for, built on the product in `docs/STATUS.md` (the pilot and the harness), in six phases. Each phase ends with every check green and a commit. `docs/PLAN.md` and `docs/PLAN_HARNESS.md` stay as finished plans.

SIDENOTE: For consistency with the course, please read `labs/week2day3.ipynb` and build the solution in the same style as the lab. Where the lab and this brief differ, follow the brief. Include this sidenote in your plan too.

The lab's style, which the build follows:
- a `ClaimState` TypedDict
- plain node functions
- a `StateGraph` with `add_node`, `add_edge` and `add_conditional_edges`
- `ToolNode` for the tools
- `interrupt()` in the node that waits, and `Command(resume=...)` to carry on
- `PostgresSaver` on a psycopg connection with `autocommit=True`, `prepare_threshold=0`, `row_factory=dict_row` and a `search_path` option
- `durability="sync"`

Where the brief differs from the lab, the brief wins:
- the agent still records its own decision with `record_decision`, so there is no separate decide node
- the backend, not the graph, says when a claim needs sign-off
- the schema is `undercover`, not `lab`
- the thread is per attempt, not per claim

## The shape of it

```
npm run dev
  backend   :8000  FastAPI, SQLAlchemy Core ── Supabase (DATABASE_URL) or SQLite (tests, no .env)
  agent     :8002  agent/service.py ── POST /claims/{id}/resume ──► claim graph, in a background thread
  dashboard :5173

handler signs off on the dashboard
  └─► backend: records who and when, claim → in_progress, saves ─► after the response, calls the agent service
         (the sign-off stands if the agent can't be reached)

claim graph (LangGraph, hand-written), checkpointed after every step in Supabase, durability="sync"
  START → agent ⇄ tools ──(no more tool calls)──► check ──┬─ decided, unpaid approval ───────────► pay → END
                                                         ├─ waiting_for_signoff → wait (interrupt) ─► pay → END
                                                         └─ anything else ──────────────────────────────► END
```

### Choices worth reviewing

- **The payout rules move into the backend.** `labs/week2day1_payout.py` becomes `backend/payout.py`, with the approval limit read from `data/company.json`.
  - A new operation, `POST /api/policies/{policy_id}/payout` (`calculate_payout`), takes `benefit`, `lines` and `paid_by_others`. All three are required, since there are no optional inputs. It returns the calculation, the payout and `needs_sign_off`.
  - The claim agent gets a `calculate_payout` tool that calls it.
- **One thread per attempt:** `CLM-1003-1`, `CLM-1003-2`, and so on.
  - A claim stopped partway is still `in_progress` with the same attempt count. The agent finds the same thread and carries on from its last checkpoint, and the stop isn't counted as an attempt.
  - A claim that fails with an error goes back to `waiting`, as today. When it's started again, the attempt count goes up, so it gets a fresh thread and starts afresh.
  - The Langfuse session is named after the thread, `CLM-1003-1`, so it carries both the claim and the thread. The work before and after a sign-off lands in one session.
- **Paying is a graph step, not a tool.** `pay_claim` leaves the agent's tools, and the instructions change to match.
  - After the agent stops calling tools, a `check` node reads the claim from the backend.
  - An approval with status `decided` goes to `pay`.
  - `waiting_for_signoff` goes to `wait`, which calls `interrupt()`. On resume, it goes to `pay`.
  - The graph never compares a payout with $1,000. `pay_claim` still refuses an unsigned payout over the limit with a 403, whatever calls it.
- **What the middleware did, the nodes now do:**
  - The `agent` and `tools` nodes post each step to the claim.
  - Tool refusals come back to the model as text, since the tools return "Refused (...)" as now.
  - The `agent` node raises after 30 model calls, counted in the state.
  - Provider errors are retried by `ChatOpenAI(max_retries=3)`.
- **Nothing happens twice:**
  - The same decision recorded again on a decided claim (same decision and payout) returns the claim; a different one is still refused with a 409.
  - A payment of the paid amount on a paid claim returns the claim.
  - Both operations now return the claim.
- **Sign-off no longer pays.** It records `signed_off_by` and `signed_off_at` and sets the claim to `in_progress`, so the claim shows as in progress between the sign-off and the payment. Then a FastAPI background task posts to `UNDERCOVER_AGENT` (default `http://127.0.0.1:8002`) with a short timeout. That runs after the commit and the response, and a connection error is logged and ignored.
- **Starting a run no longer fails claims left in progress.** It lists them, and they're resumed first, with the same thread and attempt.
  - The queue runner resumes, in order, claims stopped partway and approvals signed off but unpaid (`in_progress` with a decision and no payment). Then it hands over to the queue agent as now. These resumes don't count against the cap.
- **The database layer** uses SQLAlchemy Core with `text()` queries written once, using named parameters.
  - **SQLite:** when `DATABASE_URL` isn't set, as in tests.
  - **Postgres:** `postgresql+psycopg` with `pool_size=4, max_overflow=0` and `options=-c search_path=undercover`. The schema is created if missing.
  - `RETURNING` replaces `lastrowid`.
  - Reseeding with `UNDERCOVER_RESET=1` drops and recreates our tables, on either database. The checkpointer's tables are left alone, because thread names restart from attempt 1 only after a reseed. So a reseed also deletes the checkpoints of every thread for our claims.
- **Connections:** at most 4 per process.
  - The backend's pool has 4.
  - The agent's checkpointer uses a `psycopg_pool.ConnectionPool(max_size=4)`.
  - The agent service and a CLI run are separate processes, so with the backend that's at most 12 at once.
  - The `uvicorn --reload` watcher process never connects.
- **`.env` is read only where the brief says:** by `npm run dev` (`uvicorn --env-file .env` for the backend and the agent service) and by `uv run -m agent`.
  - `agent/main.py` stops calling `load_dotenv` on import, so tests never see `DATABASE_URL` or the Langfuse keys.
  - An autouse fixture also removes them, so `npm run check` passes with `.env` in place or moved away.
  - Without `DATABASE_URL`, the agent uses LangGraph's `InMemorySaver`. That's what the tests use, and it's not durable.
- **Langfuse** traces each claim with `langfuse.langchain.CallbackHandler`, as in `labs/week2day1.ipynb`, passing `langfuse_session_id` (the thread) in the config's metadata. It's only switched on when the Langfuse keys are set.
- **The queue agent stays on `create_agent`,** with `ModelRetryMiddleware` as now.
- **Windows:**
  - `npm run dev` gains `dev:agent`, a `uv run -m uvicorn agent.service:app --port 8002` command.
  - The end-to-end stand-in for the agent service is an `.mjs` file.
  - Everything stays synchronous, as the brief asks.

### Something to fix before Phase 3

The brief says the Supabase MCP server is read-only. Yours isn't: the URL in `.mcp.json` has no `read_only=true`, and it turns on database and branching tools. Before Phase 3, re-add it as the lab prints it:

```
claude mcp remove supabase -s project
claude mcp add --scope project --transport http supabase "https://mcp.supabase.com/mcp?project_ref=qwomxqtoxhqqjjnzodnf&read_only=true"
```

Then authenticate again with `/mcp`. I'll only use it for reading, either way.

### The API changes

| Method and path | `operation_id` | Change |
|---|---|---|
| `POST /api/policies/{policy_id}/payout` | `calculate_payout` | New. The payout rules from `backend/payout.py` |
| `POST /api/claims/{claim_id}/decision` | `record_decision` | Repeating the recorded decision returns the claim |
| `POST /api/claims/{claim_id}/payment` | `pay_claim` | A repeat returns the claim. Over the limit, needs a sign-off on record |
| `POST /api/claims/{claim_id}/sign-off` | `sign_off_claim` | Records who and when, sets `in_progress`, tells the agent service. No longer pays |
| `POST /api/runs` | `start_run` | Lists claims left in progress to resume instead of failing them |
| agent service `POST /claims/{claim_id}/resume` | `resume_claim` | New. Carries on a signed-off claim in the background |

## Phase 1: the payout rules in the backend

Build `backend/payout.py` from `labs/week2day1_payout.py`, with the limit from `data/company.json`. Add the `calculate_payout` operation, and a `calculate_payout` tool for the claim agent, still on `create_agent`. Update `backend/instructions/claim.md` to use it for every approval.

- [x] `backend/tests/test_payout.py` checks:
  - the lab's examples (the suitcase and T-shirts on POL-2201 pay $24.97)
  - Electronics Plus
  - paid by others and the deductible
  - the benefit maximum
  - `needs_sign_off` above the limit in `company.json`
  - a 404 for an unknown policy and a 422 for a bad benefit
- [x] An agent test on a stub model calls `calculate_payout`, then records the payout it returned.
- [x] `uv run pytest -q` and `npm run check:python` are green.

## Phase 2: tracing in Langfuse, and `.env` kept out of tests

Add the `CallbackHandler` with `langfuse_session_id` set to the thread. Load `.env` only in `agent/__main__.py`. Add the autouse fixture that removes `DATABASE_URL` and the `LANGFUSE_*` keys.

- [x] A test shows a claim's config carries the Langfuse handler and the session id when the keys are set, and has no handler when they aren't.
- [x] `npm run check` is green with `.env` renamed to `.env.away`.
- [x] (Checked in the Phase 6 live run, on Supabase.) A live run of one claim shows one Langfuse session named after its thread, `CLM-1003-1`, checked through Langfuse's v2 observations API. The session is set with `propagate_attributes(session_id=...)` around the graph's run, since the metadata key alone left the graph's traces without a session.

## Phase 3: our records on Supabase

Rewrite `backend/db.py` and `backend/main.py` on SQLAlchemy Core. Choose Postgres or SQLite by `DATABASE_URL`, with the `undercover` schema, a pool of 4, and reseeding on both. Run `uv sync` first: `sqlalchemy` is in `pyproject.toml` but not installed yet.

- [x] Every existing backend test passes on SQLite (the three that write to the database directly now use SQLAlchemy's `text()`) with no network.
- [x] `UNDERCOVER_RESET=1 uv run --env-file .env -m uvicorn backend.main:app` reseeds Supabase.
  - The Supabase MCP server's `list_tables` shows our 8 tables in the `undercover` schema.
  - `SELECT count(*) FROM undercover.claims` matches `data/claims.json`.
- [x] `GET /api/claims` against Supabase returns the same queue as on SQLite.
- [x] (Checked in the Phase 6 live run.) `npm run dev` passes `.env` to the backend, and the dashboard shows the queue from Supabase.

## Phase 4: the backend's rules for pausing and repeats

Make repeats of a decision or payment idempotent. Change sign-off so it records who and when and doesn't pay. Notify the agent service in a background task. Stop `start_run` from failing claims left in progress. Require a sign-off on record before paying over the limit.

- [x] Tests:
  - the same decision twice returns the claim, and a different one is a 409
  - a repeated payment returns the claim, and the claim is paid once
  - a payment over the limit without a sign-off is a 403, even when the claim is `in_progress`
  - a sign-off sets `in_progress`, records the handler and the time, doesn't pay, and posts to the agent service
  - a sign-off still stands with a 200 when the agent service can't be reached
  - `start_run` lists in-progress claims without counting an attempt
- [x] The dashboard's tests are updated for a sign-off that returns `in_progress`, and the claim page shows "In progress" until it's paid. `npm run check:ts` is green.

## Phase 5: the claim agent as a LangGraph graph, saved after every step

Write `agent/graph.py` in the lab's style:
- `ClaimState`, with messages, the claim id, the model calls and who signed off
- the nodes `agent`, `tools`, `check`, `wait` and `pay`
- the edges as in the shape above

Then:
- Compile with `PostgresSaver` on a pool of 4 (`setup()` once) when `DATABASE_URL` is set, otherwise `InMemorySaver`, and run with `durability="sync"`.
- `work_claim` starts a waiting claim on thread `{claim_id}-{attempts}`, or carries on an in-progress one on the same thread. Before the first run of a thread it posts `Command(resume=...)` when the claim is signed off.
- An error still fails the claim through `fail_claim`.
- The queue runner resumes stopped and signed-off claims before the queue agent starts.
- Drop `pay_claim` from the tools and update the claim instructions.

- [x] Tests on a stub model with a shared `InMemorySaver`:
  - **under the limit:** decided and paid once by the `pay` node
  - **over the limit:** the graph stops at `wait`, keeping its state, and the claim is `waiting_for_signoff` and unpaid
  - **sign-off:** a resume pays the claim once, with the handler and the time recorded
  - **stopped partway:** a claim stopped after its first steps (simulated by an exception raised from the stub after two tool calls, with the checkpoint kept) carries on with the same thread. The attempts are unchanged, there's one decision, and the steps already done aren't repeated.
  - **error:** a claim that fails with an error starts afresh on thread `-2`
  - **31 model calls:** the claim fails with a clear message
- [x] The queue tests still pass, and a run resumes a stopped claim before new ones without it counting against the cap.
- [x] `npm run check:python` is green, with coverage at 80% or more.

## Phase 6: the agent's service, the end-to-end test, a live run and the docs

Build `agent/service.py`, a small FastAPI app with one operation, `resume_claim`, which carries on a claim in a background thread. Add `dev:agent` to `npm run dev`. Add `e2e/agent-standin.mjs`, a Node HTTP server on port 8003 that records the calls it gets and lists them on `GET /calls`, as a Playwright `webServer`. Point the e2e backend at it with `UNDERCOVER_AGENT=http://127.0.0.1:8003`.

- [x] `e2e/signoff.spec.ts`: a sign-off on the dashboard shows the claim as in progress, and the stand-in on 8003 received `POST /claims/CLM-1002/resume`. A Python test covers the service itself on a stub model: resuming and paying.
- [x] `npm run check` is green with `.env` moved out of the way.

The live run, after reseeding Supabase, on the default model:
- [x] `uv run -m agent --cap 5` works five claims. A claim over the limit waits for sign-off.
- [x] Signed off on the dashboard through the Playwright MCP server, it shows as paid within five seconds, with the handler and the time.
- [x] A run killed (Ctrl-C) after a claim's first steps carries on the next time on the same thread, with the attempts unchanged and one decision.
- [x] During the run, the Supabase MCP server shows 12 or fewer connections: `SELECT count(*) FROM pg_stat_activity WHERE usename = 'postgres'`.
- [x] Through Langfuse's API, the held claim's session has traces from before and after the sign-off.

The docs:
- [x] `docs/SPEC.md`: the section on how the agent works the queue is updated (pausing for sign-off, carrying on after a restart), and its Rules are left alone.
- [x] `docs/TECH_STACK.md`: Supabase with SQLAlchemy Core, LangGraph for the claim agent, the agent service and Langfuse.
- [x] `docs/PROCESS.md`: `npm run dev` starts the agent service too.
- [x] `docs/STATUS.md`: everything above, with the new commands and settings (`DATABASE_URL`, `UNDERCOVER_AGENT`, the Langfuse keys).
