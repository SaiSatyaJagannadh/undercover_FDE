# Mistakes, problems and how they were figured out

Each entry gives the symptom, how it was diagnosed, and the fix with its lesson.

## Runtime and load

### The backend froze for 5 minutes under 25 agents

- **Symptom:** every request, even `/api/health`, hung; the Copilot's calls timed out; the claim agents logged ReadTimeout.
- **Diagnosis:**
  - `pg_stat_activity` showed 4 backend connections "idle in transaction" for more than 4 minutes. Something held them in Python.
  - FastAPI already runs dependency cleanup outside the thread limit. But sync route bodies need one of anyio's **40** threads.
  - All 40 threads were blocked waiting for one of the pool's **4** connections (`pool_timeout=300`). The 4 requests holding connections never got a thread to finish.
- **Fix:** in the lifespan, `anyio.to_thread.current_default_thread_limiter().total_tokens = 200`.
- **Lesson:** size thread pools and connection pools together. A uvicorn reload can't recover a deadlocked worker; restart it.

### Copilot calls timed out while the swarm ran

- **Fix:**
  - The Copilot's HTTP calls get a 120-second timeout.
  - A timed-out check during a wait loop counts as "still running" and is checked again.
  - Bookkeeping (recording a card) catches `httpx.HTTPError` and never ends the turn.

### A turn got stuck at "working"

- **Fix:** the app shows a working turn as **stopped** after 20 minutes, and a new message carries the conversation on. A waiting turn (one with a confirmation card) never stops.

### A duplicate card stuck at "working"

- **Cause:** the step's POST reached the app, but its reply was lost, so the update created a second card.
- **Status:** cosmetic; noted, not fixed. If it matters, make step creation idempotent with a client-generated id.

## Model behaviour

### A paid sign-off was tried again

- **Symptom:** after the person pressed "Sign off and pay", the payment went through. Then the model called `sign_off_claim` again, was refused, and gave a muddled answer.
- **Cause:** the result was injected as a `HumanMessage` that read as if the person had typed it ("The handler confirmed: …"). The weaker backup model distrusted it.
- **Fix:** say it plainly as the system's result: "Our app has signed off X and paid $Y. It's done: tell them so, and don't call sign_off_claim for it again."
- **Lesson:** messages you inject into the conversation must say who is speaking and what to do next. The app's re-check meant no double payment was possible anyway.

### "Sign off on another one" made the model ask which one

- **Fix:** an instruction to pick one (the next held payout, not the one just discussed) and call the tool, because the confirmation card protects the payment anyway.
- **Lesson:** when a human confirmation guards the action, let the agent be decisive.

### The free model forgot the arithmetic

- **Symptom:** it approved claims without working out the payout.
- **Fix:** the app's complete-decision-record check (claims manual §14) refused the record. The agent then worked the payout out and recorded it again.
- **Lesson:** put the arithmetic in a tested tool, and validate records in the backend.

### The tool fixed the arithmetic, not the judgment

- An approval paid to the cent can still be wrong: one wrongful payment cost more than three smaller mistakes together.
- **Lesson:** judgment needs evaluations, guardrails and sign-off. Five claims on a free model is a smoke test, not proof.

### Models on Runtime

- **Symptom:** `MODEL_NAME` didn't reach Runtime, so the default model was asked for. The free-tier OpenRouter key got a 402 and everything fell back to the OpenAI backup.
- **Lessons:**
  - Keep a backup model.
  - Make sure the deployed key can pay for the configured model.
  - Expect evaluation scores to drop on a weaker fallback (on AWS, 32% straight through against 92% locally).

## Deployment

### The notebook couldn't find `uv`

- **Symptom:** the Jupyter kernel's PATH lacked `~/.local/bin`, so the Lambda zip came out empty (0.3 MB) or failed with `FileNotFoundError: 'uv'`.
- **Fix:** add `os.environ["PATH"] += ":" + os.path.expanduser("~/.local/bin")`, or run the cells as a script.

### AWS refused the broad Cedar policies

- **Cause:** AWS validates each new policy, and "permit every tool on a target" is flagged.
- **Fix:** `validationMode="IGNORE_ALL_FINDINGS"` for those deliberate allows. Keep the forbid strict.

### The VS Code kernel was the wrong Python

- **Symptom:** `spawn Unknown system error -86` is macOS's "Bad CPU type" (an Intel conda Python on Apple silicon).
- **Fix:** pick the `.venv` kernel that `uv sync` creates.

### Two processes worked one claim

- **Cause:** an in-process lock only works inside one process. On Runtime, every session is its own machine.
- **Fix:** keep "one run at a time" in the database (the `work_slot` row, updated in a short transaction).

### A timeout isn't a refusal

- **Cause:** if the reply is lost after the request was sent, the work may have started.
- **Fix:** undo your side only on "never connected", an error or a refusal. On a timeout, change nothing and tell the person to reload.

### The Copilot's `in_background` was imported from the worker agent's entry point

- **Symptom:** tasks registered on the wrong `BedrockAgentCoreApp`.
- **Fix:** give each app its own helper.

### Secrets on Runtime

- The deploy passes only the credential names. Values come from AgentCore Identity on the first request, using the token Runtime sends. Never put them in env vars.

### Free-plan connection limits

- Supabase's free plan allows about 15 connections through the session pooler, across all processes.
- **Fix:** a pool of 4 per process, and the transaction pooler on :6543 for Lambda and Runtime.

## Tooling and tests

- **Files named `copilot.ts` and `Copilot.tsx` clash** on case-insensitive file systems. Rename one (`copilotApi.ts`).
- **ESLint's React hooks rules flagged setState in an effect.** Fix: poll with a tick counter and derive state from it.
- **Lint complexity limits forced smaller components and module-level graph nodes.** This also made them testable. Don't disable the rules.
- **A test env var leaked** (`OPENROUTER_API_KEY`). Fix: set it explicitly with `monkeypatch.setenv` in that test.
- **The scroll-into-view call broke another page's test.** Fix: the sidebar scrolls its own container (`scrollTop = scrollHeight`).
- **Pyright couldn't type `CompiledStateGraph` generics.** Fix: a type alias `Graph = CompiledStateGraph[State, Ctx, State, State]`.
- **The anyio limiter belongs to the running loop.** In tests, read it with `TestClient(...).portal.call(...)`.
- **Prove the tests use no real services:** run `npm run check` in a clean git worktree with no `.env`.

## Process

- Read the whole flow before fixing anything, and fix the root cause in the shared function.
- Live runs find what unit tests can't (the deadlock, the model distrusting an injected message). Always do the live checks, and redeploy after fixing.
- Confirm before creating cloud resources. Report the spend. Leave a teardown path.
