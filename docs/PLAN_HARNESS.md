# Plan: the agent's harness

What `docs/HARNESS.md` asks for, built on the pilot (`docs/STATUS.md`), in six phases. Each phase ends with every check green and a commit. `docs/PLAN.md` stays as the pilot's finished plan.

## The shape of it

```
uv run -m agent [--cap N]
  queue agent (create_agent)                       backend (FastAPI + SQLite)
    list_waiting_claims ─────────────────────────►  GET  /api/claims
    write_todos ─────────────────────────────────►  PUT  /api/runs/{run_id}/todos ──► queue page shows the list
    work_claim(CLM-x) ── fresh claim agent ──────►  claim tools, read_section, record_decision, pay_claim
                         one-line report back       steps recorded on the claim ──► claim page
    final reply: summary for the handlers ───────►  POST /api/runs/{run_id}/finish
  code: checks for missed claims, re-prompts the queue agent until none are left within the cap
```

- **Two agents, one framework.** The queue agent plans and orders the work; a claim agent works one claim. Both are LangChain `create_agent`, as now. `work_claim` is a tool of the queue agent that builds a new claim agent with its own thread, so each claim starts clean and the queue agent's context grows by one line per claim. No new framework.
- **The backend still owns the rules,** and now also the ones that keep a long run safe: a claim can only be started from `waiting`, so it can't be worked twice; a decision can only be recorded once and a payment made once (already so); a failed claim goes back to `waiting`, and after its second failure to `needs_handler`.
- **The cap is enforced in code, not in the prompt.** `work_claim` refuses a new claim once the run has taken its cap. Retrying a claim it already took doesn't count again.
- **Failures are caught where they happen.** The model client retries provider errors and timeouts (`ModelRetryMiddleware`, and `ChatOpenAI` with a timeout). Anything that still breaks a claim, or a claim agent that stops without a decision, is caught in `work_claim`: the claim is marked failed through the API and the queue agent gets a one-line report. The run carries on.
- **The check for missed claims is code.** When the queue agent finishes, the runner lists the waiting claims within the cap. If any are left, such as a claim that failed once and is back in the queue, it tells the queue agent which ones, on the same thread, and lets it carry on. It stops when none are left, or after 3 rounds.

### Claim states

`waiting` → `in_progress` → `decided` or `waiting_for_signoff`, as now, plus:

- `in_progress` → `waiting` when a claim fails before it is decided (first failure).
- `in_progress` → `needs_handler` on the second failure. It shows as "Left for a handler", in Raspberry.
- Starting a run puts any claim left `in_progress` by a run that was killed back through the same failure rule, so nothing stays stuck.

### Choices worth reviewing

- **Documents by section.** `GET /api/documents` lists the policy wording and the claims manual with their section headings, and `GET /api/documents/{document}/sections/{number}` returns one section. The claim agent gets the contents first and reads only what it needs. The whole-wording route `get_policy_wording` goes, since nothing should be handed a whole document. Sections are the `## N.` headings of each Markdown file, so the files stay as they are.
- **What the agent read is a step.** A `read_section` call is recorded as "Read the claims manual, 7. Interpretation notes". The claim page lists those steps in a "What the agent read" panel as well as in the steps.
- **Our own `write_todos`.** LangChain's `TodoListMiddleware` keeps the list only in the agent's memory, and the dashboard needs it, so the tool writes the whole list to the backend each time. Items are `pending`, `in_progress`, `completed` or `left_for_handler`, one per claim.
- **Runs.** A run row holds the cap, the start and finish times and the summary; the to-do list belongs to a run. The queue page shows the latest run's list and polls every 2 seconds, like the claim page.
- **Two sets of instructions,** `backend/instructions/queue.md` and `backend/instructions/claim.md`, written from the wording and the manual only. `GET /api/instructions` returns both, and the Instructions page shows both.
- **The default model** becomes `deepseek/deepseek-v4.1-flash` with low reasoning effort. `MODEL_NAME` still overrides it.

### The API changes

| Method and path | `operation_id` | Used by |
|---|---|---|
| `GET /api/documents` | `list_documents` | claim agent: the sections of the wording and the manual |
| `GET /api/documents/{document}/sections/{number}` | `get_document_section` | claim agent |
| `POST /api/claims/{claim_id}/fail` | `fail_claim` | runner: the reason; back to `waiting`, or `needs_handler` on the second failure |
| `POST /api/runs` | `start_run` | runner: the cap; recovers claims left in progress |
| `GET /api/runs/latest` | `get_latest_run` | dashboard: the run with its to-do list, or null |
| `PUT /api/runs/{run_id}/todos` | `write_todos` | queue agent: the whole list |
| `POST /api/runs/{run_id}/finish` | `finish_run` | runner: the summary |
| `GET /api/instructions` | `get_instructions` | now `{queue, claim}` |
| `GET /api/policy-wording` | removed | |

`start_claim` now refuses anything but `waiting` (`409`), and counts the attempt.

---

## Phase 1: Documents by section, and the two sets of instructions

- `backend/documents.py`: split a Markdown file into its `## N.` sections. The two new routes; `404` for an unknown document or section.
- `backend/instructions/claim.md` and `queue.md`, from the wording and the manual: the claim agent's workflow (contents, then the sections it needs, the manual's rules on documents, repeat claims, wild animals, meals without receipts and the rest), and the queue agent's (plan the list, work each claim, keep the list up to date, summarize). `get_instructions` returns both.
- Remove `get_policy_wording`.
- `docs/SPEC.md`: the manual is in; decisions follow the wording and the manual.

Success criteria:

- [x] Tests: the contents list both documents with sections 1 to 12 of the wording and 1 to 14 of the manual; section 7 of the manual starts "## 7. Interpretation notes" and stops before section 8; unknown document and section give `404`; the instructions route returns both texts
- [x] A test checks that neither set of instructions mentions `evals`, and that no route serves anything from `data/evals/` (kept from the pilot)
- [x] `curl localhost:8000/api/documents/claims_manual/sections/10` returns "Meals without receipts"
- [x] `npm run check:python` passes

## Phase 2: Runs, the to-do list and failed claims

- `backend/db.py`: `attempts` on claims, and `runs` and `todos` tables.
- `start_claim` only from `waiting`, counting the attempt. `fail_claim` records the reason as a step and moves the claim back to `waiting`, or to `needs_handler` on its second failure; `409` unless it is `in_progress`.
- `start_run` (recovering claims left `in_progress`), `get_latest_run`, `write_todos` and `finish_run`.

Success criteria:

- [x] Tests: a second `start_claim` gets `409`; a first failure puts the claim back to `waiting`, a second to `needs_handler`; `fail_claim` on a decided claim gets `409` and leaves the decision alone; `start_run` recovers a claim left `in_progress`; todos are replaced as a whole and come back in order on the latest run; `finish_run` stores the summary
- [x] `npm run check:python` passes with coverage of 80% or more

## Phase 3: The claim agent

- `agent/main.py`: the claim agent. Tools `get_claim`, `get_policy`, `get_claim_history`, `list_documents`, `read_section`, `record_decision`, `pay_claim`; instructions from `get_instructions`; steps posted as now, with `read_section` as "Read the …".
- `work_claim(claim_id)` (plain function): start the claim, run a fresh claim agent, and return one line: the decision and payout, or what went wrong. Any exception, or an end without a decision, calls `fail_claim`.
- The model: DeepSeek V4.1 Flash with low effort by default, a timeout, and `ModelRetryMiddleware`.
- `uv run -m agent CLM-1001` works one named claim with `work_claim`.

Success criteria:

- [x] Stub-model tests: a claim is decided and paid with its read steps recorded; a model that raises leaves the claim `waiting` with the error as a step, and the line says so; a model that stops without deciding does the same; a second failure leaves it `needs_handler`
- [x] Tests: the default model is `deepseek/deepseek-v4.1-flash` and `MODEL_NAME` overrides it; no file in `agent/` mentions `evals`
- [x] `npm run check:python` passes

## Phase 4: The queue agent

- `agent/queue.py`: the queue agent, with `list_waiting_claims`, `write_todos` and `work_claim` (the cap enforced here). `run_queue(cap, thread_id, llm=None)` starts a run, streams the agent, runs the check for missed claims, and finishes the run with the agent's summary.
- `uv run -m agent` works the whole queue; `uv run -m agent --cap 5` caps it.

Success criteria:

- [x] Stub-model tests: the to-do list is stored on the run; a cap of 2 works two claims and leaves the rest `waiting`; a claim that fails does not stop the run, goes back in the queue and is worked again after the check for missed claims; a claim that fails twice is `needs_handler` and the run still finishes; the summary is stored
- [x] `npm run check:python` passes

## Phase 5: The dashboard

- Queue page: the latest run's to-do list above the queue, with each item's status, the cap, and the summary once finished; it polls every 2 seconds. The "Left for a handler" status in Raspberry.
- Claim page: a "What the agent read" panel.
- Instructions page: the queue instructions and the claim instructions.
- End-to-end: a run made through the API shows its to-do list on the queue page.

Success criteria:

- [x] vitest tests: the to-do list with its statuses and summary, no list when there is no run, the new status label, the read panel, both instructions
- [x] `npm run check:ts` and `npm run e2e` pass

## Phase 6: A live run, and the documents

- `docs/SPEC.md`, `docs/TECH_STACK.md` and `docs/STATUS.md` describe the product as it now is.

Success criteria:

- [x] After reseeding (`UNDERCOVER_RESET=1`), `uv run -m agent --cap 5` on the default model works five claims on its own; with the Playwright MCP server, the queue page shows the to-do list filling in and ticked off, and a claim page shows its steps and the sections read. The other 20 claims stay `waiting`. Result: CLM-1001, 1008, 1011, 1018 and 1010 worked, and `uv run -m backend.score` agrees on all five. Two fixes came out of the first attempt: output is capped at 8,192 tokens, since OpenRouter refused the model's default maximum on a small balance, and a run whose queue agent fails now still finishes with a summary saying why
- [x] `npm run check` passes

## After the build: review fixes

From the review of the build against `docs/HARNESS.md`:

- [x] The run summary's counts and money are worked out in code and added below the agent's summary; the trial run's summary had said $3,810.00 paid when $420.00 was paid and $3,390.00 waited for sign-off
- [x] Starting and paying a claim are single updates, and only one run works at a time; a run with no steps or to-do updates for 15 minutes is stopped by the next one
- [x] `npm run check` passes
