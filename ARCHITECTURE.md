# UnderCover: architecture

UnderCover Travel Insurance is a fictional insurer. This repo is its claims platform, built over three weeks and running in production on AWS. It has four parts:

- **a backend** that owns the data and the business rules;
- **a dashboard** for the claims handlers;
- **the UnderCover Agent**, which decides claims, many at once;
- **the UnderCover Copilot**, a chat for handlers that works the platform on their behalf.

![UnderCover: the full platform and how it runs on AWS](personal/undercover_architecture.png)

![The Copilot's dependency graph](personal/week3day5_copilot.png)

## 1. The system at a glance

```mermaid
flowchart TB
  H[Claims handler<br/>browser] -->|Supabase sign-in| D

  subgraph Lambda["AWS Lambda"]
    D[App: FastAPI + React dashboard<br/>Function URL]
    X[Context layer<br/>MCP server]
  end

  subgraph AgentCore["Amazon Bedrock AgentCore"]
    RA[Runtime: claim agent<br/>dispatcher + swarm of claim agents]
    RC[Runtime: Copilot<br/>LangGraph chat agent]
    G[Gateway + Cedar Policy<br/>forbid payment over $1,000]
    M1[Memory: per customer]
    M2[Memory: per handler]
    I[Identity: secrets]
  end

  S[(Supabase Postgres<br/>claims, runs, conversations,<br/>LangGraph checkpoints)]
  A[Supabase Auth]
  O[OpenRouter / OpenAI<br/>models]

  D --> S
  D --> A
  D -->|invoke_agent_runtime| RA
  D -->|invoke_agent_runtime<br/>session = conversation| RC
  RA -->|MCP, SigV4| G
  RC -->|context tools only| G
  RC -->|handler's own token| D
  G --> D
  G --> X
  RA --> M1
  RC --> M2
  RA --> S
  RC --> S
  RA --> O
  RC --> O
  RA -.secrets.-> I
  RC -.secrets.-> I
```

**Three rules shape everything:**

1. **The backend owns the rules.** For example, the $1,000 approval limit is enforced in `pay_claim` (403) and again by the Gateway's Cedar policy, never only in a prompt.
2. **Agents are clients, never insiders.** They reach claims only over HTTP or MCP, and never import backend code or read the data files. The answer key (`data/evals/`) is in a table no claim operation can read.
3. **Code, not the model, does the arithmetic.** Payouts, waits, scores, the success criteria and the confirmation card are all computed in code.

## 2. The parts

### Backend: `backend/`

- **Framework:** FastAPI, with every route under `/api`, an `operation_id` and a one-line docstring. On Lambda it runs through Mangum.
- **Data:** SQLAlchemy Core over Supabase Postgres (`DATABASE_URL`, on the transaction pooler at :6543), or SQLite on a laptop.
  - Seeded from `data/` with `npm run seed`.
  - A pool of 4 connections, and 200 worker threads so waiting requests can't deadlock the pool.
- **Claim states:** `waiting` → `in_progress` → `decided`, or `waiting_for_signoff` when the payout is over $1,000. A handler's sign-off releases the payment, or a senior handler sends the decision back with a note.
- **Auth:**
  - Handlers sign in with Supabase, and their JWT is checked on every route (`backend/auth.py`).
  - Agents send `X-API-Key`.
  - The Copilot sends the handler's own token, never the key.
- **Work:**
  - The app creates dispatches, evaluations and improvement rounds, one at a time, kept with a `work_slot` row.
  - It hands each one to the agent through `agent_service.py`, and each Copilot turn through `copilot_service.py`.
  - The target is the laptop (`:8080` and `:8081`) or AgentCore Runtime (`invoke_agent_runtime`).
- **Scoring:**
  - `score.py` compares the agent's decisions with the handlers' answer key.
  - `judge.py` grades the agent's reasons with an LLM judge.
  - `improve.py` runs the improver's rounds over versioned agent configurations.

### The claim agent: `agent/`

- A **LangGraph** graph per claim: screen → agent ⇄ tools → check → pay | wait for sign-off | remember.
- Its instructions come from the backend (`get_instructions`), so the dashboard shows exactly what the agent reads.
- **The dispatcher** (`dispatcher.py`) works the queue with a swarm of up to 25 claim agents at once.
- **Durable state:** each claim is a thread with a `PostgresSaver` checkpoint. An over-limit approval pauses with `interrupt()` and resumes in a later session when a handler signs off or sends it back.
- **Tools:**
  - the app's operations, through the AgentCore Gateway (MCP, SigV4), so the Cedar policy can forbid a payment over the limit;
  - the context layer's tools: policy wording, the claims manual, the claim rules, the glossary and reference data.
- **Memory:** AgentCore Memory per customer, with Semantic and Summary strategies under `/customers/{actorId}/`.
- **Guardrails:** a check for hidden instructions in claim text (`screen.py`), a limit on model calls, a backup model, and refusals that come back to the model as text.
- **Entry point:** `agent/entrypoint.py`, a `BedrockAgentCoreApp` with the operations health, work_run, work_round, carry_round_on and resume_claim. Work runs as async tasks, so a session stays alive as long as the work.

### The Copilot: `agent/copilot*.py`

A chat agent for handlers in the dashboard's sidebar. Its graph is written by hand:

```
START → recall → agent ⇄ tools ──→ remember → END
                          │
                          └→ ask → confirm (interrupt) → sign_off → agent
```

| Node       | What it does                                                                                       |
| ---------- | -------------------------------------------------------------------------------------------------- |
| `recall`   | Searches AgentCore Memory in the handler's namespace (`/handlers/{id}/preferences/` and `/facts/`) |
| `agent`    | The model (GPT-6 Luna, or `MODEL_NAME`), at most 25 calls a turn, with a backup model              |
| `tools`    | `ToolNode` with `wrap_tool_call`, recording each call as a card the sidebar shows live             |
| `ask`      | Asks the app to pause. The app builds the confirmation card from its own records                   |
| `confirm`  | Only `interrupt()`. The session ends and the handler's answer resumes it from the checkpoint       |
| `sign_off` | Signs off as the handler, and the app still checks their permission and the limit                  |
| `remember` | Saves the question and the answer to the handler's Memory                                          |

- **Tools** (`agent/copilot_tools.py`):
  - lookups: claims, steps, policies, customers, dispatches, evaluations, settings and the context layer;
  - actions: start or wait for a dispatch or an evaluation, send back, sign off, and check the success criteria.
- **Security:** the handler's token reaches the tools only through the graph's context (`ToolRuntime`) and is never saved. So the Copilot can do exactly what that handler may, and nothing more.
- **Entry point:** `agent/copilot_entrypoint.py` with the operations health, turn and answer. Each conversation is one Runtime session.

### Dashboard: `dashboard/`

- **React 19 + Vite + TypeScript**, with Supabase sign-in and views that switch on the URL hash.
- **Pages:** Queue, Claim, Scoreboard, Improvement, Configuration and Settings, in light and dark mode.
- **The Copilot sidebar** is on every page:
  - live cards with an icon per kind and the files each answer used;
  - markdown answers with claim links;
  - the confirmation card before any payment;
  - earlier conversations;
  - the sign-in renewed in the background.

### Context layer: `context/`

Data governance's files: policy wording, the claims manual, plans, claim rules, the data dictionary, the glossary and reference data. They are served as an MCP server (`context/server.py`) on Lambda, and each answer names its source file and owner.

## 3. Tech stack

| Layer          | Tools                                                                                                                                          |
| -------------- | ---------------------------------------------------------------------------------------------------------------------------------------------- |
| Language       | Python 3.12 (uv), TypeScript 6 (npm)                                                                                                           |
| Backend        | FastAPI, SQLAlchemy Core, psycopg 3, PyJWT, Mangum                                                                                             |
| Agents         | LangChain 1.4, LangGraph (StateGraph, `interrupt`, `Command`), langchain-mcp-adapters, langgraph-checkpoint-postgres, langgraph-checkpoint-aws |
| Models         | OpenRouter (GPT-6 Luna by default; `MODEL_NAME=openrouter/free` for free runs), OpenAI as backup                                               |
| Agent hosting  | Amazon Bedrock AgentCore: Runtime (2 runtimes), Gateway (MCP), Policy (Cedar), Memory (2), Identity                                            |
| Infrastructure | AWS Lambda + Function URLs, IAM, CloudWatch, AWS CDK (via the AgentCore CLI, `agentcore/`)                                                     |
| Data and auth  | Supabase Postgres (transaction pooler) and Supabase Auth                                                                                       |
| Frontend       | React 19, Vite 8, supabase-js                                                                                                                  |
| Observability  | Langfuse, CloudWatch logs (`agentcore log runtime`)                                                                                            |
| Quality        | pytest (80% coverage floor), ruff, pyright, vitest, ESLint, Prettier, Playwright, lefthook pre-commit                                          |

## 4. How a request flows

**A dispatch:**

1. The handler presses Start (or asks the Copilot).
2. The app records the run, then calls the claim agent's runtime.
3. The dispatcher starts up to 25 claim agents. Each reads the claim, the policy and the context layer through the Gateway, decides, and pays through the Gateway, or pauses if the payout is over $1,000.
4. The dashboard polls and shows the progress.

**A Copilot turn:**

1. The sidebar posts the message with the handler's token.
2. The app saves it and invokes the Copilot's runtime, with the conversation id as the session.
3. The graph runs and records a card for each tool call.
4. It finishes with an answer, or pauses on a confirmation card.
5. Pressing "Sign off and pay" is a new request that resumes the graph from its Postgres checkpoint.

**An improvement round:**

1. The improver agent proposes a change to the claim agent's configuration.
2. An evaluation compares the change with the current version.
3. A senior handler approves it, and it becomes a new version.

## 5. Running it

```bash
uv sync && npm install
npm run dev     # backend :8000, claim agent :8080, Copilot :8081, context :8006, dashboard :5173
npm run check   # every check: Python, TypeScript, end-to-end
npm run seed    # rebuild the database from data/
```

Deployment to AWS follows `labs/week3day5_lab1.ipynb`, and `labs/week3day5_lab2.ipynb` tears it all down. The build history, phase by phase, is in `docs/STATUS.md` and the `docs/PLAN_*.md` files. Notes for each day are in `personal/`.
