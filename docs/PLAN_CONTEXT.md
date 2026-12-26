# Plan: the context layer, memory and the Gateway (docs/CONTEXT.md)

Sidenote, from the brief: for consistency with the course, read `labs/week3day3.ipynb`, which deploys the app and the context layer, creates the Gateway and the memory, and runs the agent against them, without running it. Where the notebook and CONTEXT.md differ, follow CONTEXT.md.

Approved by the student, who asked for it to be built in the same message. Each phase ends with its tests, `docs/STATUS.md` updated and a commit (the pre-commit hook runs), pushed to the fork as on the last builds.
## Phase 1: tools from the Gateway
- Two route modules: `agent/gateway.py` (MCP over streamable HTTP, SigV4 signing for `bedrock-agentcore`) and `agent/direct.py` (the app over HTTP with the key, plus the context layer over unsigned MCP at `UNDERCOVER_CONTEXT`, default `http://127.0.0.1:8006/mcp`). Each module has one `call(target, operation, arguments)`.
- MCP calls run on an event loop of their own, which is closed afterwards, so the main thread keeps its loop (the Mangum trap).
- The model's tools become thin wrappers that fill in the claim, policy and customer from the run's config. `get_claim`, `get_policy`, `get_claim_history` and `calculate_payout` take no id. Refusals come back to the model as text.
- The Gateway's refusals (McpError) are recorded on the claim as the Gateway's. A payment the Gateway refuses moves the claim to waiting for sign-off through a new key-only `hold_payment` operation, and the sign-off panel says why.
- The bookkeeping, the security check and the improver stay on direct calls. `UNDERCOVER_API` points the agent at the app on Lambda.

- [x] Tests: both routes with a stand-in Gateway; the same tools on both; an app refusal on each route; a Gateway refusal recorded on the claim; a payment the Gateway refused waits for a sign-off, which pays it (`agent/tests/test_routes.py`, and the dashboard's sign-off panel in `App.test.tsx`)
- [x] Live: with `npm run dev` and no `UNDERCOVER_GATEWAY_URL`, `uv run -m agent CLM-1001` approved it for $420 and paid it, on `openrouter/free`, its tools taking no ids

## Phase 2: the context layer
- `context/server.py` is a FastMCP server with 7 read-only tools: `lookup_term`, `describe_fields`, `get_plan`, `get_claim_rules`, `search_reference_data`, `search_documents` and `read_section`. Every answer names its file and that file's source. The files are read once, at import.
- `uv run -m context` serves it on :8006, and `npm run dev` starts it. The Lambda handler builds a fresh server for each request, with DNS rebinding protection off.
- A `context` dependency group, and a `check:context` import check in `npm run check`.
- Seeding loads the plans (a new `payout_rules` table) and the documents, with their versions (a new `documents` table), from `context/`. The payout rules are read from the database. The app's `list_documents` and `read_section` routes go, so the agent's API has 6 operations.
- Our instructions never held the documents' text (the agent reads sections), so I keep that as it is.

- [x] Tests: each tool against the real files, an unknown term and a missing section; the Lambda handler twice in one process with a Function URL's host; the agent's real MCP client against the served layer, leaving the thread's loop alone (`context/tests/test_server.py`); seeding from `context/` and the agent's API with six operations (`backend/tests`)
- [x] The context group check passes in `npm run check` (`npm run check:context`)
- [x] Live: with `npm run dev`, each context tool answered on the direct route with its file and source, and a missing section came back as a refusal. A database seeded before this change gets its plans and documents at startup, and a payout worked on the live database ($50)

## Phase 3: a complete decision record
- `calculate_payout` moves to `/api/claims/{id}/payout` and keeps the latest calculation for the claim's attempt.
- `record_decision` takes `decided_by` (the agent and its version, or the security check). It refuses with a 422 that names section 14: a blank reason, section or maker, a payout of 0 on an approval, a payout on a decline or referral, and an approval without a calculation on file or with a different payout.
- The record stores the calculation, the maker and the manual's version. `policy_section` keeps its name, and I'll fix the lab's `section=` cell to match.
- Each test suite gets one shared helper that records a matching calculation before an approval.

- [x] Tests: each refusal on any claim, a calculation from an earlier attempt, a complete approval with its calculation, a decline, the security check's referral, the maker and the manual's version on the record (`backend/tests/test_records.py`, `agent/tests/test_screen.py`, `agent/tests/test_agent.py`); one shared helper per suite records a matching calculation (`signins.py`, `e2e/fixtures.ts`, `agent/tests/conftest.py`)
- [x] Live, after the one seed: CLM-1005 and CLM-1006 each got a complete record, with the maker, manual version 2026.2 and the calculation's lines. On both, the free model first recorded an approval without a calculation, was refused under section 14, then worked out the payout and recorded it again

## Phase 4: memory
- `langgraph-checkpoint-aws` joins the dependencies. A `remember` node saves the claim and the decision as two events, never for the security check's referrals or an evaluation's copies.
- `search_memory` is searched only under this claim's customer, and leaves out the claim's own summary. The tool exists only when memory is on and the run isn't an evaluation. AgentCore errors are logged, or given to the model as a refusal.
- The instructions (`claim.md`) and the improver's tool sentence are updated.

- [x] Tests with a stand-in store: the two events after a decision, without the story or documents; nothing for a referral by the check or an evaluation's copy; a search kept to the customer that leaves out the claim's own summary; no memory tool when memory is off; AgentCore out of reach (`agent/tests/test_memory.py`)
- [x] Live: with no `UNDERCOVER_MEMORY_ID`, CLM-1005 and CLM-1006 were worked with no memory tool and no memory steps

## Phase 5: every step on the claim page
- Steps get a `kind` (step, tool, lookup, memory, refusal) and a JSON `detail`. A lookup records its file and that file's source.
- The claim page: refusals stand out, a "Context used" panel grouped by file replaces "What the agent read", and the decision panel shows the calculation line by line, the maker and the manual's version.
- The docs are updated: SPEC, TECH_STACK, PROCESS, CODE_STANDARDS, STATUS and `data/README.md`.

- [x] Tests: each kind of step (`agent/tests/test_steps.py`, `agent/tests/test_memory.py`), and on the claim page each kind with refusals standing out, the Context used panel once each by file, the decision panel with its calculation (`dashboard/src/App.test.tsx`)
- [x] Docs: SPEC, TECH_STACK, PROCESS, CODE_STANDARDS, STATUS, data/README.md

## Live checks, last, after one `npm run seed`

On the default model, the direct route and memory off: `uv run -m agent CLM-1005`, then CLM-1006, then a dispatch at N=25 and a tiny evaluation. Dana checks CLM-1005's and CLM-1006's pages through the Playwright MCP. Report the spend.

- [ ] The live runs and the claim pages, with the spend. Done on `openrouter/free`, as the OpenRouter account has no credit: after one `npm run seed`, `uv run -m agent CLM-1005` approved $243 and CLM-1006 approved $425, both paid, spending $0. Dana's claim pages (signed in by a Playwright script that reads the password from `.env`, kept out of the MCP's transcript) show the tool calls, the lookups with their sources, the section 14 refusal standing out, Context used by file (CLM-1006: `reference_data.yaml`, `policy_wording.md`, `claims_manual.md`) and the decision with its calculation. Still to run with credit on the default model: the dispatch at N=25 and the tiny evaluation, which are over the free model's 50 requests a day
