# Plan: the UnderCover Copilot

From `docs/COPILOT.md`. Six phases, each committed at its end; the live checks come last, after one reseed.

SIDENOTE (from the brief): For consistency with the course, please build the Copilot the way the course has built its agents. Its agent loop is a LangGraph `StateGraph` written by hand: a node that calls the model, LangGraph's `ToolNode`, and the loop between them, with a `PostgresSaver` checkpointer, as in `labs/week2day3.ipynb` and the claim agent's graph. Please don't use LangChain's `create_agent` for it. The pause before a sign-off is an `interrupt()` in a node of its own, resumed with `Command(resume=...)`, since LangGraph runs an interrupted node again from the top when it resumes, as the claim agent's wait for a handler is a node of its own. The handler's sign-in reaches the graph and its tools in the graph's context (`context_schema`, read through `ToolRuntime`), never in the config, whose values LangGraph saves with each checkpoint. The Copilot is an AgentCore app of its own, made with `BedrockAgentCoreApp`, with one entrypoint and each turn's work registered as an async task, as the claim agent's AgentCore app does, and it is synchronous throughout, as the claim agent is. `labs/week3day4_lab1.ipynb` and `labs/undercoverlab/` show a pause in one Runtime session resumed in another. Its memory is `AgentCoreMemoryStore` as a LangGraph store, as the claim agent's memory is, with the Memory itself made as in `labs/week3day3.ipynb`. It reaches the context layer over MCP with `MultiServerMCPClient`, as in `labs/week2day2.ipynb`, and through the Gateway as in `labs/week3day2_lab2.ipynb` and `labs/week3day3.ipynb`. `labs/week3day4_lab2.ipynb` deploys the claim agent and points the app at it, and `labs/week3day5_lab1.ipynb` deploys the Copilot beside it, so please match the names that notebook uses. Read these notebooks without running them. Where a notebook and this document differ, follow this document.

## The design in short

- **The app** (`backend/`) keeps the conversations: `conversations` (owner, title, the turn's state, the confirmation waiting) and `copilot_steps` (each message, card and answer). The dashboard posts a message with the handler's sign-in; the app checks it, records the message, marks the turn working and passes the message and the sign-in to the Copilot (`backend/copilot_service.py`), then answers at once. The sign-in is in that one request's payload and nowhere else.
- **The Copilot** (`agent/copilot.py`, its tools in `agent/copilot_tools.py`) is a hand-written graph: `recall` (memory) → `agent` (model) ⇄ `tools` (`ToolNode`, with `wrap_tool_call` drawing every card) → `ask` (tells the app what the card shows) → `confirm` (`interrupt()` only) → `sign_off` → back to `agent`; `remember` saves the turn at the end. The sign-in, the handler and the conversation are the graph's context (`context_schema`), never its state or config. The thread is the conversation's id; the saver is `PostgresSaver` on the claim agent's shared pool, or in memory without `DATABASE_URL`.
- **Its AgentCore app** (`agent/copilot_entrypoint.py`, started on Runtime by `runtime/copilot.py`): `health`, `turn` and `answer`, each accepted at once and worked as an async task.
- **The sidebar** (`dashboard/src/Copilot.tsx` and a few small parts) polls the conversation once a second while a turn works.

## Phase 1: the app's side

- New reads for a signed-in handler: `find_customers` (`GET /api/customers?name=`), `get_customer` (who they are, their policies, earlier claims and claims in the queue), `get_dispatch` (`GET /api/dispatches/{run_id}`, as the latest dispatch with its summary), `get_evaluation_measures` (`GET /api/evaluations/{run_id}/measures`, the run and its measures without its claims, so no handler's decision), `get_over_limit_payouts` (the claims in the queue paid over the approval limit and how many carry a sign-off).
- Conversations: `list_conversations`, `start_conversation`, `send_message`, `get_conversation`, `answer_confirmation`, and for the Copilot, with the same sign-in, `record_copilot_step`, `update_copilot_step`, `finish_turn`, `pause_turn` (the app reads the card's claim, customer, amount and reason from its records) and `fail_turn`. Each is the owner's only (403 otherwise). A message while the turn works is a 409; a turn working for 20 minutes since it started or was answered shows as stopped; a waiting turn never does.
- `backend/copilot_service.py`: on the laptop a post to `UNDERCOVER_COPILOT/invocations` (default `http://127.0.0.1:8081`), no key; with `UNDERCOVER_COPILOT_RUNTIME` set, `invoke_agent_runtime` with the conversation's id as the session id, retrying a conflict a few times over a few seconds. Not taken: the turn fails with the reason.
- `npm run seed` empties the conversations.
- [x] `uv run pytest backend/tests/test_copilot_routes.py --no-cov` passes: ownership, one turn at a time, a stopped turn, a waiting turn not stopped, the confirmation read from the records, the new reads, the conflict retry
- [x] `npm run check:python` is green

## Phase 2: the Copilot's graph and tools

- Tools over the app with the handler's sign-in (never `X-API-Key`): `list_claims`, `get_claim`, `get_claim_steps`, `get_policy`, `find_customers`, `get_customer`, `get_latest_dispatch`, `list_evaluations`, `get_settings`; actions `start_dispatch`, `wait_for_dispatch`, `start_evaluation`, `wait_for_evaluation`, `send_back_claim`, `sign_off_claim` (checked in code, then the pause) and `check_success_criteria` (starts the whole held-out evaluation, waits, and works out every figure in code). The waits poll every 5 seconds for at most 15 minutes, in code.
- The context layer's seven tools through `MultiServerMCPClient`: through the Gateway (SigV4, only `undercover-context___*`) when `UNDERCOVER_GATEWAY_URL` is set, else at `UNDERCOVER_CONTEXT`; each card shows the tool's own name and the answer's files and owners.
- Each turn starts with `GET /api/me`; a refused sign-in ends it before the model. At most 25 model calls a turn. GPT-6 Luna at low, or `MODEL_NAME`, OpenRouter first and OpenAI as the backup, through the claim agent's `chat` and `or_openai`.
- Memory: `UNDERCOVER_COPILOT_MEMORY_ID` → `AgentCoreMemoryStore`; `recall` searches `("handlers", <id from /api/me>)` and shows a card; `remember` saves the message and the answer only, actor the handler, session the conversation.
- Instructions in `agent/copilot.md`: goal, who it works for, what it can and can't do, the three success criteria, how to answer.
- [x] `uv run pytest agent/tests/test_copilot.py --no-cov` passes, with a stub model and stand-ins: the loop; the pause answered by a freshly built Copilot on the same saver; the sign-in never in a checkpoint, a step or the memory; a refusal passed on; the wait for a dispatch; the success criteria from an evaluation's measures, Settings and the over-limit count (none paid yet, and a failed evaluation); the memory lookup and saves; a failed turn and a message after it; a stopped turn carried on; a Cancel; the key never sent; Marcus refused a sign-off before any pause

## Phase 3: the Copilot as an AgentCore app

- `agent/copilot_entrypoint.py`: one entrypoint; `health` answers `{"healthy": true}`; nothing at import; on Runtime it fetches only `OPENROUTER_API_KEY` and `DATABASE_URL` (and `OPENAI_API_KEY` when given). `runtime/copilot.py` runs it. `npm run dev` adds `dev:copilot` on 127.0.0.1:8081 with reload.
- `agentcore/agentcore.json` gets a second runtime `copilot` (entrypoint `copilot.py`, policy `runtime/copilot_policy.json`: the Gateway and `undercover_copilot_memory-*`); the CDK stack passes `UNDERCOVER_COPILOT_MEMORY_ID`. `langchain-mcp-adapters` joins the `runtime` group.
- [x] `agent/tests/test_copilot_entrypoint.py` passes: health, a turn and an answer accepted and worked, a bad payload a 400
- [x] `npm run check:runtime` imports `runtime.main` and `runtime.copilot` with only the `runtime` group
- [x] `uv run --env-file .env --isolated --only-group runtime python -m runtime.copilot` answers the health check on :8080

## Phase 4: the sidebar

- On every signed-in page, open on first sign-in, collapsible to a slim tab (remembered in the browser), over the page on a narrow window. Greeting by first name with suggested questions; New conversation and earlier conversations at the top; the message box (Enter sends, Shift+Enter a new line, disabled while working or while a confirmation waits) and "Signed in as" at the foot.
- Messages right, answers left in markdown (a small renderer of our own: paragraphs, lists, tables, bold, code, claim ids linked). Cards with an icon for each kind, name and main input, a spinner and seconds while working, the time when done, the reason when refused or failed; actions stand out; a click opens what was asked and what came back, trimmed, with a context answer's files and owners. A working indicator; the turn's model calls, cost and time in small print. The confirmation card with Sign off and pay, and Cancel.
- `auth.ts` renews the sign-in when less than 20 minutes are left, before each message and answer.
- `e2e/copilot-standin.ts` plays a scripted turn through the app with the handler's sign-in: a lookup, an action, a refusal, a confirmation and a formatted answer.
- [x] vitest covers the sidebar and the markdown; `npx playwright test e2e/copilot.spec.ts` passes; every other end-to-end test passes with the sidebar open
- [x] `npm run check:ts` is green

## Phase 5: the documents

- The three success criteria in `docs/SPEC.md`; the Copilot in `docs/TECH_STACK.md` (with Deployment), `docs/CODE_STANDARDS.md` (a part of its own), `docs/PROCESS.md` and `docs/STATUS.md`.
- [x] `npm run check` is green with `.env` moved out of the way

## Phase 6: the live checks

- After one `npm run seed`, `npm run dev` on the default model, the direct route, memory off: the handover conversation as Dana Whitfield, the last answer's figures checked against the Scoreboard and the claims' pages, then the conversation picked up after restarting `npm run dev`; Marcus Oyelaran's sign-off declined with the reason; the sidebar in light and dark mode through the Playwright MCP server; what the runs spent.
- [ ] The five questions each answered in one turn
- [ ] The conversation carries on after a restart
- [ ] Marcus is declined
- [ ] Light and dark mode checked
