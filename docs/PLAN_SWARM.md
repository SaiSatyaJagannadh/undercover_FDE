# Plan: a swarm of claim agents and a scoreboard

The brief is `docs/SWARM.md`.

SIDENOTE: For consistency with the course, please read `labs/week2day4.ipynb` and build the dispatcher in the same style as the lab. Where the lab and this brief differ, follow the brief. Include this sidenote in your plan too.

## The approach

The dispatcher is the lab's graph, in `agent/dispatcher.py`:

- **State:** `Dispatch`, with `run_id`, `claims` and `results` (reduced by `operator.add`).
- **`list_claims`:** asks the backend for the run's claims.
- **`fan_out`:** returns one `Send("work_claim", ...)` for each claim.
- **`work_claim`:** has a `RetryPolicy` and an `error_handler`. The graph runs with `max_concurrency` set to N.

Where the lab and the brief differ, I follow the brief:

- **Each claim keeps its own thread.** The dispatcher never collects the claims onto one thread, and saves no progress of its own.
- **The summary and the scores come from the backend's records,** not from the graph's `results`.
- **Cost:** read from OpenRouter's `usage.cost` on each reply, as in the lab's `work_claim`. The claim graph's model node records it through the backend.

The claim agent changes in one place only. `work_claim(claim_id, run_id)` in `agent/main.py` gains the run's id and becomes the one function the dispatcher calls. It:

- records the agent's working time around each `invoke`, so a wait for sign-off is never counted
- lets `ModelRateLimitError` and `ModelTimeoutError` through without failing the claim, so the `RetryPolicy` carries it on from its last saved step
- keeps a set of the claims this process is working, so a dispatch skips a claim the service is resuming after a sign-off

The backend owns the records:

| Table | What it holds |
|---|---|
| `agent_runs` | each dispatch or evaluation: kind, N, set, tiny, model, reasoning effort, status (running, finished or stopped), started and finished |
| `run_claims` | each run's claims, in order |
| `model_calls` | tokens and cost of each model call, with its claim and run |
| `work_spans` | the seconds the agent worked on a claim, with its run |
| `eval_claims` | both labelled sets' claims, kept out of the queue |
| `handler_decisions` | the handlers' decisions, read only by the scoring |

- **Table names:** I name the runs table `agent_runs`, not `runs`, so an existing database with the old `runs` table still starts. Reseeding drops the old `runs` and `todos` tables.
- **Evaluation copies:** each copy is a row in `claims` with a new id, such as `CLM-1001-E7`, written into its record too, and with `evaluation_id` set. The queue and dispatches list only rows without `evaluation_id`.

The agent's service holds a lock, so only one run goes at a time. The dashboard reaches it only through `backend/agent_service.py`:

- `POST /api/dispatches` and `POST /api/evaluations` call the service with N, and the set for an evaluation.
- The service answers at once, or with a 409 while a run is going, then creates the run through the backend and works it in the background.
- If the service can't be reached, the backend answers 503: "The agent's service isn't running".

I add `npm run seed` to reseed everything, since the brief expects it and the repo has no such command yet. Our `docs/CODE_STANDARDS.md` has six rules, not the thirteen the brief names, so I'll add rules for the agent's five parts and for how runs work, in place of rules 10 and 13.

## Phase 1: the default model, and cost and time for every claim

Build:

- **Default model:** `openai/gpt-6-luna` with low reasoning effort. `MODEL_NAME` chooses another model, which runs with no reasoning effort set. `model_settings()` returns the name and the effort ("none" with `MODEL_NAME`).
- **Tables:** `model_calls` and `work_spans`, with the backend operations `record_model_call` (`POST /api/claims/{id}/model-calls`, with run id, input tokens, output tokens and cost) and `record_work` (`POST /api/claims/{id}/work`, with run id, started_at and seconds). The run id may be null but is always sent.
- **The model node** records each reply's tokens (`usage_metadata`) and cost (`response_metadata["token_usage"]["cost"]`). The run's id comes from the config, not the saved state, so a claim carried on in a later dispatch counts there.
- **`work_claim(claim_id, run_id)`** times each `invoke` and records the span.
- **Langfuse:** the trace is tagged `run-{id}` through `langfuse_tags` and `propagate_attributes(tags=...)`.

Criteria:

- [x] A stub-model test of a claim whose replies carry token usage and a cost: the claim's `model_calls` match them, with the run id it was worked under.
- [x] A test of a claim held for sign-off, then signed off: two work spans, and neither includes the time between the pause and the resume (the test waits between them).
- [x] `model()` uses `openai/gpt-6-luna` with `reasoning_effort="low"` by default; with `MODEL_NAME`, the named model with no effort. `model_settings()` gives "none".
- [x] With the Langfuse keys set (patched in a test), the config's metadata carries `langfuse_tags` with the run's tag.
- [x] `npm run check:python` is green.

## Phase 2: the dispatcher in place of the queue agent

Build:

- **Backend operations:**
  - `create_dispatch` (`POST /api/runs/dispatches`, with N, model and effort): lists every claim in progress and every waiting claim, oldest submitted first, and records them in `run_claims`.
  - `get_run` (`GET /api/runs/{id}`): the run with its claims and their statuses.
  - `finish_run` (`POST /api/runs/{id}/finish`).
  - `stop_runs` (`POST /api/runs/stop`): marks every running run as stopped.
- **`agent/dispatcher.py`:** `list_claims`, then `fan_out` with one `Send` per claim, then `work_claim`.
  - The worker calls `main.work_claim(claim_id, run_id)`. If the claim failed and went back to the queue, it calls it once more.
  - `RetryPolicy(retry_on=(ModelRateLimitError, ModelTimeoutError))` with short waits. The `error_handler` records the claim as still in progress, so the dispatch goes on.
  - `dispatch(n)` creates the run, invokes with `max_concurrency=n` and finishes the run.
- **The checkpointer:** one `PostgresSaver` for each claim run, on the process's shared pool (at most 4 connections, waiting up to 5 minutes for one). The backend's pool also waits rather than fails.
- **What goes:**
  - `agent/queue.py`, `backend/instructions/queue.md`, `write_todos` and the `todos` table, the old `start_run` and its 15-minute rule
  - `ModelRetryMiddleware` and the `--cap` option
  - `uv run -m agent` without a claim id, which now says to start a dispatch from the dashboard
  - `get_instructions` returns only the claim agent's instructions
- **Seeding:** reset drops the old `runs` and `todos` tables.

Criteria:

- [x] A test with a stub claim agent that records how many claims are worked at once: never more than N, with N=2 over 6 claims, and every claim worked.
- [x] A test where a claim's model raises `ModelRateLimitError` once: it carries on as the same attempt (attempts still 1, the same thread) with one decision.
- [x] A test where it raises every time: the claim stays in progress, and the other claims in the dispatch are still decided.
- [x] A test where a claim fails with another error the first time: it goes back to the queue and is decided in the same dispatch, as attempt 2.
- [x] A test where a claim fails both times: it is left for a handler.
- [x] A dispatch carries on a claim left in progress, and skips a claim the process is already working.
- [x] `get_instructions` returns only `claim`, and the queue agent's files are gone (`git ls-files` shows no `queue.py` or `queue.md`).
- [x] `npm run check:python` is green.

## Phase 3: starting a dispatch from the dashboard

Build:

- **The agent's service:**
  - `POST /dispatches` (`start_dispatch`, with N from 1 to 25) behind a lock: 409 while a run is going, otherwise it answers at once and dispatches in the background.
  - On startup it marks any running run as stopped, retrying until the backend is up.
- **The backend:**
  - `backend/agent_service.py` calls the service. `POST /api/dispatches` (`start_dispatch`) relays the service's 409, and answers 503 when the service isn't running.
  - `GET /api/dispatches/latest` (`get_latest_dispatch`) returns:
    - the latest dispatch, with its claims and statuses, and its model cost
    - its time: the run's span, and the agent's time across claims
    - when finished, a summary from the records: counts approved, declined and referred; each payout waiting for sign-off; each claim left for a handler or still in progress
- **The dashboard:**
  - On the queue page: a Start a dispatch control, with N from 1 to 25 (3 to start with), and the start's error shown.
  - The run panel shows the dispatch's claims and where each stands, its cost and time, and the summary when it finishes.
  - The overview's "agent working" reads the dispatch.
  - The Instructions page shows the claim agent's instructions.
- **e2e:** the stand-in records each call's body. `e2e/run.spec.ts` starts a dispatch on the dashboard and checks that the stand-in got `/dispatches` with the chosen N. A dispatch played out through the API shows in the run panel with its summary.

Criteria:

- [x] Service tests:
  - A second start while one runs gets 409.
  - The background dispatch finishes and releases the lock.
  - On startup, a running run is marked stopped.
- [x] Backend tests:
  - `start_dispatch` with the service down gives 503.
  - It relays a 409.
  - The summary's counts, held payouts and claims left for a handler match the records.
  - A dispatch's cost and time are its own: two runs, each with its own totals, a failed attempt's model calls included.
- [x] vitest:
  - The control sends N.
  - The panel lists the claims and shows the summary, cost and time.
  - A refused start shows its message.
- [x] `npx playwright test e2e/run.spec.ts` passes.
- [x] `npm run check` is green.

## Phase 4: evaluations

Build:

- **Seeding:** stores both labelled sets' claims in `eval_claims`, and the handlers' decisions (with `tiny`) in `handler_decisions`, from `data/evals/`, also when the queue is already seeded.
- **`create_evaluation`** (`POST /api/runs/evaluations`, with N, set, tiny, model and effort): makes a copy of each claim with a new id and `evaluation_id` set, and records them in `run_claims`.
- **Copies stay apart:**
  - `list_claims` and `create_dispatch` leave copies out.
  - `get_claim` returns `evaluation_id`.
  - `sign_off_claim` refuses a copy (409).
- **The agent's service:** `POST /evaluations` (`start_evaluation`), behind the same lock. The dispatcher works the copies and, when they're done, clears each copy's saved threads. An approval held for sign-off counts as finished.
- **The backend:** `POST /api/evaluations` (`start_evaluation`) relays to the service.

Criteria:

- [x] A test of an evaluation on a stub model:
  - The queue's list is identical before and after.
  - The copies are decided.
  - A held approval counts as finished, and its saved thread is gone.
  - The run records its set, N, model and effort.
- [x] `get_claim` on a copy holds nothing from `handler_decisions`: no handler id, handler reason or reference.
- [x] A sign-off on a copy is refused.
- [x] A dispatch after an evaluation lists no copies.
- [x] An evaluation stopped partway shows as stopped after the service restarts.
- [x] `npm run check:python` is green.

## Phase 5: the scoreboard

Build:

- **Scoring** in `backend/score.py`, from the records:
  - `decision_accuracy`, `accuracy`, the cost of mistakes and the straight-through rate
  - model cost per claim, time per claim, and the whole run's time
  - Mistake costs are the lab's: $1,500 for a wrongful decline, the payout for a wrongful approval, $50 for a needless referral, and the difference for a wrong amount. A claim the agent didn't decide counts as a referral.
  - `uv run -m backend.score` stays.
- **Operations:**
  - `GET /api/evaluations` (`list_evaluations`): newest first, with the measures.
  - `GET /api/evaluations/{id}` (`get_evaluation`): each claim with the handler's decision and payout beside the agent's, its reason, cost and time, and whether it's right.
- **The dashboard:**
  - A Scoreboard page (`#/scoreboard`) with the start form: N, the set, and whole or `tiny`.
  - The evaluations table, with the misses marked.
  - Each evaluation opens to its claims (`#/evaluations/7`), each linked to its claim page. A copy's page has no sign-off form.
- **e2e:** `e2e/scoreboard.spec.ts`:
  - Starting an evaluation reaches the stand-in with N, the set and tiny.
  - An evaluation played out through the API (create, then start, decide and finish each copy) shows on the scoreboard with its measures and its claims.

Criteria:

- [x] A test of the measures against values worked out by hand for a four-claim evaluation:
  - one right
  - one wrong amount
  - one wrongful decline
  - one not decided, counted as a referral
- [x] vitest: the scoreboard shows each measure, the evaluation view marks a miss and links the copy, and a copy's page has no sign-off form.
- [x] `npx playwright test` passes.
- [x] `npm run check` is green with `.env` moved out of the way.

## Phase 6: the live runs and the docs

The docs are done. The live runs wait for the go-ahead to run on localhost.

Reseed once (`npm run seed`), then, with `npm run dev` and the default model, check through the Playwright MCP server.

**The dispatches:**

- [ ] **Kill and carry on:** a dispatch at N=3, stopped partway with `kill -9` on every process from `lsof -ti tcp:8002`, then `npm run dev` started again. A dispatch at N=25 then:
  - carries on the claims left in progress as the same attempts
  - works the rest with 25 at once, which the claims' start times show
  - takes well under the sum of its claims' times
- [ ] **Time per claim:** claims worked from the start take about as long as at N=3, or I report where the time goes.
- [ ] **Sign-off:** claims held for sign-off wait, and a sign-off still pays within five seconds.
- [ ] **Connections:** no claim fails for want of a database connection, and Supabase shows at most 12 connections whose user is postgres, through the Supabase MCP server.

**The evaluations:**

- [ ] An evaluation of the evaluation set at N=25, and one of the held-out set's five `tiny` claims at N=5, are on the scoreboard with every measure.
- [ ] The queue page's counts are the same before and after them.

**Langfuse:**

- [ ] Through Langfuse's API, the claims of the N=25 dispatch are found together by its tag.

**The docs:**

- [x] `docs/SPEC.md` (working the queue, what the team needs to see), `docs/TECH_STACK.md`, `docs/PROCESS.md` (these runs replace the five-claim cap), `docs/CODE_STANDARDS.md` and `docs/STATUS.md` describe the product as it now is.
- [x] `npm run check` is green with `.env` moved out of the way.
