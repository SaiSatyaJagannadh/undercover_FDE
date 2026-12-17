# Tech stack

- `backend/`: FastAPI with SQLAlchemy Core: Supabase's Postgres (the session pooler in `DATABASE_URL`) with our tables in the `undercover` schema, or SQLite when `DATABASE_URL` isn't set, as in tests. At most 4 connections per process. Every API operation has an `operation_id`, a one-line docstring and no optional inputs. Paying a claim is a separate operation that takes the amount. The payout rules are `backend/payout.py`.
- `agent/`: the claim agent and the dispatcher, on OpenRouter.
  - The claim agent (`agent/main.py`) is a hand-written LangGraph graph (agent, tools, check, wait, pay), saved after every step by LangGraph's synchronous Postgres checkpointer with `durability="sync"`, one `PostgresSaver` per claim run on the process's shared pool. It waits for a sign-off with `interrupt()`, and `ChatOpenAI` retries provider errors. Its model node records each call's tokens and cost (OpenRouter's `usage.cost`) through the backend.
  - The dispatcher (`agent/dispatcher.py`) is a LangGraph graph with no model: `list_claims` fans out with one `Send` per claim to `work_claim`, with `max_concurrency` set to N, a `RetryPolicy` on `ModelRateLimitError` and `ModelTimeoutError`, and an `error_handler` that leaves a claim in progress. It touches the claim agent only through `work_claim(claim_id, run_id)`.
  - The agent's service (`agent/service.py`, FastAPI, `UNDERCOVER_AGENT` or port 8002) starts dispatches and evaluations, one at a time, and picks a claim up after a sign-off. The backend reaches it through `backend/agent_service.py`.
  - Each claim is traced in Langfuse, one session per thread, tagged with its run (`run-7`).
  - It reaches claims, documents and its instructions only through the backend's API. It uses `openai/gpt-6-luna` with low reasoning effort by default, or the model in `MODEL_NAME` if set, such as `openrouter/free`, with no reasoning effort.
- `dashboard/`: React, Vite and TypeScript.
- `e2e/`: Playwright tests.
- `data/`: the business data the backend starts from. `data/evals/` holds the answer key: seeding stores the two labelled sets out of the queue, and the handlers' decisions in a table only the scoring reads. The agent never sees them.

Python 3.12 with uv, all in the root `pyproject.toml`. Node 26. The OpenRouter key is `OPENROUTER_API_KEY` in `.env`, beside `DATABASE_URL` and the Langfuse keys `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and `LANGFUSE_BASE_URL`.
