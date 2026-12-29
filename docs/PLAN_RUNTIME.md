# Plan: sending claims back and the agent on AgentCore Runtime

The brief is `docs/RUNTIME.md` (copied from `labs/week3day4_product_RUNTIME.md`). Four phases, one for each of its steps, in order, then the live checks and the deployment. Each phase ends with its checks green and a commit, pushed.

SIDENOTE (from the brief): For consistency with the course, please read `labs/week3day4_lab2.ipynb`, which deploys the agent on AgentCore Runtime and points the app at it, without running it. Where the notebook and this document differ, follow this document. The pause in step 1 was in the course's build for self-improvement, before the security build took it out: `git show week2day5-end:agent/harness.py` has its `wait_for_sign_off` node, and `git show week2day5-end:agent/service.py` its `resume_claim` route. Lab 1's `agentcore dev` also serves on port 8080, so stop it before `npm run dev`.

## Where our build starts from

Our build never took the pause out: the claim graph already has `check → wait (interrupt) → pay`, and a payment the Gateway refuses goes to `wait`. So step 1 mostly moves memory to the end of the work, stops an evaluation's copy from pausing and adds the send back's way out of `wait`. Our backend is `backend/main.py` and `backend/db.py` (one file each, SQLAlchemy Core), not the files the brief's notes name; the intent carries over.

The platform team's files are in `setup/setup_week3day4/`; phase 3 moves them to the root with `git mv`, unchanged. Nothing in them stops the agent working. One thing to note: `agentcore/cdk/lib/cdk-stack.ts` passes only `UNDERCOVER_API`, `UNDERCOVER_GATEWAY_URL` and `UNDERCOVER_MEMORY_ID` to the runtime, so `MODEL_NAME` can't reach it. On Runtime the agent uses its version's model, `openai/gpt-6-luna`, which needs OpenRouter credit (the account has none today).

## Phase 1: The claim approval comes back

- The claim graph: `agent → tools → … → check`. `check` routes to `pay`, to `wait` (a payout over the limit, or once `pay` is refused by the Gateway) or to `remember` and the end. An evaluation's copy never goes to `wait`: its work ends. `remember` moves to the end of the work, after a payment, a sign-off or a decision that needs neither, so a decision that's sent back is never saved to memory.
- `wait` is `interrupt()` and nothing before it. It resumes with the handler's answer, which the agent reads from the app: signed off (go to `remember`, then end) or sent back (phase 2).
- `main.is_paused(claim_id)`: the claim's thread has an interrupt waiting.
- The service gets `resume_claim` with the claim only: refused unless the claim is paused; otherwise it answers at once and works the claim in the background on the current version, beside any run.
- `sign_off_claim` goes through only while the claim is waiting for sign-off (a conditional update, checking the row count), pays, then asks the agent to resume it; a failed or timed-out call logs a warning and the sign-off stands. `docs/STATUS.md` lists the gap.
- [x] Tests: an approval over the limit pauses with its place saved; a payment the Gateway refused pauses; an evaluation's copy doesn't pause; a resume after a sign-off ends the work and saves the claim to a stand-in memory; `resume_claim` refuses a claim that isn't paused
- [x] `npm run check` green; commit and push

## Phase 2: Sign off or send back

- The app: a `sent_back` status; a `sent_backs` table (claim, the decision as sent back, note, who, when). `send_back_claim` (signed in, senior, note 1 to 1,000 characters) goes through only while the claim waits for sign-off, refuses an evaluation's copy or any other status with a 409, keeps the decision with its note, clears the current decision, records the note as a step, and asks the agent to resume the claim, logging a warning when that call fails.
- `take_claim` (the agent's key only): `sent_back → in_progress`, one conditional update, so only the first caller gets it. While a resume works it, the agent tells the app every minute (`claims.resume_heard_at`); a dispatch takes sent-back claims with the waiting ones, and leaves alone a claim in progress whose resume the app heard from in the last five minutes.
- The agent: whoever takes the claim resumes its thread with the note. `wait` returns a message from the handler, naming who sent the decision back, with how to treat it (a senior handler's review, checked against the wording and the manual, referred when the wording doesn't support it), written in code, not the instructions. The graph forgets the earlier decision and resets its model calls. A new decision goes through every check as before; a payout over the limit waits for sign-off again.
- The dashboard: Sign off and Send back with a required note (up to 1,000 characters); the queue shows "Sent back"; the claim page shows each decision sent back with its note, who and when, beside the current decision, and says when a claim waits for the next dispatch.
- `backend/instructions/claim.md`: only the line that says a decision can't be changed.
- [x] Tests: the send back's refusals; a sign-off and a send back at the same moment; the decision kept with its note; a sent-back claim taken once when the resume and a dispatch both ask; a dispatch started during a resume leaves its claim alone; a new decision that's paid and one that waits for sign-off again; a send back the agent never got, worked by the next dispatch
- [x] vitest for the two buttons and the sent-back panel; an end-to-end test of a send back
- [x] `npm run check` green; commit and push

## Phase 3: The agent as an AgentCore app

- `git mv` `runtime/` and `agentcore/` from `setup/setup_week3day4/` to the root.
- `agent/entrypoint.py`: `app = BedrockAgentCoreApp()` with one entrypoint taking `{"operation": ..., inputs}`: `health`, `start_dispatch`, `start_evaluation`, `start_round`, `decide_proposal`, `resume_claim` (phase 4 swaps the starts for `work_run`, `work_round` and `carry_round_on`). Each answers `{"accepted": true}` or `{"refused": reason}`; an unknown operation or a bad input is a 400. Work runs on a thread registered with `add_async_task`, completed however it ends.
- Getting ready on the first request, once in the process: on Runtime, reseed `random` and fetch each credential from Identity into its setting; then check the key, open the pool and (until phase 4) mark left-running work stopped. A failure answers the error and the next request tries again.
- Off Runtime a request without `Authorization: Bearer <key>` gets a 401, except `health`. On Runtime no key is needed.
- `backend/agent_service.py`: posts the payload to `UNDERCOVER_AGENT/invocations` (default `http://127.0.0.1:8080`, 10 seconds, the key as a bearer token), or with `UNDERCOVER_AGENT_RUNTIME` set, `invoke_agent_runtime` in a new session (one attempt, 5 seconds to connect, 20 to read). Never sent, not connected, an error answer or a refusal: not taken. Anything else after sending: changes nothing, and the handler is told to reload.
- The pool: `prepare_threshold=None`. `npm run dev` serves `agent.entrypoint:app` with uvicorn on 127.0.0.1:8080 with reload; `agent/service.py` goes.
- `pyproject.toml`: `bedrock-agentcore` in the dependencies; a `runtime` group with what the agent needs; `boto3` in `server`; ruff and pyright cover `runtime/`; `npm run check:runtime`. pytest and the end-to-end backend blank `UNDERCOVER_AGENT_RUNTIME`. The end-to-end stand-in answers `/invocations` and `/ping`.
- [x] Tests through Starlette's `TestClient`: importing opens nothing; on Runtime the first request fetches each credential once; each operation accepts and refuses; a missing input; the ping busy then healthy after the work ends or fails; the key refused off Runtime, let through on Runtime; health without the key
- [x] Tests of the app's two routes: the key, the session id, the payload, an acceptance, a refusal, a failed connection, an error answer, a timeout or cut-off answer that changes nothing
- [x] `uv run --env-file .env --isolated --only-group runtime python -m runtime.main` answers `{"operation": "health"}` with `{"healthy": true}` on port 8080
- [x] `npm run check` green (with `check:runtime`); commit and push

## Phase 4: The app keeps one run at a time

- The app creates a dispatch's or an evaluation's run, creates a round, or records a review, in a short transaction of its own with a lock while it checks (a conditional insert or update, checking the row count), committed before it asks the agent: `work_run` (run id), `work_round` (round id), `carry_round_on` (round and proposal). One piece of work at a time; a resume runs beside anything. A 409 names what's going.
- Not taken: a run is stopped with the reason, a new round stopped, a review cleared so the proposal waits again.
- The agent works what it's given and refuses a run that isn't running or a round that isn't open; a failure stops only that run or round (and the round's running evaluation). It tells the app every minute while it works (`heard_at`). Work not heard from for five minutes is marked stopped, "The agent stopped answering", when a handler next starts work. Runs get a `stopped_why`, shown on the dashboard.
- The agent's in-process lock and its stop-everything-on-start go.
- [x] Tests: a second start refused while a dispatch, an evaluation or a working round is going; two starts at once; a start after five quiet minutes; a start the agent didn't take; a timeout that leaves the work going; a review cleared when not taken; a failed run stopping only itself; a resume beside a dispatch
- [x] The end-to-end tests pass with the app creating runs, rounds and reviews
- [x] `npm run check` green; commit and push

## Phase 5: Live checks, the docs and the deployment

- After one `npm run seed`, with `npm run dev`, on the direct route, memory off: a dispatch at N=25; as Dana, one claim over the limit sent back with a note and decided again, another signed off; a tiny evaluation; the claim pages checked in a browser; the spend reported. On `openrouter/free` (no credit), as far as its 50 requests a day go.
- The health check through `runtime/main.py` on the laptop.
- The deployment, following Lab 2 with `labs/week3day4_aws.py`: the app and the context layer on Lambda, the Gateway and its Policy, the Memory, `agentcore deploy`, the app's role allowed to invoke the runtime and `UNDERCOVER_AGENT_RUNTIME` set; a health check on Runtime. Work on Runtime needs OpenRouter credit, since `MODEL_NAME` can't reach it.
- `docs/SPEC.md`, `docs/TECH_STACK.md`, `docs/PROCESS.md`, `docs/CODE_STANDARDS.md` and `docs/STATUS.md` updated.
- [ ] Live runs and the claim pages, with the spend (blocked: the OpenRouter key has expired; the send back, the resume taking the claim, a dispatch and its refused second start were checked in the browser without a model)
- [x] Deployed, with the health check on Runtime
- [ ] Commit and push
