# Tech stack

- `backend/`: FastAPI with SQLAlchemy Core: Supabase's Postgres (the session pooler in `DATABASE_URL`) with our tables in the `undercover` schema, or SQLite when `DATABASE_URL` isn't set, as in tests. At most 4 connections per process. Every API operation has an `operation_id`, a one-line docstring and no optional inputs. Paying a claim is a separate operation that takes the amount. The payout rules are `backend/payout.py`.
- `agent/`: the claim agent and the dispatcher, on OpenRouter.
  - The claim agent (`agent/main.py`) is a hand-written LangGraph graph (agent, tools, check, wait, pay), saved after every step by LangGraph's synchronous Postgres checkpointer with `durability="sync"`, one `PostgresSaver` per claim run on the process's shared pool. It waits for a sign-off with `interrupt()`, and `ChatOpenAI` retries provider errors. Its model node records each call's tokens and cost (OpenRouter's `usage.cost`) through the backend.
  - The dispatcher (`agent/dispatcher.py`) is a LangGraph graph with no model: `list_claims` fans out with one `Send` per claim to `work_claim`, with `max_concurrency` set to N, a `RetryPolicy` on `ModelRateLimitError` and `ModelTimeoutError`, and an `error_handler` that leaves a claim in progress. It touches the claim agent only through `work_claim(claim_id, run_id)`.
  - The agent's service (`agent/service.py`, FastAPI, `UNDERCOVER_AGENT` or port 8002) starts dispatches and evaluations, one at a time, and picks a claim up after a sign-off. The backend reaches it through `backend/agent_service.py`.
  - Each claim is traced in Langfuse, one session per thread, tagged with its run (`run-7`).
  - It reaches claims, documents and its instructions only through the backend's API. It uses `openai/gpt-6-luna` with low reasoning effort by default, or the model in `MODEL_NAME` if set, such as `openrouter/free`, with no reasoning effort.
  - The improver (`agent/improver.py`) is a LangChain `create_agent` on `openai/gpt-6-luna` at medium, one tool call to a reply, with a model call limit, `HumanInTheLoopMiddleware` on its proposals, and the same Postgres checkpointer, one thread per round. Each round is one Langfuse session (`round-3`). It reaches the backend through its own client, `agent/improver_api.py`.
  - The judge (`backend/judge.py`) grades each explanation in an evaluation with OpenRouter's Decisions API on `typesafe/jev-1.13`, from the backend when the evaluation finishes. Tests use a stand-in.
- Sign-in: Supabase Auth. The dashboard signs handlers in with `@supabase/supabase-js`, and the backend checks each action's bearer token against Supabase's JWKS with PyJWT. Tests sign their own tokens.
- `dashboard/`: React, Vite and TypeScript.
- `e2e/`: Playwright tests.
- `data/`: the business data the backend starts from. `data/evals/` holds the answer key: seeding stores the two labelled sets out of the queue, and the handlers' decisions in a table only the scoring reads. The agent never sees them.

Python 3.12 with uv, all in the root `pyproject.toml`. Node 26. The OpenRouter key is `OPENROUTER_API_KEY` in `.env`, beside `DATABASE_URL`, the Langfuse keys `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and `LANGFUSE_BASE_URL`, and Supabase Auth's `VITE_SUPABASE_URL` and `VITE_SUPABASE_PUBLISHABLE_KEY`, and the agent's API key `UNDERCOVER_API_KEY`.

## Deployment

The backend and the dashboard go to AWS Lambda as one package behind a Function URL, with the database on Supabase. The same app runs as an ordinary web server too.

- `npm run build` builds the dashboard into `dashboard/dist`, with `VITE_SUPABASE_URL` and `VITE_SUPABASE_PUBLISHABLE_KEY` built in, read from `.env` when there is one and otherwise from the environment.
- When `dashboard/dist` exists, the backend serves it at `/`: its files at their own paths, and `index.html` for any other path outside `/api/`. An unknown `/api/` path gets a 404 in JSON. Without it, the backend runs as before.
- The package holds `backend/` (without its tests), `data/` and `dashboard/dist/`, with the `server` dependency group's packages for Linux and Python 3.12 (`uv export --only-group server`, then `uv pip install --target ... --python-platform x86_64-manylinux2014 --python-version 3.12 --only-binary :all:`). It is about 20 MB zipped; Lambda allows 50 MB. `npm run check` checks that the backend imports with only that group installed (`npm run check:server`).
- Lambda's handler is `backend.main.handler`, Mangum with the startup hook off, so nothing seeds the database on Lambda. A web server runs `backend.main:app`.
- The function's environment is `DATABASE_URL` (Supabase's transaction pooler, port 6543), `VITE_SUPABASE_URL` and `UNDERCOVER_API_KEY`. When `AWS_LAMBDA_FUNCTION_NAME` is set, the backend opens a connection for each request and keeps none (`NullPool`), with prepared statements off (`prepare_threshold=None`).
