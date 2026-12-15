# Status

The claims platform from `docs/SPEC.md`: the pilot, built to `docs/PLAN.md`; the agent's harness from `docs/HARNESS.md`, built to `docs/PLAN_HARNESS.md`; and durable state from `docs/DURABLE.md`, built to `docs/PLAN_DURABLE.md`.

## Built

- `backend/`: FastAPI on SQLAlchemy Core (`backend/db.py`): Supabase's Postgres when `DATABASE_URL` is set, with our tables in the `undercover` schema and at most 4 connections, or SQLite otherwise, as in the tests. Seeded from `data/` without `data/evals/`. Routes for the claims queue, a claim, a policy, a customer's claim history, the handlers, the agent's instructions (`backend/instructions/queue.md` and `claim.md`), the policy wording and claims manual by section, and the payout rules (`calculate_payout`, from `backend/payout.py`, with the approval limit from `data/company.json`).
- The rules: a claim goes `waiting`, `in_progress`, then `decided`, or `waiting_for_signoff` when an approval is over $1,000.00. `pay_claim` refuses a payout over the limit with `403` until a handler's sign-off is on record. A sign-off records who and when, sets the claim back to `in_progress` and, once saved, asks the agent's service to pick it up; the agent pays it. If the agent can't be reached the sign-off stands, and the next run pays it. A repeat of a decision or payment already recorded counts as done and returns the claim; a different decision on a decided claim is refused. A claim starts only from `waiting`, so it is never worked twice. A claim that fails with an error goes back to `waiting`, and after its second failure it is `needs_handler`, "Left for a handler". Only one run works at a time: a new run is refused while another has recorded a step or updated its list in the last 15 minutes, and otherwise stops the quiet run. A new run carries on every claim left in progress, as the same attempt. No real money moves.
- Runs: each run has a cap, a to-do list the agent keeps up to date, and the agent's summary when it finishes, followed by the counts and money worked out in code, not by the model.
- `agent/`: the UnderCover Agent. The queue agent (`agent/queue.py`, `create_agent`) first carries on any claim stopped partway or signed off, then lists the waiting claims, plans a to-do list and hands each claim to `work_claim`, which reports back in one line. The claim agent (`agent/main.py`) is a LangGraph graph: `agent` and `tools` read the claim, the policy, the claim history and the sections it needs, work out the payout with `calculate_payout` and record the decision; `check` asks the backend what the claim needs; `wait` pauses with `interrupt()` for a sign-off; `pay` pays. Its progress is saved after every step by the Postgres checkpointer in Supabase (in memory without `DATABASE_URL`), on one thread per attempt, such as `CLM-1003-1`, so a claim stopped partway carries on as the same attempt and a failed one starts afresh. Every step is recorded on the claim; at most 30 model calls per claim. Each claim is traced in Langfuse, one session per thread, when the Langfuse keys are set. The agent's service (`agent/service.py`, port 8002 or `UNDERCOVER_AGENT`) picks a claim up after a sign-off. It can't reach `data/` or `data/evals/`.
- `dashboard/`: an overview at the top of the queue page: whether the agent is working, on which claim and for how long, and tiles for new claims, claims worked, approved, rejected, referred, waiting for sign-off and left for a handler, with the money paid and waiting. Claims waiting for sign-off are listed with a Review button that opens a popup saying why the payout needs approval, with the agent's reason and an Approve and sign off button. The queue table shows each decision's reason and how long the claim took, or how long it has been working. Then and each claim in full with its decision, payment, policy, steps and the sections the agent read. Both pages refresh every 2 seconds. An approval over $1,000.00 has a Sign off button; the claim page says who signed off and when. Instructions shows both sets of instructions, read only. UnderCover's brand, light and dark.
- `backend/score.py`: compares the agent's decisions with the handlers' in `data/evals/decisions.json`. A command, not a route, so the agent never sees them.
- `e2e/`: Playwright tests on their own backend (port 8100, database `e2e.db`, reseeded each run), dashboard (port 5174) and a stand-in for the agent's service (`e2e/agent-standin.ts`, port 8003), so they never reach Supabase or the real agent.

## Where it stands

A trial run on Supabase capped at five claims on the default model, after reseeding, worked CLM-1001 (approved and paid $420.00), CLM-1008 and CLM-1011 (approved $2,240.00 and $1,150.00, waiting for sign-off), CLM-1018 (referred) and CLM-1010 (declined), with every payout from the payout tool. CLM-1003 was approved for $3,750.00 and held; signed off on the dashboard, the agent paid it four seconds later, and its Langfuse session `CLM-1003-1` holds the traces from before and after the sign-off. CLM-1002, killed after 14 steps, carried on with the same thread the next time, as the same attempt, with one decision and no step repeated. Supabase showed at most 9 connections. In the pilot the agent decided 22 claims and agreed on 17, before it had the claims manual; the harness trial agreed on all five.

## Running it

```bash
uv sync && npm install
npm run dev                 # backend on :8000, agent's service on :8002, dashboard on :5173, with .env
uv run -m agent             # one run over the whole queue; stopped and signed-off claims carry on first
uv run -m agent --cap 5     # a trial run of at most five claims, the rest left waiting
uv run -m agent CLM-1001    # work one claim, or carry it on
uv run -m backend.score     # the agent's decisions beside the handlers'
npm run check               # every check; needs no .env, Supabase, Langfuse or OpenRouter
```

Settings in `.env`: `OPENROUTER_API_KEY`; `DATABASE_URL`, the Supabase session pooler connection string; `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and `LANGFUSE_BASE_URL`; optionally `MODEL_NAME`. `UNDERCOVER_AGENT` sets the agent's service address (default `http://127.0.0.1:8002`).

The agent needs the backend running. It uses `deepseek/deepseek-v4.1-flash`, which needs OpenRouter credit; with none, set `MODEL_NAME=openrouter/free` in `.env`. Free models allow 50 requests a day.

With `DATABASE_URL` set, the data is in Supabase. Without it, the database is `undercover.db` at the repo root, or the file in `UNDERCOVER_DB`. It is seeded on first start; set `UNDERCOVER_RESET=1` to reseed it, as before any trial run, for example `UNDERCOVER_RESET=1 uv run --env-file .env python -c "from backend import db; db.init()"`. Reseeding also clears the agent's saved threads.
