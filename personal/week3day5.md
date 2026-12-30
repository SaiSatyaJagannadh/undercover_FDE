# Week 3 Day 5: The UnderCover Copilot

The capstone build: the COPILOT brief from `docs/COPILOT.md`, built to `docs/PLAN_COPILOT.md` in six phases, then Lab 1 (`labs/week3day5_lab1.ipynb`) deployed all of UnderCover to AWS with the Copilot as a second runtime. The deployed dashboard is the app's Function URL, printed by the notebook's Part 6.

![The Copilot's dependency graph](week3day5_copilot.png)

## What we did

1. **Planned and built COPILOT** in six phases, each committed and pushed:
   - **Phase 1, the app's side.**
     - The `conversations` and `copilot_steps` tables.
     - The dashboard's routes: start, send, get, list and answer the confirmation.
     - The Copilot's routes: record and update a step, pause, finish and fail a turn.
     - Every route needs the handler's sign-in and serves only the owner's conversations.
     - One turn at a time. A working turn shows as stopped after 20 minutes.
     - New reads: customers, dispatch by id, evaluation measures with no answer key, and over-limit payouts.
     - `backend/copilot_service.py` sends turns to the laptop on :8081 or to Runtime, with the conversation as the session.
   - **Phase 2, the graph** (`agent/copilot.py`):
     - recall, agent, tools, ask, confirm, sign_off, remember.
     - The tools are in `agent/copilot_tools.py`. The handler's token lives only in the graph's context.
     - The waits and the success criteria are worked out in code.
   - **Phase 3, its AgentCore app** (`agent/copilot_entrypoint.py`, `runtime/copilot.py`), with a second runtime `copilot` in `agentcore/`.
   - **Phase 4, the sidebar** on every signed-in page: cards, markdown answers with claim links, the confirmation card, collapse, and earlier conversations. `e2e/copilot-standin.ts` stands in for the Copilot in the end-to-end tests.
   - **Phase 5, the docs.**
   - **Phase 6, the live run on the laptop, then on AWS.** Fixes are listed below.
   - `npm run check` passed in a clean copy with no `.env`: 288 Python tests (94.55% coverage), 61 dashboard tests, and all 14 end-to-end tests with the sidebar open. More tests were added after that.
2. **Ran Lab 1 in full.**
   - Part 1: the app was rebuilt and updated on Lambda.
   - Part 2: the context layer, and the Gateway with its Policy.
   - Part 3: the claim agent's Memory, and the new `undercover_copilot_memory` with its User Preference and Semantic strategies per handler.
   - Part 4: `agentcore/.env.local`, then `agentcore deploy` for both runtimes.
   - Part 5: the app's role may invoke both runtimes. The app has `UNDERCOVER_AGENT_RUNTIME` and `UNDERCOVER_COPILOT_RUNTIME`. Then the reseed, and both health checks said `{'healthy': True}` in 8 to 10 seconds.
   - Part 6: the handover conversation.
   - The notebook kernel couldn't find `uv`, so I ran the cells as a script with `~/.local/bin` on the PATH.
3. **The handover conversation as Dana, on AWS:**
   1. "Work the queue with 10 agents and tell me what needs me." The dispatch ran on the claim agent's runtime. The answer listed CLM-1003 and CLM-1008 for sign-off and CLM-1018 as referred.
   2. "Why does CLM-1003 need me?" $3,750 is over the $1,000 limit: the $3,800 bill less the $50 deductible.
   3. "Send it back with a note…" was sent back as Dana. The agent worked it again and held it for sign-off again, having checked there was no physiotherapy.
   4. "Sign off on another one." The graph paused with the card for CLM-1008, $2,240. Sign off and pay resumed it from its checkpoint, and it paid.
   5. "Are we meeting the success criteria?" A held-out evaluation ran: straight through 32% and accuracy 48%, so not met; over the limit, 1 of 1 signed off, met. On the laptop, the claim agent's default model got 92% and 84%, all met.
   - Marcus asked to sign off and was refused in code. His Memory namespace is empty.
   - Dana's namespace has 4 fact notes, and the next conversation recalled them.
   - The sidebar was checked on the deployed site in light and dark mode (`week3day5_live.png`).

## Found in the live run and fixed

- **A pool deadlock in the app.** With 25 claim agents, anyio's 40 threads all waited for the 4 pooled connections. The requests holding a connection never got a thread to finish, and everything stopped until the 300-second pool timeout. The app now has 200 threads (`THREADS` in `backend/main.py`), with a test.
- **The Copilot's calls wait up to 120 seconds**, and a timed-out check during a wait is checked again. Recording a card can't end the turn.
- **"Sign off on another one"** made the model ask which one. The instructions now say to pick one, since the confirmation card protects the payment.
- **A paid sign-off was tried again.** The result reached the model as a message that read as if the handler typed it. The weaker backup model distrusted it and called `sign_off_claim` again. The message now says our app has done it and not to call again. The fix was redeployed and checked.

## What I learned

- **A pause is the end of a request.** `interrupt()` saves the graph and the session ends. The handler's answer is a new request, maybe in a new session, that resumes from the Postgres checkpoint. Nothing waits in memory.
- **Acting as the handler is the security model.** The Copilot never has the agent's key. Every call carries the handler's token, so the app's own checks (`can_approve_over_limit`, the $1,000 limit, the status) apply to the Copilot exactly as to the dashboard.
- **Never let the model produce the numbers that matter.** The criteria, the waits and the confirmation card all come from code and the records.
- **Thread pools and connection pools have to be sized together.** Many waiters on a small pool can starve the holders.
- **On Runtime, `MODEL_NAME` doesn't apply.** The Copilot asked OpenRouter for GPT-6 Luna, which the free-tier key can't pay for (402), so every call fell back to the OpenAI backup.

## The architecture

```mermaid
flowchart LR
  B[Handler's browser<br/>sidebar] -->|Bearer token| A[App on Lambda<br/>conversations, copilot_steps]
  A -->|invoke_agent_runtime<br/>session = conversation| C[Copilot runtime<br/>undercover_default_copilot]
  C -->|handler's token| A
  C --> P[(Supabase<br/>checkpoints)]
  C --> M[AgentCore Memory<br/>/handlers/HND/...]
  C -->|SigV4, context tools only| G[Gateway + Policy]
  G --> X[Context layer on Lambda]
  A -->|dispatch, evaluation, send back| R[Claim agent runtime]
  R --> P
  R --> G
  C --> O[OpenRouter / OpenAI backup]
```

Inside the Copilot, a turn is: START → recall → agent ⇄ tools → (ask → confirm ⏸ → sign_off → agent) → remember → END.

## Spend

- OpenRouter: about $0.01 today.
- The OpenAI backup answered the Copilot's model calls on Runtime.
- AWS: a cent or two for Runtime sessions, plus the bootstrap's KMS key at $1 a month. Check with `uv run monitor.py`.

## What's still up on AWS

Everything Lab 1 deployed:

- the app and the context layer on Lambda
- the Gateway with its targets and the Policy engine
- both Memories and the credential providers
- the stack `AgentCore-undercover-default` with both runtimes
- the CDK bootstrap

Lab 2 (`labs/week3day5_lab2.ipynb`) tears it all down. Run it when I'm done showing the handover.
