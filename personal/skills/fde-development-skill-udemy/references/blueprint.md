# Blueprint: the architecture and what each part needs

## The shape

```
People (browser) ──JWT──► App on Lambda (FastAPI + React)  ──► Supabase Postgres + Auth
                              │ invoke_agent_runtime
                              ▼
              AgentCore Runtime: worker agents (swarm)   AgentCore Runtime: Copilot
                    │  MCP, SigV4                              │ person's own JWT → App
                    ▼                                          │ context tools only
              AgentCore Gateway + Cedar Policy ◄───────────────┘
                 │ target: the App   │ target: Context layer (MCP on Lambda)
              AgentCore Memory (per customer)   AgentCore Memory (per person)
              AgentCore Identity (secrets)      Models: OpenRouter, OpenAI backup
```

## 1. The backend (the system of record)

**What it does:**

- Owns the data and the rules.
- Every route is under `/api`, with an `operation_id`, a one-line docstring and no optional inputs, so the generated API reads cleanly as tools.

**What it needs:**

- **A state machine for each unit of work.** In UnderCover: `waiting → in_progress → decided`, or `waiting_for_signoff` when over the limit, or `sent_back`.
- **The limit, enforced in the route** (`pay_claim` returns 403 over $1,000). A person's sign-off releases the payment. The sign-off is a conditional update, so two at once can't both pay.
- **Three kinds of caller:**
  - people, with a Supabase JWT checked on every route;
  - agents, with an `X-API-Key` compared in constant time;
  - a Copilot, with the person's JWT.

  Declare who may call each route with dependencies: `AGENT`, `SHARED` (either) or `SIGNED_IN`.

- **One run at a time,** held by a single `work_slot` row. The app updates it inside a short transaction before creating runs, so two starts can't race.
- **Hand-off of work to agents** through a small service module (`agent_service.py`, `copilot_service.py`) with two targets: a laptop URL, or `invoke_agent_runtime`.
  - "Never connected" or a refusal means not taken: undo your side.
  - A timeout after sending means _maybe_ taken: change nothing, and tell the person to reload.
  - Retry `ConflictException` (the session is busy) a few times.
- **Heartbeats:** work the agent hasn't reported on for 5 minutes shows as "stopped answering". A Copilot turn shows as stopped after 20 minutes.
- **Scoring** (`score.py`): compare against the answer key with a confusion matrix, precision and recall, kappa, the cost of mistakes, and the straight-through rate. An LLM judge grades the written reasons against the human's.
- **Data access:** SQLAlchemy Core with no ORM, SQLite locally and Postgres in production, seeded from `data/`.
  - Keep the pool small (4) on the free plan's connection limit.
  - **Raise anyio's thread limit (200)** so waiting requests can't deadlock the pool (see the mistakes file).

## 2. Worker agents (the swarm)

- **A dispatcher** picks the work in code and runs up to N agents at once, each in its own thread.
- **The graph for each item:** screen (a check for hidden instructions in user-supplied text) → agent ⇄ tools → check (a complete decision record, with the payout worked out) → pay | `interrupt()` for sign-off | wait → remember.
- **The harness:**
  - a cap on model calls;
  - a backup model on failure;
  - refusals returned as text;
  - its instructions served by the backend (`get_instructions`), so people see exactly what the agent reads;
  - its configuration (instructions, model, effort) kept in versions.
- **Tools:**
  - the app's operations, through the Gateway (MCP, SigV4) so the Cedar policy applies;
  - context layer lookups;
  - a tested tool for any arithmetic.
- **Memory:** written in code after a decision, never at the model's choice. Search only within the item's own subject's namespace (`/customers/{id}/`).
- **An AgentCore app** (`BedrockAgentCoreApp`):
  - One `/invocations` entry point takes `{"operation": …}`.
  - It answers at once and registers the work with `add_async_task`, so `/ping` says HealthyBusy and the session lives as long as the work.
  - Nothing happens on import. Secrets are fetched from Identity on the first request.

## 3. The Copilot (a chat agent for people)

**A hand-written StateGraph:**

```
START → recall → agent ⇄ tools → remember → END
                 tools → ask → confirm (interrupt only) → sign_off → agent
```

- **recall:** searches the person's Memory namespace (`/handlers/{id}/preferences/` and `/facts/`) and shows it as a card.
- **tools:** `ToolNode(tools, wrap_tool_call=card)`. Each call is recorded as a step (working, then done, refused or failed), with its input, output, seconds and the files it used. The dashboard polls and shows the steps live.
- **The person's token** reaches tools only through `context_schema` and `ToolRuntime[Turn]`. It is never saved in the state, the checkpoints, the cards or the Memory.
- **The risky action:**
  - The tool checks permissions and status in code, then sets `state.sign_off`.
  - `ask` asks the app to pause. **The app builds the confirmation card from its own records**, not from the model.
  - `confirm` is only `interrupt()`.
  - The person's answer arrives as a new request: `Command(resume=…)` from the checkpoint.
  - `sign_off` acts with the person's token. The app re-checks everything.
- **Waits** (for a dispatch or an evaluation) are loops in code, checking every 5 seconds for up to 15 minutes. They tolerate timeouts.
- **Success criteria** are computed in code from an evaluation's measures.
- **remember:** saves the person's question and the answer as a Memory event, with the actor as the person and the session as the conversation.
- **The backend's side:**
  - `conversations` and `copilot_steps` tables;
  - one turn at a time (409);
  - only the owner's conversations (403);
  - routes for the Copilot to record, update and pause steps and to finish or fail a turn.
- **The UI:**
  - a sidebar on every page, with cards and an icon for each kind;
  - markdown answers with links to the items;
  - a confirmation card with "Sign off and pay" and "Cancel";
  - earlier conversations and collapse;
  - the sign-in renewed in the background.

## 4. The context layer

See `context-layer.md`. In short: the business's own governed files, served read-only over MCP, with every answer naming its file, owner and review date.

## 5. The dashboard

React and Vite, with views switching on the URL hash. Each page reads only through `/api`:

- the queue and each item;
- the scoreboard of evaluations;
- the improvement rounds;
- the configuration's versions;
- the settings (objectives and agents at once);
- light and dark mode.

The claim page shows every step the agent took and "Context used", grouped by file.

## 6. Evaluations and improvement

- **Two sets:** an evaluation set the improver may learn from, and a held-out set that decides whether a change is kept.
- **Run twice to measure noise,** and keep a tolerance.
- **The business owns** the objectives, the budget and the allowed models. These live in code the improver can't change.
- **An improver agent** proposes a configuration change. An evaluation compares it with the current version, a senior person approves it, and it becomes a new version.

## What is required before you start

- A spec from the business owner: today's process, the pilot's scope, what people need to see, the rules and the limit.
- An answer key: at least about 25 labelled past decisions with reasons. Never show them to the agent.
- The price of each kind of mistake, agreed in advance (for example: wrongful decline $1,500, wrongful payment = the amount, needless referral $50).
- The people and their roles, and who may sign off over the limit.
- The governed documents and their owners.
- Accounts: OpenRouter (or another provider), Supabase, and AWS with budgets and alerts.
