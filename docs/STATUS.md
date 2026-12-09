# Status

The claims platform from `docs/SPEC.md`: the pilot, built to `docs/PLAN.md`, and the agent's harness from `docs/HARNESS.md`, built to `docs/PLAN_HARNESS.md`.

## Built

- `backend/`: FastAPI on SQLite (`backend/db.py`), seeded from `data/` without `data/evals/`. Routes for the claims queue, a claim, a policy, a customer's claim history, the handlers, the agent's instructions (`backend/instructions/queue.md` and `claim.md`), and the policy wording and claims manual by section.
- The rules: a claim goes `waiting`, `in_progress`, then `decided`, or `waiting_for_signoff` when an approval is over $1,000.00. `pay_claim` refuses such a payment with `403` until a handler signs off, and the sign-off pays it. A claim starts only from `waiting`, so it is never worked twice, and a decision and a payment are recorded once. A claim that fails before it is decided goes back to `waiting`; after its second failure it is `needs_handler`, "Left for a handler". Starting a claim and paying it are single database updates, so two runs can never both start or pay the same claim. Only one run works at a time: a new run is refused while another has recorded a step or updated its list in the last 15 minutes, and otherwise stops the quiet run and puts back any claim it left in progress. No real money moves.
- Runs: each run has a cap, a to-do list the agent keeps up to date, and the agent's summary when it finishes, followed by the counts and money worked out in code, not by the model.
- `agent/`: the UnderCover Agent. The queue agent (`agent/queue.py`) lists the waiting claims, plans a to-do list and hands each claim to `work_claim`, which runs a fresh claim agent (`agent/main.py`) and reports back in one line. The claim agent reads the claim, the policy, the claim history and the sections of the wording and the manual it needs, decides, and pays. Every step is recorded on the claim. `work_claim` enforces the cap; a code check sends the queue agent back for any waiting claim it missed within the cap. Provider errors are retried; a claim that still fails is put back and the run carries on. It can't reach `data/` or `data/evals/`.
- `dashboard/`: an overview at the top of the queue page: whether the agent is working, on which claim and for how long, and tiles for new claims, claims worked, approved, rejected, referred, waiting for sign-off and left for a handler, with the money paid and waiting. Claims waiting for sign-off are listed with a Review button that opens a popup saying why the payout needs approval, with the agent's reason and an Approve and sign off button. The queue table shows each decision's reason and how long the claim took, or how long it has been working. Then and each claim in full with its decision, payment, policy, steps and the sections the agent read. Both pages refresh every 2 seconds. An approval over $1,000.00 has a Sign off button. Instructions shows both sets of instructions, read only. UnderCover's brand, light and dark.
- `backend/score.py`: compares the agent's decisions with the handlers' in `data/evals/decisions.json`. A command, not a route, so the agent never sees them.
- `e2e/`: Playwright tests on their own backend (port 8100, database `e2e.db`, reseeded each run) and dashboard (port 5174).

## Where it stands

A trial run capped at five claims on the default model, after reseeding, worked CLM-1001, 1008, 1011, 1018 and 1010, and agrees with the handlers on all five. In the pilot the agent decided 22 claims and agreed on 17, before it had the claims manual.

## Running it

```bash
uv sync && npm install
npm run dev                 # backend on :8000, dashboard on :5173
uv run -m agent             # one run over the whole queue
uv run -m agent --cap 5     # a trial run of at most five claims, the rest left waiting
uv run -m agent CLM-1001    # work one claim
uv run -m backend.score     # the agent's decisions beside the handlers'
npm run check               # every check
```

The agent needs the backend running. It uses `deepseek/deepseek-v4.1-flash`, which needs OpenRouter credit; with none, set `MODEL_NAME=openrouter/free` in `.env`. Free models allow 50 requests a day.

The database is `undercover.db` at the repo root, or the file in `UNDERCOVER_DB`. It is seeded on first start; set `UNDERCOVER_RESET=1` to reseed it, as before any trial run.
