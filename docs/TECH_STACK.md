# Tech stack

- `backend/`: FastAPI with SQLAlchemy Core: Supabase's Postgres (the session pooler in `DATABASE_URL`) with our tables in the `undercover` schema, or SQLite when `DATABASE_URL` isn't set, as in tests. At most 4 connections per process. Every API operation has an `operation_id`, a one-line docstring and no optional inputs. Paying a claim is a separate operation that takes the amount. The payout rules are `backend/payout.py`.
- `agent/`: two agents on OpenRouter. The queue agent is LangChain's `create_agent`, which plans the run as a to-do list and hands each claim to the claim agent, with provider errors retried by LangChain's `ModelRetryMiddleware`. The claim agent is a hand-written LangGraph graph (agent, tools, check, wait, pay), saved after every step by LangGraph's synchronous Postgres checkpointer with `durability="sync"`; it waits for a sign-off with `interrupt()`, and `ChatOpenAI` retries provider errors. Each claim is traced in Langfuse, one session per thread. The agent's service (`agent/service.py`, FastAPI, `UNDERCOVER_AGENT` or port 8002) is its entry point for a sign-off. It reaches claims, documents and its instructions only through the backend's API. It uses `deepseek/deepseek-v4.1-flash` with low reasoning effort by default, or the model in `MODEL_NAME` if set, such as `openrouter/free`.
- `dashboard/`: React, Vite and TypeScript.
- `e2e/`: Playwright tests.
- `data/`: the business data the backend starts from. The agent never sees `data/evals/`, which holds the answer key.

Python 3.12 with uv, all in the root `pyproject.toml`. Node 26. The OpenRouter key is `OPENROUTER_API_KEY` in `.env`, beside `DATABASE_URL` and the Langfuse keys `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and `LANGFUSE_BASE_URL`.
